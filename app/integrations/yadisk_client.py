"""One-folder upload with bounded parallelism and streamed file bodies."""

import io
import threading
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from pathlib import Path, PurePosixPath
from time import monotonic
from typing import Callable
from uuid import uuid4

import yadisk

from core.file_selection import NoMatchingFiles, UploadCancelled, select_files, is_video, upload_name
from core.upload_task import UploadResult
from services.env_service import EnvService
from utils.error_translator import translate_exception
from utils.logger import logger


MAX_PARALLEL_UPLOADS = 4


class VideoUploadError(RuntimeError):
    pass


class ProgressFile(io.BufferedReader):
    """Report streamed bytes without loading a large file into memory."""

    def __init__(self, path, progress, check_cancel):
        super().__init__(open(path, "rb", buffering=0))
        self._progress = progress
        self._check_cancel = check_cancel

    def read(self, size=-1):
        self._check_cancel()
        chunk = super().read(size)
        self._progress(self.tell())
        return chunk

    def readinto(self, buffer):
        self._check_cancel()
        count = super().readinto(buffer)
        self._progress(self.tell())
        return count


class YadiskClient:
    def __init__(self, token: str | None = None, *, disk_factory=None) -> None:
        token = (token or EnvService().load_token()).strip()
        if not token and disk_factory is None:
            raise RuntimeError("Не найден токен Яндекс.Диска (.env)")

        self._disk_factory = disk_factory or (lambda: yadisk.YaDisk(
            token=token, default_args={"timeout": (15, 60), "n_retries": 2, "retry_interval": 2}))
        self.disk = self._disk_factory()
        try:
            if not self.disk.check_token():
                raise RuntimeError("Неверный токен Яндекс.Диска")
        except Exception:
            self.disk.close()
            raise

    def close(self):
        self.disk.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def ensure_path(self, yadisk_path: str, known: set[str] | None = None,
                    check_cancel=lambda: None) -> str:
        path = "/" + yadisk_path.strip().strip("/")
        if not yadisk_path.strip():
            raise RuntimeError("Не указан путь на Яндекс.Диске")
        known = known if known is not None else set()
        current = ""
        for part in PurePosixPath(path).parts[1:]:
            check_cancel()
            current += "/" + part
            if current not in known:
                if not self.disk.exists(current):
                    try:
                        self.disk.mkdir(current)
                    except yadisk.exceptions.PathExistsError:
                        # Another client may have created the same folder.
                        pass
                known.add(current)
        return path

    @staticmethod
    def _upload_video(disk, file, target, progress, check_cancel, size):
        temporary = str(PurePosixPath(target).parent / ("__yadisk_video_" + uuid4().hex))

        def verify(path):
            check_cancel()
            meta = disk.get_meta(path, fields=["type", "size"])
            if meta.type != "file" or meta.size != size:
                raise RuntimeError(f"Не удалось подтвердить размер видео: {path}")

        try:
            if disk.exists(temporary):
                raise RuntimeError("Временный путь уже занят")
            with ProgressFile(file, progress, check_cancel) as stream:
                disk.upload(stream, temporary, overwrite=True, timeout=(15, 180),
                            n_retries=2, retry_interval=2, spoof_user_agent=False)
                if stream.tell() != size:
                    raise RuntimeError("Исходный файл прочитан не полностью или его размер изменился")
            verify(temporary)
            check_cancel()
            try:
                disk.move(temporary, target, overwrite=False, wait=True, n_retries=0,
                          timeout=(15, 60), poll_timeout=180)
            except Exception:
                # A lost response must not trigger another upload or overwrite a competing file.
                check_cancel()
                if disk.exists(temporary):
                    raise
                verify(target)
            verify(target)
            return True
        except UploadCancelled:
            raise
        except Exception as exc:
            raise VideoUploadError(
                f"Видео не завершено. Временный файл без расширения: {temporary}. {exc}"
            ) from exc

    def upload_folder(self, local_folder: Path, yadisk_folder: str, on_progress=None,
                      on_skip=None, should_cancel: Callable[[], bool] | None = None,
                      *, extensions: tuple[str, ...] | None = None,
                      files: list[Path] | None = None, flat: bool = False, max_workers: int = MAX_PARALLEL_UPLOADS) -> UploadResult:
        def check_cancel():
            if should_cancel and should_cancel():
                raise UploadCancelled("Загрузка прервана пользователем")

        if files is None:
            files = select_files(local_folder, extensions, should_cancel)
        if not files:
            raise NoMatchingFiles("В данной папке не найдены файлы подходящего формата.")
        check_cancel()

        sizes = {file: file.stat().st_size for file in files}
        total = sum(sizes.values())
        known = set()
        def relative(file):
            return file.name if flat else file.relative_to(local_folder).as_posix()

        targets = {file: f"{yadisk_folder.rstrip('/')}/{upload_name(Path(relative(file)))}"
                   for file in files}
        seen = {}
        for file, target in targets.items():
            if not is_video(file):
                continue
            key = target.casefold()
            if key in seen:
                raise ValueError(f"Файлы {seen[key].name} и {file.name} получат одинаковое имя на Диске: {target}")
            seen[key] = file
        # Create each parent once before workers start; avoid concurrent mkdir races.
        for parent in sorted({str(PurePosixPath(target).parent) for target in targets.values()}):
            self.ensure_path(parent, known, check_cancel)

        active_progress = {}
        completed_bytes = 0
        last_report = 0.0
        lock = threading.Lock()
        uploaded = skipped = 0
        failed = []
        local = threading.local()
        sessions = []

        def report(file, count, complete=False):
            nonlocal last_report, completed_bytes
            with lock:
                if complete:
                    active_progress.pop(file, None)
                    completed_bytes += sizes[file]
                else:
                    active_progress[file] = min(count, sizes[file])
                now = monotonic()
                if on_progress and (complete or now - last_report >= 0.1):
                    last_report = now
                    on_progress(completed_bytes + sum(active_progress.values()), total)

        def transfer(file):
            check_cancel()
            if not hasattr(local, "disk"):
                local.disk = self._disk_factory()
                with lock:
                    sessions.append(local.disk)
            disk = local.disk
            target = targets[file]
            if disk.exists(target):
                return False
            check_cancel()
            if is_video(file):
                return self._upload_video(disk, file, target, lambda count: report(file, count),
                                          check_cancel, sizes[file])
            with ProgressFile(file, lambda count: report(file, count), check_cancel) as stream:
                try:
                    # Seekable stream allows SDK retries; timeout is per network operation,
                    # not a limit on the duration of a whole multi-gigabyte upload.
                    disk.upload(stream, target, overwrite=False, timeout=(15, 180),
                                n_retries=2, retry_interval=2, spoof_user_agent=False)
                except yadisk.exceptions.PathExistsError:
                    # The prior attempt may have completed before its response was lost,
                    # or the remote file was created concurrently. Never overwrite.
                    return False
            return True

        executor = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="disk-upload")
        pending = {}
        submitted = 0
        video_running = False

        try:
            while pending or submitted < len(files):
                check_cancel()
                while submitted < len(files) and len(pending) < max_workers and not video_running:
                    file = files[submitted]
                    video = is_video(file)
                    # A video owns the queue through upload, size verification and rename.
                    if video and pending:
                        break
                    pending[executor.submit(transfer, file)] = file
                    submitted += 1
                    video_running = video
                done, _ = wait(pending, timeout=0.2, return_when=FIRST_COMPLETED)
                for future in done:
                    file = pending.pop(future)
                    if is_video(file):
                        video_running = False
                    try:
                        if future.result():
                            uploaded += 1
                        else:
                            skipped += 1
                            if on_skip:
                                on_skip(file)
                    except UploadCancelled:
                        raise
                    except Exception as exc:
                        detail = str(exc) if isinstance(exc, VideoUploadError) else translate_exception(exc)
                        failed.append((relative(file), detail))
                        # Do not stop other independent files because one file failed.
                        logger.warning("Ошибка загрузки %s: %s", file.name, detail)
                    report(file, sizes[file], complete=True)
            check_cancel()
        finally:
            # Await running transfers before reporting completion / allowing another folder.
            executor.shutdown(wait=True, cancel_futures=True)
            for disk in sessions:
                disk.close()

        return UploadResult(uploaded, skipped, tuple(failed))

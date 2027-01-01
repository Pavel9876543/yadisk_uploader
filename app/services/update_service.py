"""Authenticated update check/download and safe staging of a Windows onedir build."""

import hashlib
import io
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import zipfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

import yadisk

from services.config_service import AppInfo, ConfigService, migrate_update_locations, parse_routing, valid_windows_name

CHUNK_SIZE = 1024 * 1024
MAX_VERSION_BYTES = 4096
MAX_CONFIG_BYTES = 2 * 1024 * 1024
HELPER_PATH = Path(__file__).resolve().parents[1] / "updater" / "install_update.ps1"


class UpdateError(RuntimeError):
    pass


class UpdateCancelled(UpdateError):
    pass


class UpdateNotFound(UpdateError):
    def __init__(self):
        super().__init__("Приложение не найдено")


@dataclass(frozen=True)
class Release:
    version: str
    sha256: str | None = None


@dataclass(frozen=True)
class PreparedUpdate:
    work_dir: Path
    stage_dir: Path
    release: Release


def parse_release(raw: bytes) -> Release:
    if len(raw) > MAX_VERSION_BYTES:
        raise UpdateError("Файл версии слишком большой.")
    try:
        lines = [line.strip() for line in raw.decode("utf-8-sig").splitlines() if line.strip()]
    except UnicodeError as exc:
        raise UpdateError("Файл версии должен быть в UTF-8.") from exc
    if not lines or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.+_-]{0,79}", lines[0]):
        raise UpdateError("В первой строке файла должна быть версия, например 1.0.1.")
    if len(lines) == 1:
        return Release(lines[0])
    if len(lines) != 2 or not re.fullmatch(r"sha256=[a-fA-F0-9]{64}", lines[1], re.IGNORECASE):
        raise UpdateError("Допустимая вторая строка файла версии: sha256=<контрольная сумма архива>.")
    return Release(lines[0], lines[1].split("=", 1)[1].lower())


def is_frozen_windows():
    return sys.platform == "win32" and getattr(sys, "frozen", False)


class DownloadBuffer(io.BytesIO):
    def write(self, data):
        if self.tell() + len(data) > MAX_VERSION_BYTES:
            raise UpdateError("Файл версии слишком большой.")
        return super().write(data)


class DownloadFile(io.BufferedWriter):
    def __init__(self, path, total, progress, check_cancel):
        super().__init__(open(path, "wb", buffering=0))
        self.total = total
        self.progress = progress
        self.check_cancel = check_cancel

    def write(self, data):
        self.check_cancel()
        if self.tell() + len(data) > self.total:
            raise UpdateError("Размер архива превышает заявленный размер на диске.")
        result = super().write(data)
        self.progress("Скачивание архива", self.tell(), self.total)
        return result


def _safe_components(name):
    if "\\" in name or name.startswith("/") or "\x00" in name:
        raise UpdateError(f"Недопустимый путь в архиве: {name!r}")
    components = name.rstrip("/").split("/")
    if not components or not all(valid_windows_name(part) for part in components):
        raise UpdateError(f"Недопустимый путь в архиве: {name!r}")
    return tuple(components)


def extract_archive(archive: Path, stage: Path, app: AppInfo, release: Release,
                    progress=lambda *args: None, check_cancel=lambda: None):
    """Extract only the expected program structure; reject path traversal and links."""
    exe_name = f"{app.name}.exe"
    expected = {exe_name.casefold(), "_internal"}
    with zipfile.ZipFile(archive) as zipped:
        entries = []
        for info in zipped.infolist():
            check_cancel()
            # orig_filename retains problematic NULs that ZipInfo.filename can truncate.
            parts = _safe_components(info.orig_filename)
            kind = stat.S_IFMT(info.external_attr >> 16)
            if info.flag_bits & 1 or kind not in (0, stat.S_IFREG, stat.S_IFDIR):
                raise UpdateError("Архив содержит ссылку, специальный или зашифрованный файл.")
            entries.append((info, parts))
        if not entries:
            raise UpdateError("Архив пуст.")

        roots = {parts[0].casefold() for _, parts in entries}
        # Support both contents of dist/<name> and a single enclosing <name> directory.
        strip_root = roots == {app.name.casefold()} and any(len(parts) > 1 for _, parts in entries)
        allowed_optional = {"читать.txt", "install_yadisk_uploader.bat", f"{app.name.casefold()}_version.txt",
                            PurePosixPath(app.windows_version_file).name.casefold()}
        files = {}
        directories = {}
        seen = set()
        for info, original in entries:
            parts = original[1:] if strip_root else original
            if not parts:
                if not info.is_dir():
                    raise UpdateError("Некорректный корень архива.")
                continue
            top = parts[0].casefold()
            key = tuple(part.casefold() for part in parts)
            if key in seen:
                raise UpdateError("Архив содержит повторяющиеся пути.")
            seen.add(key)
            if top not in expected:
                if top in allowed_optional and len(parts) == 1 and not info.is_dir():
                    # Optional installer/readme/version metadata aren't replaced by the updater.
                    continue
                raise UpdateError(f"Лишний файл или каталог в архиве: {original[0]}")
            if top == exe_name.casefold() and (len(parts) != 1 or info.is_dir()):
                raise UpdateError("В корне архива должен быть EXE-файл.")
            if top == "_internal" and len(parts) == 1 and not info.is_dir():
                raise UpdateError("_internal должен быть каталогом.")
            if info.is_dir():
                directories[key] = parts
            else:
                files[key] = (info, parts)

        for key in (*files, *directories):
            if any(key[:i] in files for i in range(1, len(key))):
                raise UpdateError("В архиве один путь одновременно является файлом и каталогом.")
        config_key = ("_internal", "config", "config.json")
        helper_key = ("_internal", "updater", "install_update.ps1")
        if (exe_name.casefold(),) not in files or config_key not in files or helper_key not in files:
            raise UpdateError(f"Архив должен содержать {exe_name}, _internal/config/config.json и _internal/updater/install_update.ps1.")

        config_info = files[config_key][0]
        if config_info.file_size > MAX_CONFIG_BYTES:
            raise UpdateError("config.json в архиве слишком большой.")
        with zipped.open(config_info) as source:
            data = source.read(MAX_CONFIG_BYTES + 1)
        if len(data) > MAX_CONFIG_BYTES:
            raise UpdateError("config.json в архиве слишком большой.")
        try:
            new_config = parse_routing(json.loads(data.decode("utf-8-sig")))
        except (ValueError, UnicodeError, RecursionError) as exc:
            raise UpdateError("В архиве некорректный config.json.") from exc
        if new_config.app is None or new_config.app.name != app.name or new_config.app.version != release.version:
            raise UpdateError("Имя или версия внутри архива не совпадает с файлом версии на Яндекс.Диске.")
        with zipped.open(files[(exe_name.casefold(),)][0]) as source:
            if source.read(2) != b"MZ":
                raise UpdateError("В архиве отсутствует корректный Windows EXE.")

        total = sum(info.file_size for info, _ in files.values())
        stage.mkdir(parents=True, exist_ok=False)
        if total > shutil.disk_usage(stage).free:
            raise UpdateError("Недостаточно места для распаковки архива.")
        done = 0
        for parts in directories.values():
            check_cancel()
            stage.joinpath(*parts).mkdir(parents=True, exist_ok=True)
        for info, parts in files.values():
            check_cancel()
            target = stage.joinpath(*parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            with zipped.open(info) as source, target.open("xb") as destination:
                while chunk := source.read(CHUNK_SIZE):
                    check_cancel()
                    destination.write(chunk)
                    done += len(chunk)
                    progress("Проверка и распаковка архива", done, total)
            # ZipExtFile verifies the entry CRC while reading it to EOF.
        progress("Архив подготовлен", total, total)


class UpdateService:
    def __init__(self, app: AppInfo, token: str, *, disk_factory=None, config_path=None):
        self.app = app
        self.token = token
        self.config_path = config_path
        self.disk_factory = disk_factory or (lambda: yadisk.YaDisk(
            token=token, default_args={"timeout": (15, 60), "n_retries": 2, "retry_interval": 2}))

    def remote(self, filename):
        return f"{self.app.update_path.rstrip('/')}/{filename}"

    def check(self) -> Release:
        try:
            with self.disk_factory() as disk, DownloadBuffer() as buffer:
                archive = disk.get_meta(self.app.windows_archive, fields=["type", "size"])
                if archive.type != "file":
                    raise UpdateNotFound()
                path = self.app.windows_version_file
                meta = disk.get_meta(path, fields=["type", "size"])
                if meta.type != "file":
                    raise UpdateNotFound()
                size = meta.size
                if size is None or size > MAX_VERSION_BYTES:
                    raise UpdateError("Некорректный размер файла версии.")
                disk.download(path, buffer, timeout=(10, 30))
                if buffer.tell() != size:
                    raise UpdateError("Размер файла версии не совпадает с размером на диске.")
                buffer.truncate(buffer.tell())
                return parse_release(buffer.getvalue())
        except yadisk.exceptions.PathNotFoundError as exc:
            raise UpdateNotFound() from exc

    def prepare(self, release: Release, progress=lambda *args: None,
                should_cancel=lambda: False) -> PreparedUpdate:
        def check_cancel():
            if should_cancel():
                raise UpdateCancelled("Обновление отменено.")

        work = Path(tempfile.mkdtemp(prefix="yadisk-update-"))
        archive = work / "update.zip"
        stage = work / "stage"
        try:
            check_cancel()
            with self.disk_factory() as disk:
                path = self.app.windows_archive
                meta = disk.get_meta(path, fields=["type", "size"])
                if meta.type != "file":
                    raise UpdateNotFound()
                total = meta.size
                if not isinstance(total, int) or total <= 0:
                    raise UpdateError("Архив обновления пуст или не найден.")
                if total > shutil.disk_usage(work).free:
                    raise UpdateError("Недостаточно места для скачивания архива.")
                progress("Скачивание архива", 0, total)
                with DownloadFile(archive, total, progress, check_cancel) as stream:
                    disk.download(path, stream, timeout=(15, 180), n_retries=2)
                    stream.truncate(stream.tell())
            check_cancel()
            if archive.stat().st_size != total:
                raise UpdateError("Размер скачанного архива не совпадает с размером на диске.")
            if release.sha256:
                digest = hashlib.sha256()
                done = 0
                with archive.open("rb") as file:
                    while chunk := file.read(CHUNK_SIZE):
                        check_cancel()
                        digest.update(chunk)
                        done += len(chunk)
                        progress("Проверка SHA-256", done, total)
                if digest.hexdigest() != release.sha256:
                    raise UpdateError("Контрольная сумма архива не совпадает. Обновление отменено.")
            extract_archive(archive, stage, self.app, release, progress, check_cancel)
            # Keep manually configured update locations across replacement of the bundle.
            config_path = stage / "_internal/config/config.json"
            config = json.loads(config_path.read_text(encoding="utf-8-sig"))
            if self.config_path is not None:
                previous = ConfigService(self.config_path).load_document()
                parse_routing(previous)
                migrate_update_locations(previous, config)
                previous.setdefault("app", {})["version"] = config["app"]["version"]
                if "android" in config:
                    previous.setdefault("android", {})["version_code"] = config["android"]["version_code"]
                config = previous
            else:
                config["app"]["update_path"] = self.app.update_path
                for key in ("windows_archive_path", "windows_version_path", "android_apk_path", "android_version_path"):
                    value = getattr(self.app, key)
                    if value is None:
                        config["app"].pop(key, None)
                    else:
                        config["app"][key] = value
            config_path.write_text(json.dumps(config, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            archive.unlink()
            check_cancel()
            return PreparedUpdate(work, stage, release)
        except yadisk.exceptions.PathNotFoundError as exc:
            shutil.rmtree(work, ignore_errors=True)
            raise UpdateNotFound() from exc
        except (zipfile.BadZipFile, zipfile.LargeZipFile) as exc:
            shutil.rmtree(work, ignore_errors=True)
            raise UpdateError("Архив повреждён или имеет неподдерживаемый формат.") from exc
        except Exception:
            shutil.rmtree(work, ignore_errors=True)
            raise

    def launch_install(self, prepared: PreparedUpdate):
        if not is_frozen_windows():
            raise UpdateError("Установка обновлений доступна только в Windows EXE-сборке.")
        executable = Path(sys.executable).resolve()
        if executable.name.casefold() != f"{self.app.name}.exe".casefold():
            raise UpdateError("Имя запущенного EXE не совпадает с app.name в config.json.")
        if not HELPER_PATH.is_file():
            raise UpdateError("В текущей сборке отсутствует вспомогательный установщик.")
        # Verify write access before closing the original application.
        with tempfile.NamedTemporaryFile(dir=executable.parent):
            pass
        required = sum(file.stat().st_size for file in prepared.stage_dir.rglob("*") if file.is_file())
        if required > shutil.disk_usage(executable.parent).free:
            raise UpdateError("Недостаточно места в папке установки.")
        helper = prepared.work_dir / "install_update.ps1"
        shutil.copyfile(HELPER_PATH, helper)
        powershell = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32/WindowsPowerShell/v1.0/powershell.exe"
        if not powershell.is_file():
            raise UpdateError("Не найден Windows PowerShell.")
        # PyInstaller modifies the DLL search path; restore the normal Windows search
        # for the external PowerShell process. The running app is closing afterwards.
        import ctypes
        ctypes.windll.kernel32.SetDllDirectoryW(None)
        try:
            subprocess.Popen(
                [str(powershell), "-NoLogo", "-NoProfile", "-STA", "-ExecutionPolicy", "Bypass",
                 "-File", str(helper), "-ParentPid", str(os.getpid()),
                 "-InstallDir", str(executable.parent), "-StageDir", str(prepared.stage_dir),
                 "-ExeName", executable.name, "-WorkDir", str(prepared.work_dir)],
                cwd=str(prepared.work_dir), creationflags=subprocess.CREATE_NO_WINDOW,
                close_fds=True,
            )
        finally:
            bundle_dir = getattr(sys, "_MEIPASS", None)
            if bundle_dir:
                ctypes.windll.kernel32.SetDllDirectoryW(str(bundle_dir))

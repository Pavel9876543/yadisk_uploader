"""One shared UTF-8 date/suffix registry on Yandex.Disk, used by Windows and Android."""

import io
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import PurePosixPath

import yadisk

from services.config_service import AppInfo, ConfigError, validate_suffix

MAX_REGISTRY_BYTES = 8 * 1024 * 1024


class SuffixServiceError(RuntimeError):
    pass


def parse_registry(raw: bytes) -> dict[date, str]:
    if len(raw) > MAX_REGISTRY_BYTES:
        raise SuffixServiceError("Файл приписок слишком большой.")
    result = {}
    try:
        # Human-readable text, one calendar date followed by one space and the suffix.
        for line_num, line in enumerate(raw.decode("utf-8-sig").splitlines(), 1):
            if not line.strip():
                continue
            if len(line) < 12 or line[4] != "." or line[7] != "." or line[10] != " ":
                raise ValueError(f"строка {line_num}: ожидается ГГГГ.ММ.ДД Приписка")
            key = date.fromisoformat(line[:10].replace(".", "-"))
            if key.strftime("%Y.%m.%d") != line[:10] or key in result:
                raise ValueError(f"строка {line_num}: некорректная или повторяющаяся дата")
            suffix = validate_suffix(line[11:])
            if not suffix:
                raise ValueError(f"строка {line_num}: пустая приписка")
            result[key] = suffix
    except (ValueError, UnicodeError) as exc:
        raise SuffixServiceError(f"Некорректный файл приписок: {exc}") from exc
    return result


def serialize_registry(records: dict[date, str]) -> bytes:
    text = "".join(f"{key:%Y.%m.%d} {validate_suffix(suffix)}\n"
                   for key, suffix in sorted(records.items()) if suffix)
    raw = text.encode("utf-8")
    if len(raw) > MAX_REGISTRY_BYTES:
        raise SuffixServiceError("Файл приписок слишком большой.")
    return raw


class BoundedBuffer(io.BytesIO):
    def write(self, data):
        if self.tell() + len(data) > MAX_REGISTRY_BYTES:
            raise SuffixServiceError("Файл приписок слишком большой.")
        return super().write(data)


class DateSuffixService:
    def __init__(self, app: AppInfo, token: str, *, disk_factory=None):
        self.app = app
        self.path = app.registry_path
        self.lock_path = f"{self.path}.lock"
        self.disk_factory = disk_factory or (lambda: yadisk.YaDisk(
            token=token, default_args={"timeout": (10, 30), "n_retries": 1, "retry_interval": 1}))

    def _require_parent(self, disk):
        parent = str(PurePosixPath(self.path).parent)
        try:
            meta = disk.get_meta(parent, fields=["type"])
        except yadisk.exceptions.PathNotFoundError as exc:
            raise SuffixServiceError(
                f"Папка для приписок не найдена на Яндекс.Диске: {parent}. "
                "Создайте её вручную или исправьте app.date_suffixes_path в JSON.") from exc
        if meta.type != "dir":
            raise SuffixServiceError(f"Вместо папки для приписок найден файл: {parent}.")

    def _read(self, disk):
        self._require_parent(disk)
        try:
            meta = disk.get_meta(self.path, fields=["size", "type"])
        except yadisk.exceptions.PathNotFoundError:
            return {}
        if meta.type != "file" or not isinstance(meta.size, int) or not 0 <= meta.size <= MAX_REGISTRY_BYTES:
            raise SuffixServiceError("Некорректный размер файла приписок.")
        with BoundedBuffer() as stream:
            # Missing resource after metadata read is a real race/error, not an empty registry.
            disk.download(self.path, stream)
            if stream.tell() != meta.size:
                raise SuffixServiceError("Файл приписок изменился во время чтения. Повторите попытку.")
            stream.truncate(stream.tell())
            return parse_registry(stream.getvalue())

    def lookup(self, day: date) -> str | None:
        with self.disk_factory() as disk:
            return self._read(disk).get(day)

    def save(self, day: date, suffix: str) -> None:
        """Serialize concurrent writes by atomically creating the shared lock directory."""
        suffix = validate_suffix(suffix)
        with self.disk_factory() as disk:
            self._require_parent(disk)
            try:
                # Do not retry mkdir a second time after an uncertain response: that could
                # mistake our own existing directory for a lock held by another client.
                disk.mkdir(self.lock_path, n_retries=0)
            except yadisk.exceptions.PathExistsError as exc:
                raise SuffixServiceError("Файл приписок заблокирован текущей или незавершённой операцией. "
                                         "Если другие устройства уже закончили работу, в настройках нажмите "
                                         "«Снять зависшую блокировку». Путь: " + self.lock_path) from exc
            save_error = None
            try:
                records = self._read(disk)
                if suffix:
                    records[day] = suffix
                else:
                    records.pop(day, None)
                with io.BytesIO(serialize_registry(records)) as stream:
                    disk.upload(stream, self.path, overwrite=True, timeout=(10, 30),
                                spoof_user_agent=False)
                if self._read(disk) != records:
                    raise SuffixServiceError(f"Не удалось подтвердить сохранение приписок: {self.path}.")
            except Exception as exc:
                save_error = exc
                raise
            finally:
                try:
                    disk.remove(self.lock_path, permanently=True, wait=True, poll_timeout=60)
                except yadisk.exceptions.PathNotFoundError:
                    pass
                except Exception as exc:
                    if save_error is None:
                        raise SuffixServiceError(
                            "Приписка сохранена, но не удалось снять блокировку файла. "
                            f"Проверьте блокировку {self.lock_path} на Яндекс.Диске.") from exc


    def release_stale_lock(self):
        """Explicit recovery only; never expire an active writer automatically."""
        with self.disk_factory() as disk:
            try:
                meta = disk.get_meta(self.lock_path, fields=["type", "modified"])
            except yadisk.exceptions.PathNotFoundError:
                return False
            modified = getattr(meta, "modified", None)
            if isinstance(modified, str):
                try:
                    modified = datetime.fromisoformat(modified.replace("Z", "+00:00"))
                except ValueError:
                    modified = None
            if (meta.type != "dir" or not isinstance(modified, datetime) or modified.tzinfo is None
                    or (datetime.now(timezone.utc) - modified).total_seconds() < 900):
                raise SuffixServiceError("Блокировка создана менее 15 минут назад или её возраст неизвестен. "
                                         "Дождитесь завершения работы других устройств и повторите позже.")
            if list(disk.listdir(self.lock_path)):
                raise SuffixServiceError("В блокировке есть данные; автоматическое удаление запрещено.")
            try:
                current = disk.get_meta(self.lock_path, fields=["type", "modified"])
            except yadisk.exceptions.PathNotFoundError:
                return False
            if current.type != "dir" or getattr(current, "modified", None) != getattr(meta, "modified", None):
                raise SuffixServiceError("Блокировка изменилась. Дождитесь завершения работы других устройств.")
            disk.remove(self.lock_path, permanently=True, wait=True, poll_timeout=60)
            return True

    def inspect(self, day, destinations):
        with self.disk_factory() as disk:
            return _inspect_folders(self, disk, day, destinations)

    def rename(self, day, destinations, selected):
        with self.disk_factory() as disk:
            current = _inspect_folders(self, disk, day, destinations)
            if selected not in current.matches or selected.source == selected.target or selected.conflict:
                raise SuffixServiceError("Папка или сохранённая приписка изменились. Проверьте дату заново.")
            disk.move(selected.source, selected.target, overwrite=False, wait=True, poll_timeout=300)


def _join(parent, name):
    return f"{parent.rstrip('/')}/{name}"


def folder_plans(destinations, day, suffix):
    """Deduplicate date-folder parents across photo/video leaves, ignoring the suffix."""
    import re
    from datetime import date as calendar_date

    marker = "__YADISK_DATE_SLOT__"
    today = calendar_date.today()
    base = day.strftime("%Y.%m.%d")
    plans = {}
    for destination in destinations:
        parts = destination.yadisk_path.format(
            R=today.strftime("%Y"), year=day.strftime("%Y"), date=marker).strip("/").split("/")
        for i, segment in enumerate(parts):
            if marker not in segment:
                continue
            parent = "/" + "/".join(parts[:i])
            target = segment.replace(marker, base + (" " + suffix if suffix else ""))
            pattern = re.compile(re.escape(segment).replace(marker, re.escape(base) + r"(?: .+)?") + "$")
            plans[(parent, target)] = pattern
            break
    return plans



@dataclass(frozen=True)
class DateFolder:
    source: str
    target: str
    conflict: bool


@dataclass(frozen=True)
class DateFolderReport:
    suffix: str
    matches: tuple[DateFolder, ...]
    missing: tuple[str, ...]


def _inspect_folders(service, disk, day, destinations):
    suffix = service._read(disk).get(day, "")
    matches = []
    missing = []
    listed = {}
    for (parent, target), pattern in folder_plans(destinations, day, suffix).items():
        if parent not in listed:
            try:
                listed[parent] = {item.name: item.type for item in disk.listdir(parent)}
            except yadisk.exceptions.PathNotFoundError:
                listed[parent] = {}
        names = listed[parent]
        found = [name for name, kind in names.items() if kind == "dir" and pattern.fullmatch(name)]
        if not found:
            missing.append(_join(parent, target))
        for name in sorted(found):
            matches.append(DateFolder(_join(parent, name), _join(parent, target),
                                      name != target and target in names))
    return DateFolderReport(suffix, tuple(matches), tuple(missing))



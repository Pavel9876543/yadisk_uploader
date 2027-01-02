"""Tracked routing rules and separate, machine-local source-folder preferences."""

import json
import os
import sys
import tempfile
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from string import Formatter
import re

from utils.logger import logger

CONFIG_PATH = Path(__file__).resolve().parents[1] / "config" / "config.json"


def user_data_dir() -> Path:
    if sys.platform == "win32":
        return Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming") / "YadiskUploader"
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "yadisk_uploader"


class ConfigError(ValueError):
    """Invalid routing configuration; never silently upload to a fallback destination."""


@dataclass(frozen=True)
class Destination:
    id: str
    label: str
    yadisk_path: str
    extensions: tuple[str, ...]

    def resolve_path(self, selected_date: date, suffix: str = "", *, today: date | None = None) -> str:
        suffix = validate_suffix(suffix)
        today = today or date.today()
        date_value = selected_date.strftime("%Y.%m.%d")
        if suffix:
            date_value += " " + suffix
        return self.yadisk_path.format(R=today.strftime("%Y"),
                                       year=selected_date.strftime("%Y"), date=date_value)


@dataclass(frozen=True)
class Question:
    question: str
    options: tuple["Option", ...]


@dataclass(frozen=True)
class Option:
    label: str
    target: Destination | Question


@dataclass(frozen=True)
class AppInfo:
    name: str
    version: str
    update_path: str
    date_suffixes_path: str | None = None
    windows_archive_path: str | None = None
    windows_version_path: str | None = None
    android_apk_path: str | None = None
    android_version_path: str | None = None
    settings_path: str | None = None

    @property
    def settings_file(self) -> str:
        return self.settings_path or f"{self.registry_path.rsplit('/', 1)[0]}/{self.name}_settings.json"

    @property
    def windows_archive(self) -> str:
        return self.windows_archive_path or f"{self.update_path.rstrip('/')}/{self.name}.zip"

    @property
    def windows_version_file(self) -> str:
        return self.windows_version_path or f"{self.update_path.rstrip('/')}/{self.name}_version.txt"

    @property
    def android_apk(self) -> str:
        return self.android_apk_path or f"{self.update_path.rstrip('/')}/{self.name}_android.apk"

    @property
    def android_version_file(self) -> str:
        return self.android_version_path or f"{self.update_path.rstrip('/')}/{self.name}_android_version.txt"

    @property
    def registry_path(self) -> str:
        return self.date_suffixes_path or f"{self.update_path.rstrip('/')}/{self.name}_date_suffixes.txt"


@dataclass(frozen=True)
class RoutingConfig:
    root: Question
    destinations: tuple[Destination, ...]
    date_suffixes: tuple[str, ...]
    app: AppInfo | None = None
    ask_date_suffix: bool = False


def _text(data, key):
    value = data.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ConfigError(f"Поле «{key}» должно быть непустой строкой.")
    return value.strip()


def validate_suffix(value: str) -> str:
    value = value.strip()
    if any(char in '/\\<>:"|?*' or ord(char) < 32 for char in value) or value in (".", ".."):
        raise ConfigError("Приписка не должна содержать разделители пути и запрещённые символы.")
    return value


def valid_windows_name(value: str) -> bool:
    # Applies both to program names and every component extracted from a ZIP.
    if not value or value in (".", "..") or value[-1] in ". ":
        return False
    if any(ord(char) < 32 or char in '/\\<>:"|?*' for char in value):
        return False
    stem = value.split(".", 1)[0].rstrip(" ").upper()
    return stem not in {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$",
                        *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}


def parse_app_info(data) -> AppInfo:
    if not isinstance(data, dict):
        raise ConfigError("app должен быть объектом JSON.")
    name = _text(data, "name")
    version = _text(data, "version")
    path = _text(data, "update_path")
    if len(name) > 100 or not valid_windows_name(name) or name.lower().endswith(".exe"):
        raise ConfigError("app.name: укажите допустимое имя программы без .exe.")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.+_-]{0,79}", version):
        raise ConfigError("app.version: укажите версию, например 1.0.0.")
    if not path.startswith("/") or "\\" in path or any(p in (".", "..") for p in path.split("/")):
        raise ConfigError("app.update_path: укажите путь от корня Яндекс.Диска, начиная с /.")
    registry_path = None
    if "date_suffixes_path" in data:
        registry_path = _text(data, "date_suffixes_path")
        if (not registry_path.startswith("/") or "\\" in registry_path
                or any(ord(char) < 32 or ord(char) == 127 for char in registry_path)
                or any(part in (".", "..") for part in registry_path.split("/"))
                or len(registry_path.rsplit("/", 1)[-1]) <= 4 or not registry_path.lower().endswith(".txt")):
            raise ConfigError("app.date_suffixes_path: укажите полный путь к текстовому файлу .txt от корня Яндекс.Диска.")
    if any(ord(char) < 32 or ord(char) == 127 for char in path):
        raise ConfigError("app.update_path: путь содержит управляющие символы.")
    updates = {}
    for key, suffix in (("windows_archive_path", ".zip"), ("windows_version_path", ".txt"),
                        ("android_apk_path", ".apk"), ("android_version_path", ".txt"), ("settings_path", ".json")):
        if key not in data:
            continue
        value = _text(data, key)
        basename = value.rsplit("/", 1)[-1]
        if (not value.startswith("/") or "\\" in value
                or any(ord(char) < 32 or ord(char) == 127 for char in value)
                or any(part in (".", "..") for part in value.split("/"))
                or not valid_windows_name(basename) or len(basename) <= len(suffix)
                or not basename.lower().endswith(suffix)):
            raise ConfigError(f"app.{key}: укажите полный путь к файлу {suffix} от корня Яндекс.Диска.")
        updates[key] = value
    return AppInfo(name, version, path.rstrip("/") or "/", registry_path, **updates)


def parse_routing(data) -> RoutingConfig:
    destinations = {}

    def parse_question(node):
        if not isinstance(node, dict):
            raise ConfigError("Вопрос должен быть объектом JSON.")
        question = _text(node, "question")
        options = node.get("options")
        if not isinstance(options, list) or not options:
            raise ConfigError(f"У вопроса «{question}» нет вариантов ответа.")
        parsed = []
        labels = set()
        for option in options:
            if not isinstance(option, dict):
                raise ConfigError(f"Некорректный ответ на вопрос «{question}».")
            label = _text(option, "label")
            if label in labels:
                raise ConfigError(f"Повторяющийся вариант «{label}» в вопросе «{question}».")
            labels.add(label)
            if "options" in option or "question" in option:
                if any(key in option for key in ("id", "extensions", "yadisk_path")):
                    raise ConfigError(f"«{label}»: у промежуточного вопроса не должно быть параметров загрузки.")
                target = parse_question(option)
            else:
                identifier = _text(option, "id")
                if identifier in destinations:
                    raise ConfigError(f"Повторяющийся id: {identifier}.")
                path = _text(option, "yadisk_path")
                for alias, canonical in (("<data>", "{date}"), ("<date>", "{date}"), ("{data}", "{date}"),
                                         ("<year>", "{year}"), ("<R>", "{R}")):
                    path = path.replace(alias, canonical)
                if not path.startswith("/") or "\\" in path or any(p in (".", "..") for p in path.split("/")):
                    raise ConfigError(f"«{label}»: путь должен начинаться с / и вести от корня Яндекс.Диска.")
                try:
                    for _, field, spec, conversion in Formatter().parse(path):
                        if field is not None and (field not in ("R", "year", "date") or spec or conversion):
                            raise ConfigError(f"«{label}»: в пути разрешены только {{R}}, {{year}} и {{date}}.")
                except ValueError as exc:
                    raise ConfigError(f"«{label}»: некорректный шаблон пути: {exc}") from exc
                extensions = option.get("extensions")
                if not isinstance(extensions, list) or not extensions:
                    raise ConfigError(f"«{label}»: укажите список расширений файлов.")
                normalized = []
                for item in extensions:
                    if not isinstance(item, str):
                        raise ConfigError(f"«{label}»: расширение должно быть строкой.")
                    ext = "." + item.strip().lower().lstrip(".")
                    if len(ext) < 2 or not ext[1:].isalnum():
                        raise ConfigError(f"«{label}»: некорректное расширение {item!r}.")
                    if ext not in normalized:
                        normalized.append(ext)
                target = Destination(identifier, label, path, tuple(normalized))
                destinations[identifier] = target
            parsed.append(Option(label, target))
        return Question(question, tuple(parsed))

    root = parse_question(data)
    suffixes = data.get("date_suffixes", [])
    if not isinstance(suffixes, list) or not all(isinstance(item, str) for item in suffixes):
        raise ConfigError("date_suffixes должен быть списком строк.")
    suffixes = tuple(dict.fromkeys(validate_suffix(item) for item in suffixes if item.strip()))
    ask_date_suffix = data.get("ask_date_suffix", False)
    if not isinstance(ask_date_suffix, bool):
        raise ConfigError("ask_date_suffix должен быть true или false.")
    return RoutingConfig(root, tuple(destinations.values()), suffixes,
                         parse_app_info(data["app"]) if "app" in data else None,
                         ask_date_suffix)


def migrate_update_locations(data, bundled):
    """Move only known 1.1.3/1.1.4 defaults and the reported folder typo."""
    app = data.get("app", {})
    if app.get("version") not in ("1.1.3", "1.1.4") or bundled.get("app", {}).get("version") not in ("1.1.5", "1.1.6"):
        return False
    previous = {
        "android_apk_path": ("/Медиатека/Софт/Windows/YadiskUploader_android.apk",),
        "android_version_path": ("/Медиатека/Софт/Windows/YadiskUploader_android_версия.txt",),
        "date_suffixes_path": (
            "/Программы/YadiskUploader/YadiskUploader_date_suffixes.txt",
            "/Медиатека/Программный_данные/YadiskUploader_date_suffixes.txt",
        ),
    }
    changed = False
    if "settings_path" not in app and "settings_path" in bundled["app"]:
        app["settings_path"] = bundled["app"]["settings_path"]
        changed = True
    for key, values in previous.items():
        if app.get(key) in values:
            app[key] = bundled["app"][key]
            changed = True
    return changed


class ConfigService:
    def __init__(self, config_path=None, settings_path=None):
        self.config_path = Path(config_path) if config_path is not None else CONFIG_PATH
        self.settings_path = Path(settings_path) if settings_path is not None else user_data_dir() / "local_paths.json"

    def load(self) -> RoutingConfig:
        try:
            with self.config_path.open(encoding="utf-8-sig") as file:
                return parse_routing(json.load(file))
        except (OSError, UnicodeError, json.JSONDecodeError, RecursionError) as exc:
            raise ConfigError(f"Не удалось прочитать {self.config_path}: {exc}") from exc

    def load_document(self) -> dict:
        try:
            data = json.loads(self.config_path.read_text(encoding="utf-8-sig"))
            if not isinstance(data, dict):
                raise ConfigError("Конфигурация должна быть объектом JSON.")
            return data
        except (OSError, ValueError, RecursionError) as exc:
            raise ConfigError(f"Не удалось прочитать конфигурацию: {exc}") from exc

    def save_document(self, data: dict, expected: dict) -> RoutingConfig:
        result = parse_routing(data)
        if self.load_document() != expected:
            raise ConfigError("JSON изменён вне программы. Нажмите «Перечитать», затем повторите изменения.")
        original = self.config_path.read_bytes()
        payload = (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
        def replace(path, content):
            temporary = None
            try:
                with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as file:
                    temporary = Path(file.name)
                    file.write(content)
                os.replace(temporary, path)
            finally:
                if temporary is not None:
                    temporary.unlink(missing_ok=True)
        replace(self.config_path.with_name(self.config_path.name + ".bak"), original)
        replace(self.config_path, payload)
        return result

    def load_local_paths(self) -> dict[str, str]:
        try:
            with self.settings_path.open(encoding="utf-8") as file:
                data = json.load(file)
            if not isinstance(data, dict):
                raise ValueError("Ожидался JSON-объект")
            return {key: value for key, value in data.items() if isinstance(value, str)}
        except FileNotFoundError:
            return {}
        except (OSError, ValueError) as exc:
            logger.warning("Не удалось прочитать локальные пути: %s", exc)
            raise ConfigError(f"Не удалось прочитать локальные пути: {exc}") from exc

    def save_local_paths(self, paths: dict[str, str]) -> None:
        self.settings_path.parent.mkdir(parents=True, exist_ok=True)
        # Atomic replacement; an interruption must not corrupt previous preferences.
        tmp_path = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.settings_path.parent,
                                             delete=False) as file:
                tmp_path = Path(file.name)
                json.dump(paths, file, ensure_ascii=False, indent=2)
                file.write("\n")
            os.replace(tmp_path, self.settings_path)
        finally:
            if tmp_path is not None:
                tmp_path.unlink(missing_ok=True)

"""Portable settings document and transactional local import."""
from copy import deepcopy
import io
import json
import os
from pathlib import Path
import tempfile

import yadisk
from services.config_service import ConfigError, parse_routing
from services.env_service import TOKEN_KEY

FORMAT = "YadiskUploader.settings"
MAX_BYTES = 2 * 1024 * 1024


def parse_settings(raw):
    if isinstance(raw, str) and len(raw.encode("utf-8")) > MAX_BYTES:
        raise ConfigError("JSON настроек слишком большой.")
    if isinstance(raw, bytes):
        if len(raw) > MAX_BYTES:
            raise ConfigError("JSON настроек слишком большой.")
        raw = raw.decode("utf-8-sig")
    data = json.loads(raw) if isinstance(raw, str) else deepcopy(raw)
    if not isinstance(data, dict):
        raise ConfigError("Настройки должны быть объектом JSON.")
    if "format" not in data:
        if set(data) == {"configuration"}:
            parse_routing(data["configuration"])
            return data
        parse_routing(data)
        return {"configuration": data}
    if data.get("format") != FORMAT or type(data.get("schema_version")) is not int or data["schema_version"] != 1:
        raise ConfigError("Неподдерживаемый формат экспорта настроек.")
    parse_routing(data.get("configuration"))
    platforms = data.get("platforms")
    if not isinstance(platforms, dict):
        raise ConfigError("В экспорте отсутствуют настройки платформ.")
    for platform, profile in platforms.items():
        if not isinstance(profile, dict):
            raise ConfigError("Некорректные настройки платформы.")
        token = profile.get("token")
        if not isinstance(token, str) or any(ord(c) < 32 for c in token) or len(token) > 16384:
            raise ConfigError("Некорректный токен в JSON.")
        paths = profile.get("local_paths")
        if not isinstance(paths, dict) or any(not isinstance(v, str) or '\x00' in v for v in paths.values()):
            raise ConfigError("Некорректные локальные папки в JSON.")
        if platform == "android" and any(v and not v.startswith("content://") for v in paths.values()):
            raise ConfigError("Папки Android должны содержать URI content://.")
    return data


def atomic_write(path, content):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as file:
            temporary = Path(file.name)
            file.write(content)
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


class SettingsTransfer:
    def __init__(self, service, env, profiles_path=None):
        self.service, self.env = service, env
        self.profiles_path = Path(profiles_path) if profiles_path else service.settings_path.with_name("platform_settings.json")

    def export(self):
        try:
            platforms = json.loads(self.profiles_path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            platforms = {}
        platforms["windows"] = {**platforms.get("windows", {}), "token": self.env.load_token(),
                                "local_paths": self.service.load_local_paths()}
        data = {"format": FORMAT, "schema_version": 1,
                "configuration": self.service.load_document(), "platforms": platforms}
        parse_settings(data)
        return (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8")

    def apply(self, document):
        data = parse_settings(document)
        previous = self.service.load_document()
        config = deepcopy(data["configuration"])
        if "app" in config and "app" in previous:
            config["app"]["version"] = previous["app"]["version"]
        if "android" in previous:
            config["android"] = deepcopy(previous["android"])
        parse_routing(config)
        # ConfigService replaces config atomically as the final step; never roll an unrelated concurrent edit back.
        files = [self.service.config_path.with_name(self.service.config_path.name + ".bak"),
                 self.service.settings_path, self.env.env_path, self.profiles_path]
        snapshots = {path: path.read_bytes() if path.exists() else None for path in files}
        old_token = os.environ.get(TOKEN_KEY)
        try:
            platforms = data.get("platforms")
            if platforms is not None:
                profile = platforms.get("windows")
                if profile is None:
                    # A foreign export supplies the token, but never replaces Windows paths with Android URIs.
                    profile = platforms.get("android", {})
                    if profile.get("token"):
                        self.env.save_token(profile["token"])
                else:
                    self.service.save_local_paths(profile["local_paths"])
                    if profile["token"]:
                        self.env.save_token(profile["token"])
                    else:
                        self.env.env_path.parent.mkdir(parents=True, exist_ok=True)
                        from dotenv import set_key
                        self.env.env_path.touch(mode=0o600, exist_ok=True)
                        set_key(str(self.env.env_path), TOKEN_KEY, "", quote_mode="always")
                        os.environ[TOKEN_KEY] = ""
                atomic_write(self.profiles_path, json.dumps(platforms, ensure_ascii=False, indent=2).encode("utf-8"))
            return self.service.save_document(config, previous)
        except Exception:
            for path, content in snapshots.items():
                if content is None:
                    path.unlink(missing_ok=True)
                else:
                    atomic_write(path, content)
            if old_token is None:
                os.environ.pop(TOKEN_KEY, None)
            else:
                os.environ[TOKEN_KEY] = old_token
            raise


def download_settings(app, token, disk_factory=None):
    class Buffer(io.BytesIO):
        def write(self, data):
            if self.tell() + len(data) > MAX_BYTES:
                raise ConfigError("JSON настроек слишком большой.")
            return super().write(data)
    factory = disk_factory or (lambda: yadisk.YaDisk(token=token, default_args={"timeout": (15, 60), "n_retries": 2}))
    try:
        with factory() as disk, Buffer() as stream:
            meta = disk.get_meta(app.settings_file, fields=["type", "size"])
            if meta.type != "file":
                raise ConfigError("Файл настроек не найден.")
            if not isinstance(meta.size, int) or not 0 < meta.size <= MAX_BYTES:
                raise ConfigError("Некорректный размер JSON настроек.")
            disk.download(app.settings_file, stream)
            if stream.tell() != meta.size:
                raise ConfigError("JSON настроек скачан не полностью.")
            return parse_settings(stream.getvalue())
    except yadisk.exceptions.PathNotFoundError as exc:
        raise ConfigError("Файл настроек не найден.") from exc

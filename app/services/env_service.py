import os
from pathlib import Path

from dotenv import dotenv_values, set_key
import yadisk

from services.config_service import user_data_dir


LEGACY_ENV_PATH = Path(__file__).resolve().parents[2] / ".env"
ENV_PATH = user_data_dir() / ".env"
TOKEN_KEY = "YANDEX_TOKEN"


class EnvService:
    def __init__(self, env_path: Path = ENV_PATH):
        self.env_path = Path(env_path)

    def load_token(self) -> str:
        candidates = [self.env_path]
        if self.env_path == ENV_PATH:
            candidates.append(LEGACY_ENV_PATH)
        for path in candidates:
            if path.exists():
                values = dotenv_values(path)
                if TOKEN_KEY in values:
                    token = (values[TOKEN_KEY] or "").strip()
                    os.environ[TOKEN_KEY] = token
                    return token

        return os.getenv(TOKEN_KEY, "").strip()

    def save_token(self, token: str) -> Path:
        token = token.strip()
        if not token:
            raise ValueError("Токен Яндекс.Диска не указан")

        self.env_path.parent.mkdir(parents=True, exist_ok=True)
        self.env_path.touch(mode=0o600, exist_ok=True)
        set_key(
            self.env_path.as_posix(),
            TOKEN_KEY,
            token,
            quote_mode="never",
        )
        os.environ[TOKEN_KEY] = token
        return self.env_path

    def check_token(self, token: str) -> bool:
        token = token.strip()
        if not token:
            raise RuntimeError("Не найден токен Яндекс.Диска (.env)")

        try:
            client = yadisk.YaDisk(token=token)
            try:
                return bool(client.check_token(timeout=(10, 20), n_retries=0))
            finally:
                client.close()
        except Exception as exc:
            raise RuntimeError(str(exc)) from exc

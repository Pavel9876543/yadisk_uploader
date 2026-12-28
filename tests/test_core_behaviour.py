import os
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

import yadisk
from requests.exceptions import Timeout

from services.env_service import EnvService
from utils.error_translator import translate_exception


class EnvServiceTest(unittest.TestCase):
    def setUp(self):
        self.original_token = os.environ.get("YANDEX_TOKEN")

    def tearDown(self):
        if self.original_token is None:
            os.environ.pop("YANDEX_TOKEN", None)
        else:
            os.environ["YANDEX_TOKEN"] = self.original_token

    def test_saves_and_loads_token_from_env_file(self):
        with TemporaryDirectory() as tmp:
            env_path = Path(tmp) / ".env"
            service = EnvService(env_path)

            service.save_token("token-123")

            self.assertEqual(service.load_token(), "token-123")
            self.assertEqual(os.environ["YANDEX_TOKEN"], "token-123")
            self.assertIn(
                "YANDEX_TOKEN=token-123",
                env_path.read_text(encoding="utf-8"),
            )

    def test_env_file_token_overrides_process_env(self):
        with TemporaryDirectory() as tmp:
            env_path = Path(tmp) / ".env"
            env_path.write_text("YANDEX_TOKEN=file-token\n", encoding="utf-8")
            os.environ["YANDEX_TOKEN"] = "process-token"

            self.assertEqual(EnvService(env_path).load_token(), "file-token")

    def test_checks_token_with_yadisk(self):
        service = EnvService(Path("/tmp/not-used.env"))

        with patch("services.env_service.yadisk.YaDisk") as yadisk_cls:
            yadisk_cls.return_value.check_token.return_value = True

            self.assertTrue(service.check_token("token-123"))

        yadisk_cls.assert_called_once_with(token="token-123")


class ErrorTranslatorTest(unittest.TestCase):
    def test_uses_wrapped_yadisk_error(self):
        exc = RuntimeError("Ошибка загрузки файла:\nvideo.mp4")
        exc.__cause__ = yadisk.exceptions.ForbiddenError("forbidden")

        self.assertIn("Недостаточно прав", translate_exception(exc))

    def test_uses_wrapped_network_error(self):
        exc = RuntimeError("Ошибка загрузки файла:\nvideo.mp4")
        exc.__cause__ = Timeout("timeout")

        self.assertIn("интернет", translate_exception(exc))

    def test_translates_common_runtime_messages(self):
        self.assertIn(
            "Не найден токен",
            translate_exception(RuntimeError("Не найден токен Яндекс.Диска (.env)")),
        )
        self.assertIn(
            "Не указан путь",
            translate_exception(RuntimeError("Не указан путь на Яндекс.Диске")),
        )
        self.assertIn(
            "прервана",
            translate_exception(RuntimeError("Загрузка прервана пользователем")),
        )

    def test_fallback_error_contains_exception_class_and_message(self):
        message = translate_exception(ValueError("bad value"))

        self.assertIn("ValueError", message)
        self.assertIn("bad value", message)


if __name__ == "__main__":
    unittest.main()

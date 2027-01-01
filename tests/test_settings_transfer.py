import json
import os
from copy import deepcopy
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch, MagicMock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from services.config_service import CONFIG_PATH, ConfigService, parse_routing, migrate_update_locations
from services.env_service import EnvService
from services.settings_transfer import SettingsTransfer, parse_settings, download_settings
from services.update_service import UpdateService, Release
from test_update_service import MemoryDisk, make_archive
from PyQt5.QtWidgets import QApplication
from ui.main_window import MainWindow
from ui.qt_runtime import configure_qt_plugins


class SettingsTransferTest(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.document = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        self.document["custom"] = {"untouched": [1, "Все поля"]}
        self.path = self.root / "config.json"
        self.path.write_text(json.dumps(self.document, ensure_ascii=False), encoding="utf-8")
        self.service = ConfigService(self.path, self.root / "local_paths.json")
        self.env = EnvService(self.root / ".env")
        env_patch = patch.dict(os.environ, {"YANDEX_TOKEN": ""}); env_patch.start(); self.addCleanup(env_patch.stop)
        self.env.save_token("saved-token")
        self.service.save_local_paths({"video": "D:/Видео", "orphan": "D:/Прежняя категория"})
        self.transfer = SettingsTransfer(self.service, self.env)

    def test_full_export_roundtrip_keeps_every_configuration_field_token_and_folders(self):
        raw = self.transfer.export(); exported = parse_settings(raw)
        self.assertEqual(exported["configuration"], self.document)
        self.assertEqual(exported["platforms"]["windows"]["token"], "saved-token")
        self.env.save_token("changed")
        self.service.save_local_paths({})
        self.transfer.apply(raw)
        self.assertEqual(self.env.load_token(), "saved-token")
        self.assertEqual(self.service.load_local_paths(), {"video": "D:/Видео", "orphan": "D:/Прежняя категория"})
        self.assertEqual(self.service.load_document(), self.document)

    def test_foreign_export_preserves_platform_paths_and_can_be_exported_again(self):
        data = parse_settings(self.transfer.export())
        android = {"token": "phone-token", "local_paths": {"video": "content://docs/tree/video"}}
        data["platforms"] = {"android": android}
        self.transfer.apply(data)
        self.assertEqual(self.env.load_token(), "phone-token")
        self.assertEqual(self.service.load_local_paths()["video"], "D:/Видео")
        again = parse_settings(self.transfer.export())
        self.assertEqual(again["platforms"]["android"], android)

    def test_raw_config_updates_routes_but_preserves_token_folders_and_installed_version(self):
        data = deepcopy(self.document); data["app"]["version"] = "99.0.0"
        data["app"]["date_suffixes_path"] = "/Другие/Приписки.txt"
        self.transfer.apply(parse_settings(data))
        self.assertEqual(self.env.load_token(), "saved-token")
        self.assertEqual(self.service.load_local_paths()["video"], "D:/Видео")
        self.assertEqual(self.service.load().app.version, self.document["app"]["version"])
        self.assertEqual(self.service.load().app.registry_path, "/Другие/Приписки.txt")

    def test_invalid_export_never_changes_any_working_file(self):
        before = {p: p.read_bytes() for p in (self.path, self.env.env_path, self.service.settings_path)}
        data = parse_settings(self.transfer.export()); data["platforms"]["windows"]["token"] = "bad\nvalue"
        with self.assertRaises(ValueError): self.transfer.apply(data)
        for path, content in before.items(): self.assertEqual(path.read_bytes(), content)

    def test_failed_import_rolls_back_token_paths_profiles_and_does_not_change_config(self):
        data = parse_settings(self.transfer.export())
        data["platforms"]["windows"].update(token="new-token", local_paths={"video": "E:/New"})
        with patch.object(self.service, "save_document", side_effect=OSError("disk error")):
            with self.assertRaises(OSError): self.transfer.apply(data)
        self.assertEqual(self.env.load_token(), "saved-token")
        self.assertEqual(self.service.load_local_paths()["video"], "D:/Видео")
        self.assertFalse(self.transfer.profiles_path.exists())
        self.assertEqual(self.service.load_document(), self.document)

    def test_explicit_empty_token_replaces_saved_token(self):
        data = parse_settings(self.transfer.export()); data["platforms"]["windows"]["token"] = ""
        self.transfer.apply(data); self.assertEqual(self.env.load_token(), "")

    def test_remote_settings_uses_configured_path_and_validates_document(self):
        app = self.service.load().app; raw = self.transfer.export()
        disk = MemoryDisk({app.settings_file: raw})
        self.assertEqual(download_settings(app, "token", lambda: disk), parse_settings(raw))
        self.assertEqual(disk.downloaded, ["/Медиатека/Программные_данные/YadiskUploader/YadiskUploader_settings.json"])
        with self.assertRaisesRegex(ValueError, "не найден"):
            download_settings(app, "token", lambda: MemoryDisk({}))
        with self.assertRaises(ValueError): download_settings(app, "token", lambda: MemoryDisk({app.settings_file: b"{}"}))

    def test_known_paths_migrate_once_and_custom_paths_are_preserved(self):
        old = deepcopy(self.document); old["app"].update(version="1.1.4",
            android_apk_path="/Медиатека/Софт/Windows/YadiskUploader_android.apk",
            android_version_path="/Медиатека/Софт/Windows/YadiskUploader_android_версия.txt",
            date_suffixes_path="/Медиатека/Программный_данные/YadiskUploader_date_suffixes.txt")
        old["app"].pop("settings_path")
        self.assertTrue(migrate_update_locations(old, self.document))
        for key in ("android_apk_path", "android_version_path", "date_suffixes_path", "settings_path"):
            self.assertEqual(old["app"][key], self.document["app"][key])
        custom = deepcopy(self.document); custom["app"].update(version="1.1.4", android_apk_path="/Личное/Phone.apk", date_suffixes_path="/Личное/Dates.txt")
        migrate_update_locations(custom, self.document)
        self.assertEqual(custom["app"]["android_apk_path"], "/Личное/Phone.apk")
        self.assertEqual(custom["app"]["date_suffixes_path"], "/Личное/Dates.txt")

    def test_windows_update_migrates_known_paths_without_losing_custom_data(self):
        old = deepcopy(self.document); old["app"].update(version="1.1.4", android_apk_path="/Медиатека/Софт/Windows/YadiskUploader_android.apk")
        self.path.write_text(json.dumps(old), encoding="utf-8")
        archive = self.root / "release.zip"; make_archive(archive, version=self.document["app"]["version"])
        app = parse_routing(old).app; disk = MemoryDisk({app.windows_archive: archive.read_bytes()})
        work = self.root / "work"; work.mkdir()
        with patch("services.update_service.tempfile.mkdtemp", return_value=str(work)):
            prepared = UpdateService(app, "token", config_path=self.path, disk_factory=lambda: disk).prepare(Release(self.document["app"]["version"]))
        actual = json.loads((prepared.stage_dir / "_internal/config/config.json").read_text(encoding="utf-8"))
        self.assertEqual(actual, self.document)


class SelectionAndImportUiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        configure_qt_plugins(); cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.tmp = TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name); path = root / "config.json"; path.write_bytes(CONFIG_PATH.read_bytes())
        self.service = ConfigService(path, root / "local_paths.json"); self.env = EnvService(root / ".env")
        token_patch = patch.dict(os.environ, {"YANDEX_TOKEN": ""}); token_patch.start(); self.addCleanup(token_patch.stop)
        self.env.save_token("test-token")
        with patch("ui.main_window.ConfigService", return_value=self.service), patch("ui.main_window.EnvService", return_value=self.env):
            self.window = MainWindow()
        self.window.upload_worker.stop(); self.window.upload_thread.quit(); self.assertTrue(self.window.upload_thread.wait(2000)); self.addCleanup(self.window.close)

    def test_repeated_file_selection_accumulates_deduplicates_and_only_cross_removes(self):
        with patch("ui.main_window.QFileDialog.getOpenFileNames", side_effect=[(["a.jpg"], ""), (["b.jpg", "a.jpg"], ""), ([], "")]):
            for _ in range(3): self.window._browse_files()
        self.assertEqual(self.window._source_files, (Path("a.jpg"), Path("b.jpg")))
        self.assertTrue(self.window.source_input.isReadOnly())
        self.window.remove_file_buttons[0].click()
        self.assertEqual(self.window._source_files, (Path("b.jpg"),))
        self.window.clear_source_button.click(); self.assertEqual(self.window._source_files, ())
        self.assertFalse(self.window.source_input.isReadOnly())

    def test_folder_selection_still_replaces_one_folder_and_cancel_keeps_it(self):
        with patch("ui.main_window.QFileDialog.getExistingDirectory", side_effect=["D:/First", "E:/Second", ""]):
            for _ in range(3): self.window._browse_source_folder()
        self.assertEqual(self.window.source_input.text(), "E:/Second"); self.assertEqual(self.window._source_files, ())

    def test_import_confirmation_recommends_export_and_cancel_never_applies(self):
        dialog = MagicMock(); export, apply, cancel = object(), object(), object()
        dialog.addButton.side_effect = [export, apply, cancel]; dialog.clickedButton.return_value = cancel
        with patch("ui.main_window.QMessageBox", return_value=dialog), patch.object(self.window, "_apply_settings_import") as apply_settings:
            self.window._confirm_settings_import({"configuration": {}})
            apply_settings.assert_not_called()
        self.assertIn("сначала экспортировать", dialog.setText.call_args.args[0])

    def test_export_cannot_overwrite_the_live_configuration_file(self):
        before = self.service.config_path.read_bytes()
        with patch("ui.main_window.QFileDialog.getSaveFileName", return_value=(str(self.service.config_path), "")), patch("ui.main_window.QMessageBox.warning"):
            self.assertFalse(self.window._export_settings())
        self.assertEqual(self.service.config_path.read_bytes(), before)

    def test_global_progress_supports_indeterminate_percent_and_completion(self):
        self.window._operation_started("Сохранение приписки…")
        self.assertFalse(self.window.operation_panel.isHidden()); self.assertEqual(self.window.operation_progress.maximum(), 0)
        self.window._operation_started("Скачивание", 42)
        self.assertEqual(self.window.operation_progress.value(), 42); self.assertEqual(self.window.operation_progress.maximum(), 100)
        self.window._operation_finished(); self.assertTrue(self.window.operation_panel.isHidden())

    def test_registry_and_token_operations_drive_global_progress(self):
        with patch("ui.main_window.TokenCheck") as thread:
            self.window._check_token(); self.assertEqual(self.window.operation_progress.maximum(), 0)
            self.window._token_check_finished(); self.assertTrue(self.window.operation_panel.isHidden())
        with patch("ui.main_window.SuffixThread") as factory:
            factory.return_value.value = None; factory.return_value.error = ""
            self.window._start_suffix_task("save", self.window.registry_date, "Приписка")
            self.assertIn("Сохранение приписки", self.window.operation_label.text())
            self.window._suffix_finished(); self.assertTrue(self.window.operation_panel.isHidden())

    def test_remote_settings_error_is_reported_as_settings_and_not_imported(self):
        with patch("ui.main_window.SuffixThread") as factory, patch("ui.main_window.QMessageBox.warning") as warning:
            factory.return_value.action = "settings"; factory.return_value.value = None; factory.return_value.error = "Файл настроек не найден"
            self.window._download_settings()
            self.window._suffix_finished()
            self.assertEqual(warning.call_args.args[1], "Настройки")
            self.assertIn("не найден", self.window.configuration_editor.status.text())

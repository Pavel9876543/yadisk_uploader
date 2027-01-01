import json
import os
from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QApplication, QLineEdit, QLabel
from services.config_service import ConfigService, CONFIG_PATH
from services.date_suffix_service import DateSuffixService, SuffixServiceError
from ui.main_window import MainWindow
from ui.qt_runtime import configure_qt_plugins
from test_date_registry import FakeDisk, DAY
from test_update_service import MemoryDisk, make_archive
from services.config_service import parse_routing
from services.update_service import UpdateService, Release


class ConfigurationEditorTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        configure_qt_plugins()
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.path = self.root / "config.json"
        self.document = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        self.document["future_extension"] = {"keep": [1, "custom"]}
        self.path.write_text(json.dumps(self.document, ensure_ascii=False), encoding="utf-8")
        self.service = ConfigService(self.path, self.root / "paths.json")
        self.service.save_local_paths({"video": "D:/Сохранённое видео", "raw_photos": "D:/Исходники"})
        with patch("ui.main_window.ConfigService", return_value=self.service), patch("ui.main_window.EnvService") as env:
            env.return_value.load_token.return_value = "test-token"
            self.window = MainWindow()
        self.window.upload_worker.stop()
        self.window.upload_thread.quit()
        self.assertTrue(self.window.upload_thread.wait(2000))
        self.addCleanup(self.window.close)
        self.editor = self.window.configuration_editor

    def field(self, name):
        widget = self.editor.findChild(QLineEdit, name)
        self.assertIsNotNone(widget, name)
        return widget

    def test_last_tab_and_opening_preserves_existing_document(self):
        self.assertEqual([self.window.tabs.tabText(i) for i in range(3)], ["Загрузка", "Настройки", "Конфигурация"])
        self.assertEqual(self.window.tabs.currentIndex(), 0)
        self.assertEqual(self.service.load_document(), self.document)
        self.assertEqual(self.field("app.date_suffixes_path").text(), self.document["app"]["date_suffixes_path"])

    def test_noop_save_preserves_all_settings_and_unknown_fields(self):
        self.editor.save()
        self.assertEqual(self.service.load_document(), self.document)
        self.assertEqual(self.service.load_local_paths()["video"], "D:/Сохранённое видео")
        backup = self.path.with_name("config.json.bak")
        self.assertEqual(json.loads(backup.read_text(encoding="utf-8")), self.document)

    def test_windows_update_keeps_configuration_and_changes_only_release_metadata(self):
        self.document["app"]["date_suffixes_path"] = "/Мои настройки/Приписки.txt"
        self.path.write_text(json.dumps(self.document), encoding="utf-8")
        archive = self.root / "release.zip"
        make_archive(archive, version="9.0.0")
        app = parse_routing(self.document).app
        disk = MemoryDisk({app.windows_archive: archive.read_bytes()})
        work = self.root / "update"
        work.mkdir()
        with patch("services.update_service.tempfile.mkdtemp", return_value=str(work)):
            prepared = UpdateService(app, "token", disk_factory=lambda: disk,
                                     config_path=self.path).prepare(Release("9.0.0"))
        actual = json.loads((prepared.stage_dir / "_internal/config/config.json").read_text(encoding="utf-8"))
        expected = deepcopy(self.document)
        expected["app"]["version"] = "9.0.0"
        self.assertEqual(actual, expected)

    def test_form_edits_registry_updates_routes_presets_and_applies_them(self):
        self.window.token_input.setText("saved-token")
        self.window.registry_suffix_input.setText("Несохранённая приписка")
        self.field("app.date_suffixes_path").setText("/Общие/Приписки.txt")
        self.field("app.android_apk_path").setText("/Софт/Телефон.apk")
        self.field("raw_photos.yadisk_path").setText("/Новый архив/{year}/{date}/RAW")
        self.field("raw_photos.extensions").setText(".cr3, .nef")
        self.editor.suffixes.setPlainText("Рождество\nПасха")
        self.editor.ask_suffix.setChecked(True)
        self.editor.save()
        reloaded = self.service.load()
        self.assertEqual(reloaded.app.registry_path, "/Общие/Приписки.txt")
        self.assertEqual(self.window.app_info.registry_path, reloaded.app.registry_path)
        self.assertEqual(reloaded.date_suffixes, ("Рождество", "Пасха"))
        self.assertTrue(reloaded.ask_date_suffix)
        route = next(d for d in reloaded.destinations if d.id == "raw_photos")
        self.assertEqual(route.extensions, (".cr3", ".nef"))
        self.assertEqual(route.yadisk_path, "/Новый архив/{year}/{date}/RAW")
        self.assertEqual(self.window.token_input.text(), "saved-token")
        self.assertEqual(self.window.registry_suffix_input.text(), "Несохранённая приписка")
        self.assertEqual(self.window.local_inputs["video"].text(), "D:/Сохранённое видео")
        self.assertEqual(self.service.load_document()["future_extension"], {"keep": [1, "custom"]})

    def test_invalid_input_never_replaces_working_json(self):
        previous = self.path.read_bytes()
        self.field("app.date_suffixes_path").setText("relative.txt")
        self.editor.save()
        self.assertEqual(self.path.read_bytes(), previous)
        self.assertIn("date_suffixes_path", self.editor.status.text())
        self.assertFalse(self.path.with_name("config.json.bak").exists())

    def test_external_manual_edit_is_not_overwritten(self):
        changed = deepcopy(self.document)
        changed["future_extension"]["keep"].append("external")
        self.path.write_text(json.dumps(changed), encoding="utf-8")
        self.field("app.date_suffixes_path").setText("/Новый/Приписки.txt")
        self.editor.save()
        self.assertEqual(self.service.load_document(), changed)
        self.assertIn("изменён вне", self.editor.status.text())

    def test_categories_add_move_delete_preserve_existing_ids_and_folders(self):
        self.editor.add(self.editor.document, False)
        added = self.editor.document["options"][-1]
        identity = added["id"]
        self.field(identity + ".label").setText("Аудио")
        self.field(identity + ".extensions").setText(".mp3, .wav")
        self.editor.move(self.editor.document["options"], 2, -1)
        self.editor.save()
        self.assertIn(identity, self.window.local_inputs)
        self.assertIn("raw_photos", self.window.local_inputs)
        self.assertEqual(self.service.load_local_paths()["video"], "D:/Сохранённое видео")
        self.editor.remove(self.editor.document["options"], 1)
        self.editor.save()
        self.assertNotIn(identity, self.window.local_inputs)

    def test_save_is_blocked_during_upload(self):
        self.window.upload_in_progress = True
        self.field("app.date_suffixes_path").setText("/Другие/Приписки.txt")
        self.editor.save()
        self.assertEqual(self.service.load_document(), self.document)
        self.assertIn("завершения", self.editor.status.text())

    def test_settings_order_and_tab_captions_fit_when_selected(self):
        self.window.resize(640, 430)
        self.window.show()
        for i in range(3):
            self.window.tabs.setCurrentIndex(i)
            self.app.processEvents()
            bar = self.window.tabs.tabBar()
            self.assertEqual(bar.elideMode(), Qt.ElideNone)
            self.assertGreaterEqual(bar.tabRect(i).width(), bar.fontMetrics().horizontalAdvance(bar.tabText(i)) + 20)
        labels = [v for v in self.window.tabs.widget(1).findChildren(QLabel) if v.objectName() == "Section"]
        self.assertEqual([v.text() for v in labels][:3], ["Обновление программы", "Токен Яндекс.Диска", "Локальные папки по умолчанию"])


class RegistryRecoveryTest(unittest.TestCase):
    def setUp(self):
        app = ConfigService().load().app
        self.app = replace(app, date_suffixes_path="/Shared/Приписки.txt")
        self.disk = FakeDisk()
        self.disk.dirs.add("/Shared")
        self.service = DateSuffixService(self.app, "test", disk_factory=lambda: self.disk)
        self.disk.files[self.service.path] = b"2025.12.24 Earlier\n"
        self.disk.dirs.add(self.service.lock_path)
        self.original = self.disk.get_meta

    def age(self, seconds):
        modified = datetime.now(timezone.utc) - timedelta(seconds=seconds)
        def metadata(path, **kwargs):
            value = self.original(path, **kwargs)
            if path == self.service.lock_path:
                value.modified = modified
            return value
        self.disk.get_meta = metadata

    def test_stale_lock_is_explicitly_recovered_and_previous_dates_remain(self):
        self.age(3600)
        with self.assertRaises(SuffixServiceError):
            self.service.save(DAY, "Праздник")
        self.assertIn(self.service.lock_path, self.disk.dirs)
        self.assertTrue(self.service.release_stale_lock())
        self.service.save(DAY, "Праздник")
        self.assertEqual(self.service.lookup(DAY), "Праздник")
        self.assertIn("2025.12.24 Earlier", self.disk.files[self.service.path].decode())

    def test_recent_unknown_and_nonempty_locks_are_preserved(self):
        self.age(30)
        with self.assertRaises(SuffixServiceError):self.service.release_stale_lock()
        self.disk.get_meta = self.original
        with self.assertRaises(SuffixServiceError):self.service.release_stale_lock()
        self.age(3600)
        self.disk.files[self.service.lock_path + "/owner"] = b"someone else"
        with self.assertRaises(SuffixServiceError):self.service.release_stale_lock()
        self.assertIn(self.service.lock_path, self.disk.dirs)
        self.assertEqual(self.disk.files[self.service.path], b"2025.12.24 Earlier\n")

    def test_absent_lock_does_not_change_the_registry(self):
        self.disk.dirs.remove(self.service.lock_path)
        self.assertFalse(self.service.release_stale_lock())
        self.assertEqual(self.disk.files[self.service.path], b"2025.12.24 Earlier\n")

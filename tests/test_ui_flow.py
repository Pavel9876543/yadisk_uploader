import os
import sys
import unittest
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

from PyQt5.QtWidgets import QApplication, QInputDialog, QFileDialog, QMessageBox
from core.upload_task import UploadTask
from services.config_service import ConfigService, CONFIG_PATH
from ui.main_window import MainWindow
from ui.qt_runtime import configure_qt_plugins
from services.update_service import Release, PreparedUpdate


class MainWindowTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        configure_qt_plugins()
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.service = ConfigService(CONFIG_PATH, self.root / "local.json")
        self.addCleanup(patch.stopall)
        patch("ui.main_window.ConfigService", return_value=self.service).start()
        patch("ui.main_window.EnvService").start().return_value.load_token.return_value = "test-token"
        self.window = MainWindow()
        # Isolate the GUI flow from network I/O; inspect exactly the queued task.
        self.window.upload_worker.stop()
        self.window.upload_thread.quit()
        self.assertTrue(self.window.upload_thread.wait(2000))
        self.addCleanup(self.window.close)

    def _submit_video(self, folder=None, suffix="Рождество"):
        if folder:
            self.window.source_input.setText(str(folder))
        with patch.object(QInputDialog, "getItem", return_value=("Видео", True)):
            with patch.object(self.window, "_choose_date", return_value=date(2025, 12, 25)):
                with patch.object(self.window, "_start_suffix_task", side_effect=lambda *a, **k: k["callback"](
                        None if suffix == "Без приписки" else suffix)):
                    self.window._upload_clicked()
        return self.window.upload_queue.get_next_task()

    def test_explicit_folder_and_chosen_date(self):
        task = self._submit_video(self.root)
        self.assertEqual(task.local_path, self.root)
        self.assertEqual(task.category, "video")
        self.assertIn("/2025/2025.12.25 Рождество/Видео", task.yadisk_path)
        self.assertTrue(self.window.upload_in_progress)
        self.assertFalse(self.window.send_button.isEnabled())
        self.window._upload_clicked()
        self.assertTrue(self.window.upload_queue.is_empty())

    def test_autosaved_default_used_without_explorer(self):
        self.window.local_inputs["video"].setText(str(self.root))
        self.window.local_inputs["video"].editingFinished.emit()
        self.assertEqual(self.service.load_local_paths()["video"], str(self.root))
        with patch.object(QFileDialog, "getExistingDirectory") as dialog:
            task = self._submit_video(suffix="Без приписки")
            dialog.assert_not_called()
        self.assertEqual(task.local_path, self.root)
        self.assertIn("/2025/2025.12.25/Видео", task.yadisk_path)

    def test_no_default_requests_folder_and_photo_subquestion(self):
        with patch.object(QInputDialog, "getItem", side_effect=[
            ("Фото", True), ("Исходные фото", True)]):
            with patch.object(self.window, "_choose_date", return_value=date(2025, 4, 20)):
                with patch.object(self.window, "_pick_source", return_value=(str(self.root), ())) as dialog:
                    with patch.object(self.window, "_start_suffix_task", side_effect=lambda *a, **k: k["callback"]("Пасха")):
                        self.window._upload_clicked()
                    dialog.assert_called_once()
        task = self.window.upload_queue.get_next_task()
        self.assertEqual(task.category, "raw_photos")
        self.assertIn(".cr3", task.extensions)
        self.assertIn("/2025.04.20 Пасха/Исходники/Фото", task.yadisk_path)

    def test_cancelled_question_does_not_queue(self):
        with patch.object(QInputDialog, "getItem", return_value=("", False)):
            self.window._upload_clicked()
        self.assertFalse(self.window.upload_in_progress)
        self.assertTrue(self.window.upload_queue.is_empty())

    def test_progress_signal_accepts_multi_gigabyte_values(self):
        task = UploadTask(self.root, "/disk", "video", "Видео", (".mp4",))
        self.window._set_busy(True)
        self.window.upload_signals.task_progress.emit(task, 4 * 1024**3, 5 * 1024**3)
        self.assertEqual(self.window.progress_bar.value(), 80)
        self.assertIn("4.0 ГБ", self.window.current_detail_label.text())

    def _checked_version(self, version):
        worker = Mock()
        worker.value = Release(version)
        worker.error = ""
        worker.cancelled = False
        worker.release = None
        self.window._update_thread = worker
        self.window._update_finished()
        return worker

    def test_update_reloads_manually_edited_json_paths(self):
        from dataclasses import replace
        config = replace(self.window.config, app=replace(self.window.app_info,
                         windows_version_path="/Вручную/версия.txt"))
        with patch.object(self.service, "load", return_value=config):
            with patch.object(self.window, "_start_update_thread") as start:
                self.window._check_update()
        self.assertEqual(start.call_args.args[0].app.windows_version_file, "/Вручную/версия.txt")

    def test_update_same_version_does_not_download(self):
        with patch.object(QMessageBox, "information") as message:
            with patch.object(self.window, "_start_update_thread") as download:
                self._checked_version(self.window.app_info.version)
                download.assert_not_called()
        self.assertIn("актуальная", self.window.update_status.text())
        message.assert_called_once()

    def test_update_different_version_requires_confirmation_and_downloads(self):
        with patch("ui.main_window.is_frozen_windows", return_value=True):
            with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
                with patch.object(self.window, "_start_update_thread") as download:
                    worker = self._checked_version("1.0.2")
                    download.assert_called_once_with(worker.service, Release("1.0.2"))

    def test_update_prepared_launches_helper_and_closes(self):
        worker = Mock()
        worker.value = PreparedUpdate(self.root, self.root / "stage", Release("1.0.2"))
        worker.release = Release("1.0.2")
        worker.cancelled = False
        worker.error = ""
        self.window._update_thread = worker
        with patch.object(self.window, "close") as close:
            self.window._update_finished()
            worker.service.launch_install.assert_called_once_with(worker.value)
            close.assert_called_once()
        self.assertTrue(self.window._update_installing)

    def test_saved_suffix_skips_manual_prompt_and_selected_files_are_preserved(self):
        chosen=self.root/"chosen.mp4"
        chosen.write_bytes(b"video")
        with patch.object(QFileDialog,"getOpenFileNames",return_value=([str(chosen)],"")):
            self.window._browse_files()
        dest=next(d for d in self.window.config.destinations if d.id=="video")
        with patch.object(self.window,"_choose_suffix") as prompt:
            self.window._upload_with_suffix(dest,date(2025,12,25),"Рождество")
            prompt.assert_not_called()
        task=self.window.upload_queue.get_next_task()
        self.assertEqual(task.selected_files,(chosen,))
        self.assertIn("2025.12.25 Рождество",task.yadisk_path)

    def test_manual_suffix_asked_only_when_flag_enabled(self):
        from dataclasses import replace
        self.window.config=replace(self.window.config,ask_date_suffix=True)
        self.window.source_input.setText(str(self.root))
        dest=next(d for d in self.window.config.destinations if d.id=="video")
        with patch.object(self.window,"_choose_suffix",return_value="Пасха") as prompt:
            self.window._upload_with_suffix(dest,date(2025,4,20),None)
            prompt.assert_called_once()
        self.assertIn("2025.04.20 Пасха",self.window.upload_queue.get_next_task().yadisk_path)

    def test_fields_follow_added_leaf(self):
        # The same widget builder must generate fields for additional IDs.
        import json
        config = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        config["options"].append({"id": "audio", "label": "Аудио", "yadisk_path": "/audio/{date}",
                                  "extensions": [".mp3"]})
        path = self.root / "custom.json"
        path.write_text(json.dumps(config), encoding="utf-8")
        with patch("ui.main_window.ConfigService", return_value=ConfigService(path, self.root / "p.json")):
            extra = MainWindow()
            try:
                self.assertEqual(set(extra.local_inputs), {"processed_photos", "raw_photos", "video", "audio"})
            finally:
                extra.upload_worker.stop()
                extra.upload_thread.quit()
                extra.upload_thread.wait(2000)
                extra.close()


if __name__ == "__main__":
    unittest.main()

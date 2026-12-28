from datetime import date
from pathlib import Path
from threading import Event
from time import monotonic
import shutil

from PyQt5.QtCore import QDate, QLocale, QThread, Qt, pyqtSignal
from PyQt5.QtWidgets import (
    QCalendarWidget, QDialog, QDialogButtonBox, QFileDialog, QFormLayout,
    QFrame, QHBoxLayout, QInputDialog, QLabel, QLineEdit, QMessageBox,
    QProgressBar, QPushButton, QScrollArea, QTabWidget, QVBoxLayout, QWidget,
)

from core.upload_queue import UploadQueue
from core.upload_signals import UploadSignals
from core.upload_task import UploadTask
from core.upload_worker import UploadWorker
from services.config_service import ConfigError, ConfigService, Question, validate_suffix
from services.env_service import EnvService
from services.path_validator import PathValidator
from services.update_service import UpdateCancelled, UpdateError, UpdateService, is_frozen_windows
from utils.error_translator import translate_exception

from .help_dialog import HelpDialog


class TokenCheck(QThread):
    result = pyqtSignal(bool, str)

    def __init__(self, service, token, parent=None):
        super().__init__(parent)
        self.service = service
        self.token = token

    def run(self):
        try:
            self.result.emit(self.service.check_token(self.token), "")
        except Exception as exc:
            self.result.emit(False, translate_exception(exc))


class UpdateThread(QThread):
    progress = pyqtSignal(str, object, object)

    def __init__(self, service, release=None, parent=None):
        super().__init__(parent)
        self.service = service
        self.release = release
        self.value = None
        self.error = ""
        self.cancelled = False
        self._stop = Event()
        self._last_progress = 0.0
        self._last_phase = ""

    def cancel(self):
        self._stop.set()

    def _progress(self, phase, done, total):
        now = monotonic()
        if phase != self._last_phase or done == total or now - self._last_progress >= 0.1:
            self._last_phase = phase
            self._last_progress = now
            self.progress.emit(phase, done, total)

    def run(self):
        try:
            if self.release is None:
                self.value = self.service.check()
            else:
                self.value = self.service.prepare(self.release, self._progress, self._stop.is_set)
            if self._stop.is_set():
                if self.release is not None and self.value is not None:
                    shutil.rmtree(self.value.work_dir, ignore_errors=True)
                self.value = None
                self.cancelled = True
        except UpdateCancelled:
            self.cancelled = True
        except Exception as exc:
            self.error = str(exc) if isinstance(exc, UpdateError) else translate_exception(exc)


class MainWindow(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Yandex Disk Uploader")
        self.resize(820, 560)
        self.setMinimumSize(640, 430)

        self.config_service = ConfigService()
        self.env_service = EnvService()
        self.config = None
        self.config_error = ""
        self.local_paths = {}
        self.settings_error = ""
        try:
            self.config = self.config_service.load()
        except ConfigError as exc:
            self.config_error = str(exc)
        try:
            self.local_paths = self.config_service.load_local_paths()
        except ConfigError as exc:
            self.settings_error = str(exc)

        self.local_inputs = {}
        self.upload_in_progress = False
        self._closing = False
        self._token_check = None
        self._update_thread = None
        self._update_installing = False
        self.app_info = self.config.app if self.config else None
        if self.app_info:
            self.setWindowTitle(f"{self.app_info.name} — {self.app_info.version}")

        self._init_ui()
        self.token_input.setText(self.env_service.load_token())

        self.upload_queue = UploadQueue()
        self.upload_signals = UploadSignals()
        self.upload_thread = QThread(self)
        self.upload_worker = UploadWorker(self.upload_queue, self.upload_signals)
        self.upload_worker.moveToThread(self.upload_thread)
        self.upload_thread.started.connect(self.upload_worker.run)
        self.upload_thread.finished.connect(self._thread_finished)
        self.upload_signals.task_started.connect(self.on_task_started)
        self.upload_signals.task_progress.connect(self.on_task_progress)
        self.upload_signals.task_finished.connect(self.on_task_finished)
        self.upload_signals.task_error.connect(self.on_task_error)
        self.upload_signals.task_cancelled.connect(self.on_task_cancelled)
        self.upload_thread.start()

    def _init_ui(self):
        self.setObjectName("AppRoot")
        self.setStyleSheet("""
            QWidget#AppRoot { background: #eef2f6; }
            QWidget { font-family: "Segoe UI", "Arial", sans-serif; font-size: 14px; color: #233143; }
            QFrame#Panel { background: #ffffff; border: 1px solid #d6dee7; border-radius: 9px; }
            QLabel#Title { font-size: 24px; font-weight: 700; }
            QLabel#Section { font-size: 16px; font-weight: 700; }
            QLabel#Hint { color: #526579; }
            QLabel#Error { color: #b42318; }
            QLineEdit { background: white; border: 1px solid #b9c9d8; border-radius: 5px; padding: 8px; }
            QLineEdit:focus { border-color: #168c83; }
            QPushButton { background: white; border: 1px solid #b9c9d8; border-radius: 5px; padding: 9px 14px; }
            QPushButton:hover { background: #e6f3f1; }
            QPushButton#Send { background: #11776f; border: 1px solid #11776f; color: white; font-weight: 700; }
            QPushButton#Send:hover { background: #0e625b; }
            QPushButton:disabled, QPushButton#Send:disabled { background: #e5e9ef; color: #8190a0; border-color: #d3dae2; }
            QTabWidget::pane { border: 1px solid #d6dee7; background: #f7f9fc; border-radius: 7px; }
            QTabBar::tab { background: #e0e6ed; padding: 11px 22px; border-top-left-radius: 5px; border-top-right-radius: 5px; }
            QTabBar::tab:selected { background: #f7f9fc; font-weight: 700; }
            QProgressBar { background: #e4e9ef; border: none; border-radius: 5px; text-align: center; min-height: 23px; }
            QProgressBar::chunk { background: #66c8b7; border-radius: 5px; }
        """)
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 18)
        root.setSpacing(14)

        header = QHBoxLayout()
        title = QLabel(self.app_info.name if self.app_info else "Загрузка на Яндекс.Диск")
        title.setObjectName("Title")
        header.addWidget(title)
        header.addStretch()
        help_button = QPushButton("Справка")
        help_button.clicked.connect(lambda: HelpDialog(self).exec_())
        header.addWidget(help_button)
        root.addLayout(header)

        self.tabs = QTabWidget()
        self.tabs.addTab(self._upload_tab(), "Загрузка")
        self.tabs.addTab(self._settings_tab(), "Настройки")
        root.addWidget(self.tabs, 1)

    @staticmethod
    def _hint(text):
        label = QLabel(text)
        label.setObjectName("Hint")
        label.setWordWrap(True)
        return label

    @staticmethod
    def _panel():
        panel = QFrame()
        panel.setObjectName("Panel")
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(11)
        return panel, layout

    def _upload_tab(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(16, 16, 16, 16)
        panel, content = self._panel()

        heading = QLabel("Папка с файлами")
        heading.setObjectName("Section")
        content.addWidget(heading)
        self.source_input = QLineEdit()
        self.source_input.setPlaceholderText("Выберите папку или оставьте поле пустым")
        self.source_input.setClearButtonEnabled(True)
        self.browse_button = QPushButton("Обзор…")
        self.browse_button.clicked.connect(lambda: self._browse(self.source_input))
        row = QHBoxLayout()
        row.addWidget(self.source_input, 1)
        row.addWidget(self.browse_button)
        content.addLayout(row)
        content.addWidget(self._hint("Если поле пустое, будет использована папка по умолчанию для выбранного типа файлов."))
        self.send_button = QPushButton("Отправить")
        self.send_button.setObjectName("Send")
        self.send_button.clicked.connect(self._upload_clicked)
        self.send_button.setEnabled(self.config is not None)
        content.addWidget(self.send_button)
        if self.config_error:
            error = self._hint(self.config_error)
            error.setObjectName("Error")
            content.addWidget(error)
        layout.addWidget(panel)

        panel, content = self._panel()
        self.current_state_label = QLabel("Ожидание")
        self.current_state_label.setObjectName("Section")
        self.current_detail_label = self._hint("Готов к загрузке")
        self.current_detail_label.setTextFormat(Qt.PlainText)
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setFormat("Ожидание загрузки")
        self.cancel_button = QPushButton("Отменить загрузку")
        self.cancel_button.setEnabled(False)
        self.cancel_button.clicked.connect(self._cancel_upload)
        content.addWidget(self.current_state_label)
        content.addWidget(self.current_detail_label)
        row = QHBoxLayout()
        row.addWidget(self.progress_bar, 1)
        row.addWidget(self.cancel_button)
        content.addLayout(row)
        layout.addWidget(panel)
        layout.addStretch()
        return page

    def _settings_tab(self):
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(16, 16, 16, 16)

        token_panel, content = self._panel()
        title = QLabel("Токен Яндекс.Диска")
        title.setObjectName("Section")
        content.addWidget(title)
        self.token_input = QLineEdit()
        self.token_input.setEchoMode(QLineEdit.Password)
        self.token_input.setPlaceholderText("OAuth-токен")
        self.token_save_button = QPushButton("Сохранить")
        self.token_save_button.clicked.connect(self._save_token)
        self.token_check_button = QPushButton("Проверить")
        self.token_check_button.clicked.connect(self._check_token)
        row = QHBoxLayout()
        row.addWidget(self.token_input, 1)
        row.addWidget(self.token_save_button)
        row.addWidget(self.token_check_button)
        content.addLayout(row)
        self.token_status = self._hint("")
        content.addWidget(self.token_status)
        layout.addWidget(token_panel)

        panel, content = self._panel()
        title = QLabel("Локальные папки по умолчанию")
        title.setObjectName("Section")
        content.addWidget(title)
        content.addWidget(self._hint("Пути сохраняются автоматически. Пустое поле — запрос папки через Проводник при отправке."))
        form = QFormLayout()
        form.setRowWrapPolicy(QFormLayout.WrapLongRows)
        form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        for destination in self.config.destinations if self.config else ():
            field = QLineEdit(self.local_paths.get(destination.id, ""))
            field.setClearButtonEnabled(True)
            field.setPlaceholderText("Папка не задана")
            field.editingFinished.connect(self._save_paths)
            button = QPushButton("Обзор…")
            button.clicked.connect(lambda _, f=field: self._browse(f, save=True))
            row = QHBoxLayout()
            row.addWidget(field, 1)
            row.addWidget(button)
            form.addRow(destination.label, row)
            self.local_inputs[destination.id] = field
        content.addLayout(form)

        self.settings_status = self._hint(self.settings_error)
        content.addWidget(self.settings_status)
        content.addWidget(self._hint("Вопросы, форматы и пути на Яндекс.Диске задаются в config.json."))
        layout.addWidget(panel)

        panel, content = self._panel()
        title = QLabel("Обновление программы")
        title.setObjectName("Section")
        content.addWidget(title)
        self.version_label = QLabel(f"Установленная версия: {self.app_info.version}" if self.app_info
                                    else "Версия не задана в config.json.")
        content.addWidget(self.version_label)
        self.update_status = self._hint("Проверить наличие новой версии на Яндекс.Диске.")
        content.addWidget(self.update_status)
        self.update_progress = QProgressBar()
        self.update_progress.setRange(0, 100)
        self.update_progress.setValue(0)
        self.update_progress.setFormat("Ожидание")
        self.update_progress.hide()
        content.addWidget(self.update_progress)
        row = QHBoxLayout()
        self.update_button = QPushButton("Обновить")
        self.update_button.setEnabled(self.app_info is not None)
        self.update_button.clicked.connect(self._check_update)
        row.addWidget(self.update_button)
        self.cancel_update_button = QPushButton("Отменить")
        self.cancel_update_button.setEnabled(False)
        self.cancel_update_button.clicked.connect(self._cancel_update)
        row.addWidget(self.cancel_update_button)
        row.addStretch()
        content.addLayout(row)
        layout.addWidget(panel)
        layout.addStretch()
        scroll.setWidget(page)
        return scroll

    def _browse(self, field, save=False):
        selected = QFileDialog.getExistingDirectory(self, "Выберите папку с файлами", field.text())
        if selected:
            field.setText(selected)
            if save:
                self._save_paths()

    def _save_paths(self):
        if self.settings_error or not self.config:
            return False
        paths = {**self.local_paths, **{key: field.text().strip() for key, field in self.local_inputs.items()}}
        if paths == self.local_paths:
            return True
        try:
            self.config_service.save_local_paths(paths)
        except OSError as exc:
            self.settings_status.setText(f"Не удалось сохранить пути: {exc}")
            return False
        self.local_paths = paths
        self.settings_status.setText("Пути сохранены.")
        return True

    def _save_token(self):
        try:
            self.env_service.save_token(self.token_input.text())
            self.token_status.setText("Токен сохранён.")
        except (OSError, ValueError) as exc:
            self.token_status.setText(str(exc))

    def _check_token(self):
        token = self.token_input.text().strip()
        if not token:
            self.token_status.setText("Введите токен.")
            return
        self.token_check_button.setEnabled(False)
        self.update_button.setEnabled(False)
        self.token_status.setText("Проверка соединения…")
        self._token_check = TokenCheck(self.env_service, token, self)
        self._token_check.result.connect(self._token_result)
        self._token_check.finished.connect(self._token_check_finished)
        self._token_check.start()

    def _token_result(self, valid, error):
        self.token_status.setText(error or ("Соединение установлено." if valid else "Неверный токен."))

    def _token_check_finished(self):
        self.token_check_button.setEnabled(True)
        self.update_button.setEnabled(self.app_info is not None and self._update_thread is None)
        self._token_check.deleteLater()
        self._token_check = None

    def _set_update_busy(self, busy):
        self.update_button.setEnabled(not busy and self.app_info is not None and self._token_check is None)
        self.cancel_update_button.setEnabled(busy)
        self.send_button.setEnabled(not busy and not self.upload_in_progress and self.config is not None)
        self.token_check_button.setEnabled(not busy)
        self.token_save_button.setEnabled(not busy)

    def _check_update(self):
        if not self.app_info or self._update_thread is not None or self.upload_in_progress:
            return
        token = self.env_service.load_token()
        if not token:
            self.update_status.setText("Сначала введите и сохраните токен Яндекс.Диска.")
            return
        self.update_progress.show()
        self.update_progress.setRange(0, 0)
        self.update_status.setText("Проверка версии на Яндекс.Диске…")
        self._start_update_thread(UpdateService(self.app_info, token))

    def _start_update_thread(self, service, release=None):
        self._set_update_busy(True)
        self._update_thread = UpdateThread(service, release, self)
        self._update_thread.progress.connect(self._update_progress_changed)
        self._update_thread.finished.connect(self._update_finished)
        self._update_thread.start()

    def _update_progress_changed(self, phase, done, total):
        if not self.cancel_update_button.isEnabled():
            return
        percent = min(100, done * 100 // total) if total else 0
        self.update_progress.setRange(0, 100)
        self.update_progress.setValue(percent)
        self.update_progress.setFormat(f"{phase}: %p%")
        self.update_status.setText(phase)

    def _cancel_update(self):
        if self._update_thread is not None:
            self._update_thread.cancel()
            self.cancel_update_button.setEnabled(False)
            self.update_status.setText("Отмена обновления…")

    def _update_finished(self):
        worker = self._update_thread
        self._update_thread = None
        value, error, cancelled = worker.value, worker.error, worker.cancelled
        service, was_download = worker.service, worker.release is not None
        worker.deleteLater()
        self._set_update_busy(False)
        self.update_progress.setRange(0, 100)
        self.update_progress.setValue(0)
        self.update_progress.setFormat("Ожидание")
        if cancelled:
            self.update_status.setText("Обновление отменено.")
            return
        if error:
            self.update_status.setText(f"Ошибка обновления: {error}")
            QMessageBox.warning(self, "Обновление", error)
            return
        if not was_download:
            if value.version == self.app_info.version:
                self.update_status.setText("Установлена актуальная версия.")
                self.update_progress.setValue(100)
                self.update_progress.setFormat("Актуальная версия")
                QMessageBox.information(self, "Обновление", "Установлена актуальная версия.")
                return
            if not is_frozen_windows():
                self.update_status.setText(f"На диске версия {value.version}. Установка доступна в Windows EXE-сборке.")
                return
            answer = QMessageBox.question(self, "Обновление",
                f"Установлена версия {self.app_info.version}, на Яндекс.Диске — {value.version}.\n"
                "Скачать и установить эту версию? Программа будет перезапущена.",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.Yes)
            if answer != QMessageBox.Yes:
                self.update_status.setText("Обновление отменено.")
                return
            self.update_status.setText("Подготовка скачивания…")
            self._start_update_thread(service, value)
            return

        # No executable is modified inside the running GUI process.
        try:
            if not self._save_paths():
                raise UpdateError("Сначала устраните ошибку сохранения локальных путей.")
            service.launch_install(value)
        except Exception as exc:
            shutil.rmtree(value.work_dir, ignore_errors=True)
            self.update_status.setText(f"Не удалось запустить установщик: {exc}")
            QMessageBox.warning(self, "Обновление", self.update_status.text())
            return
        self._update_installing = True
        self.update_status.setText("Архив скачан. Запущена установка…")
        self.update_progress.setValue(100)
        self.update_progress.setFormat("Запуск установщика")
        self.close()

    def _choose_destination(self):
        node = self.config.root
        while isinstance(node, Question):
            labels = [option.label for option in node.options]
            label, ok = QInputDialog.getItem(self, "Тип файлов", node.question, labels, 0, False)
            if not ok:
                return None
            node = node.options[labels.index(label)].target
        return node

    def _choose_date(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("Дата загрузки")
        layout = QVBoxLayout(dialog)
        layout.addWidget(QLabel("Выберите дату для папки на Яндекс.Диске."))
        calendar = QCalendarWidget()
        calendar.setLocale(QLocale(QLocale.Russian, QLocale.Russia))
        calendar.setSelectedDate(QDate.currentDate())
        calendar.setNavigationBarVisible(True)
        calendar.setGridVisible(True)
        calendar.setFirstDayOfWeek(Qt.Monday)
        layout.addWidget(calendar)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        if dialog.exec_() != QDialog.Accepted:
            return None
        value = calendar.selectedDate()
        return date(value.year(), value.month(), value.day())

    def _choose_suffix(self):
        no_suffix = "Без приписки"
        options = [no_suffix, *self.config.date_suffixes]
        while True:
            text, ok = QInputDialog.getItem(
                self, "Дополнительное название",
                "Выберите приписку к дате, введите свою или выберите «Без приписки».",
                options, 0, True)
            if not ok:
                return None
            try:
                return validate_suffix("" if text == no_suffix else text)
            except ConfigError as exc:
                QMessageBox.warning(self, "Приписка", str(exc))

    def _upload_clicked(self):
        if self.upload_in_progress or self._update_thread is not None or self._update_installing or not self.config:
            return
        if not self.env_service.load_token():
            self.tabs.setCurrentIndex(1)
            self.token_status.setText("Сначала введите и сохраните токен Яндекс.Диска.")
            return

        destination = self._choose_destination()
        if destination is None:
            return
        selected_date = self._choose_date()
        if selected_date is None:
            return
        suffix = self._choose_suffix()
        if suffix is None:
            return

        # A manually supplied path overrides the saved default for this run.
        folder = self.source_input.text().strip()
        if not folder:
            folder = self.local_inputs[destination.id].text().strip()
        if folder:
            valid, message = PathValidator.validate_local_directory(folder)
            if not valid:
                QMessageBox.warning(self, "Папка недоступна", message)
                folder = ""
        if not folder:
            folder = QFileDialog.getExistingDirectory(self, f"Выберите папку: {destination.label}")
            if not folder:
                return

        remote = destination.resolve_path(selected_date, suffix)
        task = UploadTask(Path(folder), remote, destination.id, destination.label, destination.extensions)
        self.upload_in_progress = True
        self._set_busy(True)
        self.current_state_label.setText("Подготовка")
        self.current_detail_label.setText(f"{destination.label} → {remote}")
        self.progress_bar.setRange(0, 0)
        self.progress_bar.setFormat("Поиск файлов…")
        self.upload_worker.prepare()
        self.upload_queue.add_task(task)

    def _set_busy(self, busy):
        self.send_button.setEnabled(not busy and self.config is not None)
        self.source_input.setEnabled(not busy)
        self.browse_button.setEnabled(not busy)
        self.tabs.setTabEnabled(1, not busy)
        self.cancel_button.setEnabled(busy)

    def _cancel_upload(self):
        self.upload_worker.cancel()
        self.cancel_button.setEnabled(False)
        self.current_state_label.setText("Отмена загрузки…")

    def on_task_started(self, task):
        if not self._closing and self.cancel_button.isEnabled():
            self.current_state_label.setText("Подготовка загрузки")

    def on_task_progress(self, task, uploaded, total):
        if self._closing or not self.cancel_button.isEnabled():
            return
        percent = min(99, uploaded * 100 // total) if total else 0
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(percent)
        self.progress_bar.setFormat(f"{percent}%")
        self.current_state_label.setText("Загрузка")
        self.current_detail_label.setText(
            f"{task.label} · {self._format_size(uploaded)} / {self._format_size(total)}")

    def _finish(self, state, detail, success=False):
        self.upload_in_progress = False
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(100 if success else 0)
        self.progress_bar.setFormat(state)
        self.current_state_label.setText(state)
        self.current_detail_label.setText(detail)
        if not self._closing:
            self._set_busy(False)

    def on_task_finished(self, task):
        result = task.result
        detail = f"Загружено: {result.uploaded}. Уже на диске (пропущено): {result.skipped}."
        self._finish("Загрузка завершена", detail, True)
        if not self._closing:
            QMessageBox.information(self, "Готово", f"{detail}\n\nПуть: {task.yadisk_path}")

    def on_task_error(self, task, message):
        self._finish("Загрузка не завершена", message.splitlines()[0])
        if not self._closing:
            QMessageBox.warning(self, task.label, message)

    def on_task_cancelled(self, task):
        self._finish("Загрузка отменена", "Уже загруженные файлы оставлены на Яндекс.Диске.")

    def closeEvent(self, event):
        if self._update_thread is not None:
            QMessageBox.information(self, "Обновление", "Дождитесь окончания обновления или нажмите «Отменить».")
            event.ignore()
            return
        if self._token_check is not None:
            QMessageBox.information(self, "Проверка токена", "Дождитесь окончания проверки соединения.")
            event.ignore()
            return
        if self.upload_thread.isRunning():
            if self._closing:
                event.ignore()
                return
            if self.upload_in_progress and QMessageBox.question(
                self, "Загрузка выполняется", "Прервать загрузку и выйти?",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No
            ) != QMessageBox.Yes:
                event.ignore()
                return
            self._save_paths()
            self._closing = True
            self.setEnabled(False)
            self.current_state_label.setText("Завершение работы…")
            self.upload_worker.stop()
            self.upload_queue.clear()
            self.upload_thread.quit()
            # Do not destroy a running QThread (e.g. while a request times out).
            event.ignore()
            return
        event.accept()

    def _thread_finished(self):
        if self._closing:
            self.close()

    @staticmethod
    def _format_size(value):
        size = float(value)
        for unit in ("Б", "КБ", "МБ", "ГБ", "ТБ"):
            if size < 1024 or unit == "ТБ":
                return f"{size:.1f} {unit}"
            size /= 1024

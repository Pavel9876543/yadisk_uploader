from datetime import date
from pathlib import Path
from threading import Event
from time import monotonic
import os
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
from services.date_suffix_service import DateSuffixService, SuffixServiceError
from services.update_service import UpdateCancelled, UpdateError, UpdateService, is_frozen_windows
from services.settings_transfer import SettingsTransfer, atomic_write, parse_settings, download_settings, MAX_BYTES
from utils.error_translator import translate_exception

from .help_dialog import HelpDialog
from .configuration_editor import ConfigurationEditor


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


class SuffixThread(QThread):
    def __init__(self, service, action, day, suffix=None, destinations=(), parent=None):
        super().__init__(parent)
        self.service, self.action, self.day, self.suffix = service, action, day, suffix
        self.destinations = destinations
        self.value = None
        self.error = ""

    def run(self):
        try:
            if self.action == "settings":
                self.value = download_settings(self.service.app, self.suffix)
            elif self.action == "lookup":
                self.value = self.service.lookup(self.day)
            elif self.action == "inspect":
                self.value = self.service.inspect(self.day, self.destinations)
            elif self.action == "rename":
                self.service.rename(self.day, self.destinations, self.suffix)
            elif self.action == "unlock":
                self.value = self.service.release_stale_lock()
            elif self.action == "save" and isinstance(self.suffix, tuple):
                suffix, previous = self.suffix
                self.service.save(self.day, suffix, expected=previous)
            else:
                self.service.save(self.day, self.suffix)
        except Exception as exc:
            self.error = str(exc) if isinstance(exc, SuffixServiceError) else translate_exception(exc)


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
        self._suffix_thread = None
        self._suffix_callback = None
        self._source_files = ()
        self.registry_date = date.today()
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
            QTabBar::tab { background: #e0e6ed; min-width: 100px; font-weight: 600; padding: 11px 22px; border-top-left-radius: 5px; border-top-right-radius: 5px; }
            QTabBar::tab:selected { background: #f7f9fc; }
            QProgressBar { background: #e4e9ef; border: none; border-radius: 5px; text-align: center; min-height: 23px; }
            QProgressBar::chunk { background: #66c8b7; border-radius: 5px; }
        """)
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 18)
        root.setSpacing(14)

        header = QHBoxLayout()
        title = QLabel(self.app_info.name if self.app_info else "Загрузка на Яндекс.Диск")
        title.setObjectName("Title")
        self.title_label = title
        header.addWidget(title)
        header.addStretch()
        help_button = QPushButton("Справка")
        help_button.clicked.connect(lambda: HelpDialog(self).exec_())
        header.addWidget(help_button)
        root.addLayout(header)
        self.operation_panel = QWidget()
        operation_layout = QVBoxLayout(self.operation_panel)
        operation_layout.setContentsMargins(0, 0, 0, 0)
        self.operation_label = self._hint("")
        self.operation_progress = QProgressBar()
        operation_layout.addWidget(self.operation_label)
        operation_layout.addWidget(self.operation_progress)
        self.operation_panel.hide()
        root.addWidget(self.operation_panel)

        self.tabs = QTabWidget()
        self.tabs.addTab(self._upload_tab(), "Загрузка")
        self.tabs.addTab(self._settings_tab(), "Настройки")
        self.configuration_editor = ConfigurationEditor(self.config_service, self._before_config_save, self._config_saved,
                                                        on_complete=self._operation_finished,
                                                        transfer_actions=(self._export_settings, self._import_settings, self._download_settings))
        self.tabs.addTab(self.configuration_editor, "Конфигурация")
        self.tabs.tabBar().setElideMode(Qt.ElideNone)
        self.tabs.tabBar().setUsesScrollButtons(True)
        root.addWidget(self.tabs, 1)

    def _operation_started(self, title, percent=None):
        self.operation_label.setText(title)
        self.operation_progress.setRange(0, 0 if percent is None else 100)
        if percent is not None:
            self.operation_progress.setValue(max(0, min(100, percent)))
        self.operation_panel.show()

    def _operation_finished(self):
        self.operation_progress.setRange(0, 100)
        self.operation_progress.setValue(0)
        self.operation_panel.hide()

    def _settings_transfer(self):
        return SettingsTransfer(self.config_service, self.env_service)

    def _export_settings(self):
        if self._selection_locked():
            return False
        path, _ = QFileDialog.getSaveFileName(self, "Экспорт настроек (содержит токен)", "YadiskUploader_settings.json", "JSON (*.json)")
        if not path:
            return False
        self._operation_started("Экспорт настроек…")
        try:
            transfer = self._settings_transfer()
            protected = (self.config_service.config_path, self.config_service.settings_path,
                         self.env_service.env_path, transfer.profiles_path,
                         self.config_service.config_path.with_name(self.config_service.config_path.name + ".bak"))
            if Path(path).resolve() in {file.resolve() for file in protected}:
                raise ConfigError("Выберите отдельный файл для экспорта, чтобы не заменить рабочие настройки программы.")
            if not self._save_paths():
                raise ConfigError("Не удалось сохранить локальные папки.")
            atomic_write(Path(path), transfer.export())
            QMessageBox.information(self, "Экспорт", "Все настройки сохранены в JSON. Файл содержит токен Яндекс.Диска.")
            return True
        except Exception as exc:
            QMessageBox.warning(self, "Экспорт", str(exc))
            return False
        finally:
            self._operation_finished()

    def _import_settings(self):
        if self._selection_locked():
            return
        path, _ = QFileDialog.getOpenFileName(self, "Импорт настроек", "", "JSON (*.json)")
        if not path:
            return
        self._operation_started("Проверка JSON настроек…")
        try:
            with open(path, "rb") as file:
                data = parse_settings(file.read(MAX_BYTES + 1))
        except Exception as exc:
            QMessageBox.warning(self, "Импорт", str(exc))
            return
        finally:
            self._operation_finished()
        self._confirm_settings_import(data)

    def _download_settings(self):
        if not self.app_info or self._selection_locked():
            return
        self._start_suffix_task("settings", self.registry_date, self.env_service.load_token(),
                                callback=self._confirm_settings_import)

    def _confirm_settings_import(self, data):
        dialog = QMessageBox(self)
        dialog.setWindowTitle("Импорт настроек")
        dialog.setText("Импорт заменит текущую конфигурацию и настройки этой платформы. "
                       "Рекомендуется сначала экспортировать текущие данные. Продолжить?")
        export = dialog.addButton("Сначала экспортировать…", QMessageBox.ActionRole)
        apply = dialog.addButton("Импортировать", QMessageBox.AcceptRole)
        dialog.addButton("Отмена", QMessageBox.RejectRole)
        dialog.setDefaultButton(export)
        dialog.exec_()
        if dialog.clickedButton() is export:
            if self._export_settings():
                self._confirm_settings_import(data)
        elif dialog.clickedButton() is apply:
            self._apply_settings_import(data)

    def _apply_settings_import(self, data):
        if self._selection_locked():
            return
        self._operation_started("Импорт настроек…")
        try:
            config = self._settings_transfer().apply(data)
            self.local_paths = self.config_service.load_local_paths()
            self._config_saved(config)
            self.token_input.setText(self.env_service.load_token())
            self.configuration_editor.reload()
            QMessageBox.information(self, "Импорт", "Настройки импортированы. Папки другой платформы сохранены в экспорте отдельно.")
        except Exception as exc:
            QMessageBox.warning(self, "Импорт", str(exc))
        finally:
            self._operation_finished()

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

        heading = QLabel("Папка или отдельные файлы")
        heading.setObjectName("Section")
        content.addWidget(heading)
        self.source_input = QLineEdit()
        self.source_input.setPlaceholderText("Выберите папку или файлы")
        self.source_input.setClearButtonEnabled(True)
        self.browse_button = QPushButton("Папка…")
        self.browse_button.clicked.connect(self._browse_source_folder)
        row = QHBoxLayout()
        row.addWidget(self.source_input, 1)
        row.addWidget(self.browse_button)
        self.files_button = QPushButton("Файлы…")
        self.files_button.clicked.connect(self._browse_files)
        row.addWidget(self.files_button)
        self.clear_source_button = QPushButton("Очистить")
        self.clear_source_button.clicked.connect(self._clear_source)
        row.addWidget(self.clear_source_button)
        content.addLayout(row)
        self.file_list = QScrollArea()
        self.file_list.setWidgetResizable(True)
        self.file_list.setMaximumHeight(150)
        self.file_list.hide()
        content.addWidget(self.file_list)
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

        panel, content = self._panel()
        title = QLabel("Обновление программы")
        title.setObjectName("Section")
        content.addWidget(title)
        self.version_label = QLabel(f"Установленная версия: {self.app_info.version}" if self.app_info
                                    else "Версия не задана в config.json.")
        content.addWidget(self.version_label)
        content.addWidget(self._hint("Пути файлов обновления задаются во вкладке «Конфигурация»."))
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
        content.addWidget(self._hint("Вопросы, форматы и пути на Яндекс.Диске меняются во вкладке «Конфигурация»."))
        layout.addWidget(panel)

        panel, content = self._panel()
        title = QLabel("Приписки к датам на Яндекс.Диске")
        title.setObjectName("Section")
        content.addWidget(title)
        content.addWidget(self._hint("Одна общая приписка на дату для Windows и Android. "
                                     "Сохранённая приписка автоматически подставляется при загрузке."))
        self.registry_date_button = QPushButton(self.registry_date.strftime("%d.%m.%Y"))
        self.registry_date_button.clicked.connect(self._choose_registry_date)
        self.registry_suffix_input = QLineEdit()
        self.registry_suffix_input.setPlaceholderText("Например, Рождество")
        self.registry_save_button = QPushButton("Сохранить")
        self.registry_save_button.clicked.connect(self._save_registry_suffix)
        row = QHBoxLayout()
        row.addWidget(self.registry_date_button)
        row.addWidget(self.registry_suffix_input, 1)
        row.addWidget(self.registry_save_button)
        content.addLayout(row)
        self.registry_check_button = QPushButton("Проверить папки на выбранную дату")
        self.registry_check_button.clicked.connect(self._inspect_registry_folders)
        content.addWidget(self.registry_check_button)
        self.registry_unlock_button = QPushButton("Снять зависшую блокировку")
        self.registry_unlock_button.clicked.connect(self._recover_registry_lock)
        content.addWidget(self.registry_unlock_button)
        self.registry_status = self._hint("")
        content.addWidget(self.registry_status)
        layout.addWidget(panel)

        layout.addStretch()
        scroll.setWidget(page)
        return scroll

    def _before_config_save(self):
        if self.upload_in_progress or self._update_thread or self._suffix_thread or self._token_check or self._update_installing:
            raise ConfigError("Дождитесь завершения текущей операции.")
        if not self._save_paths():
            raise ConfigError("Сначала сохраните локальные папки.")
        self._operation_started("Сохранение конфигурации…")

    def _config_saved(self, config):
        token = self.token_input.text()
        suffix_draft = self.registry_suffix_input.text()
        self.config = config
        self.config_error = ""
        self.app_info = config.app
        if self.app_info:
            self.setWindowTitle(f"{self.app_info.name} — {self.app_info.version}")
            self.title_label.setText(self.app_info.name)
        old = self.tabs.widget(1)
        self.tabs.removeTab(1)
        self.local_inputs = {}
        self.tabs.insertTab(1, self._settings_tab(), "Настройки")
        self.token_input.setText(token)
        self.registry_suffix_input.setText(suffix_draft)
        self.tabs.setCurrentWidget(self.configuration_editor)
        old.deleteLater()
        self.send_button.setEnabled(True)

    def _browse(self, field, save=False):
        selected = QFileDialog.getExistingDirectory(self, "Выберите папку с файлами", field.text())
        if selected:
            field.setText(selected)
            if save:
                self._save_paths()

    def _browse_files(self):
        if self._selection_locked():
            return
        names, _ = QFileDialog.getOpenFileNames(self, "Выберите один или несколько файлов", "", "Все файлы (*)")
        if names:
            self._add_source_files(names)

    def _selection_locked(self):
        return bool(self.upload_in_progress or self._suffix_thread or self._update_thread or self._token_check)

    def _add_source_files(self, names):
        selected = list(self._source_files)
        known = {os.path.normcase(os.path.abspath(path)) for path in selected}
        for name in names:
            path = Path(name)
            identity = os.path.normcase(os.path.abspath(path))
            if identity not in known:
                selected.append(path)
                known.add(identity)
        self._source_files = tuple(selected)
        self._render_source_files()

    def _render_source_files(self):
        self.source_input.setReadOnly(bool(self._source_files))
        self.source_input.setText(f"Выбрано файлов: {len(self._source_files)}" if self._source_files else "")
        old = self.file_list.takeWidget()
        if old is not None:
            old.deleteLater()
        page = QWidget()
        rows = QVBoxLayout(page)
        self.remove_file_buttons = []
        for path in self._source_files:
            row = QHBoxLayout()
            name = QLabel(path.name)
            name.setToolTip(str(path))
            name.setWordWrap(True)
            row.addWidget(name, 1)
            remove = QPushButton("×")
            remove.setFixedWidth(40)
            remove.setToolTip(f"Убрать из списка: {path.name}")
            remove.clicked.connect(lambda checked=False, item=path: self._remove_source_file(item))
            self.remove_file_buttons.append(remove)
            row.addWidget(remove)
            rows.addLayout(row)
        self.file_list.setWidget(page)
        self.file_list.setVisible(bool(self._source_files))

    def _remove_source_file(self, path):
        if not self._selection_locked():
            self._source_files = tuple(item for item in self._source_files if item != path)
            self._render_source_files()

    def _clear_source(self):
        if not self._selection_locked():
            self._source_files = ()
            self._render_source_files()

    def _browse_source_folder(self):
        if self._selection_locked():
            return
        folder = QFileDialog.getExistingDirectory(self, "Выберите папку с файлами",
                                                  "" if self._source_files else self.source_input.text())
        if folder:
            self._source_files = ()
            self._render_source_files()
            self.source_input.setText(folder)

    def _pick_source(self, label):
        choice, ok = QInputDialog.getItem(self, "Источник файлов",
            f"Что выбрать для категории «{label}»?", ["Папка", "Отдельные файлы"], 0, False)
        if not ok:
            return "", ()
        if choice == "Отдельные файлы":
            names, _ = QFileDialog.getOpenFileNames(self, "Выберите файлы", "", "Все файлы (*)")
            if names:
                self._add_source_files(names)
            return "", self._source_files
        return QFileDialog.getExistingDirectory(self, f"Выберите папку: {label}"), ()

    def _set_registry_enabled(self, enabled):
        for widget in (self.registry_date_button, self.registry_suffix_input, self.registry_save_button, self.registry_check_button, self.registry_unlock_button):
            widget.setEnabled(enabled and self.app_info is not None)

    def _recover_registry_lock(self):
        if not self.app_info:
            return
        answer = QMessageBox.question(self, "Восстановление приписок",
            "Убедитесь, что на других устройствах завершено редактирование приписок. "
            "Будет снята только пустая блокировка старше 15 минут; сам файл приписок останется прежним.\n\n"
            + self.app_info.registry_path + ".lock", QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if answer == QMessageBox.Yes:
            self._start_suffix_task("unlock", self.registry_date, callback=lambda removed: self.registry_status.setText(
                "Блокировка снята. Теперь сохраните приписку." if removed else "Блокировки нет. Можно сохранить приписку."))

    def _start_suffix_task(self, action, day, suffix=None, callback=None, *, for_upload=False):
        if self._suffix_thread is not None or self._update_thread is not None or self._token_check is not None:
            return
        token = self.env_service.load_token()
        if not token or not self.app_info:
            QMessageBox.warning(self, "Приписки", "Укажите токен и app.update_path в config.json.")
            return
        self._suffix_callback = callback
        self._suffix_for_upload = for_upload
        self._suffix_thread = SuffixThread(DateSuffixService(self.app_info, token), action, day, suffix, self.config.destinations, self)
        self._suffix_thread.finished.connect(self._suffix_finished)
        self.send_button.setEnabled(False)
        self.source_input.setEnabled(False)
        self.browse_button.setEnabled(False)
        self.files_button.setEnabled(False)
        self.update_button.setEnabled(False)
        self.token_check_button.setEnabled(False)
        self.token_save_button.setEnabled(False)
        self._set_registry_enabled(False)
        self._operation_started({"save": "Сохранение приписки…", "lookup": "Чтение приписки…",
                                 "inspect": "Проверка папок…", "rename": "Переименование папки…",
                                 "unlock": "Снятие зависшей блокировки…", "settings": "Скачивание JSON настроек…"}.get(action, "Работа с приписками…"))
        if for_upload:
            self.current_state_label.setText("Проверка приписки на Яндекс.Диске…")
        elif action == "settings":
            self.configuration_editor.status.setText("Скачивание JSON настроек…")
        else:
            self.registry_status.setText("Обращение к Яндекс.Диску…")
        self._suffix_thread.start()

    def _suffix_finished(self):
        self._operation_finished()
        worker, self._suffix_thread = self._suffix_thread, None
        callback, self._suffix_callback = self._suffix_callback, None
        self._set_busy(False)
        self.token_check_button.setEnabled(True)
        self.token_save_button.setEnabled(True)
        self.update_button.setEnabled(self.app_info is not None)
        self._set_registry_enabled(True)
        value, error = worker.value, worker.error
        worker.deleteLater()
        if error:
            if worker.action == "settings":
                self.configuration_editor.status.setText(error)
            elif self._suffix_for_upload:
                self.current_state_label.setText("Не удалось проверить приписку")
                self.current_detail_label.setText("Загрузка отменена, чтобы не отправить файлы в неверную папку.")
            else:
                self.registry_status.setText(error)
            QMessageBox.warning(self, "Настройки" if worker.action == "settings" else "Приписки", error)
            return
        if worker.action == "settings":
            self.configuration_editor.status.setText("JSON настроек скачан и проверен.")
        if callback is not None:
            callback(value)

    def _choose_registry_date(self):
        selected = self._choose_date(self.registry_date)
        if selected is not None:
            self.registry_date = selected
            self.registry_date_button.setText(selected.strftime("%d.%m.%Y"))
            self.registry_suffix_input.clear()
            self._start_suffix_task("lookup", selected, callback=self._registry_loaded)

    def _registry_loaded(self, suffix):
        self.registry_suffix_input.setText(suffix or "")
        self.registry_status.setText("Запись найдена." if suffix else "На эту дату приписки ещё нет.")

    def _save_registry_suffix(self):
        try:
            suffix = validate_suffix(self.registry_suffix_input.text())
        except ConfigError as exc:
            QMessageBox.warning(self, "Приписки", str(exc))
            return
        day = self.registry_date
        self._start_suffix_task("lookup", day, callback=lambda previous: self._confirm_registry_change(day, previous, suffix))

    def _confirm_registry_change(self, day, previous, suffix):
        if previous is not None:
            answer = QMessageBox.question(self, "Изменить приписку?",
                f"Дата: {day:%d.%m.%Y}\nСейчас: «{previous}»\nНовая приписка: «{suffix or 'удалить приписку'}»\n\n"
                "Действительно хотите изменить приписку?", QMessageBox.Ok | QMessageBox.Cancel, QMessageBox.Cancel)
            if answer != QMessageBox.Ok:
                self.registry_status.setText("Изменение приписки отменено.")
                return
        elif not suffix:
            self.registry_status.setText("На эту дату приписки нет.")
            return
        self._start_suffix_task("save", day, (suffix, previous),
            callback=lambda _: self.registry_status.setText("Приписка сохранена на Яндекс.Диске." if suffix
                                                           else "Приписка удалена."))

    def _inspect_registry_folders(self):
        self._start_suffix_task("inspect", self.registry_date, callback=self._show_folder_report)

    def _show_folder_report(self, report):
        self.registry_suffix_input.setText(report.suffix)
        lines = [f"Сохранённая приписка: {report.suffix or 'нет'}."]
        candidates = []
        for match in report.matches:
            if match.source == match.target:
                lines.append(f"Совпадает: {match.source}")
            elif match.conflict:
                lines.append(f"Конфликт (путь назначения занят): {match.source}")
            else:
                lines.append(f"Не совпадает: {match.source}")
                candidates.append(match)
        for missing in report.missing:
            lines.append(f"Папка не найдена: {missing}")
        if not report.matches and not report.missing:
            lines.append("В настроенных маршрутах нет тега {date}.")
        self.registry_status.setText("\n".join(lines))
        if not candidates:
            QMessageBox.information(self, "Проверка папок", "\n".join(lines))
            return
        labels = [f"{item.source} → {item.target}" for item in candidates]
        selected, ok = QInputDialog.getItem(self, "Переименование папки",
            "Выберите папку, которую нужно переименовать. Слияние и перезапись запрещены.",
            labels, 0, False)
        if not ok:
            return
        item = candidates[labels.index(selected)]
        if QMessageBox.question(self, "Переименовать папку", f"{item.source}\n→ {item.target}\n\nПодтвердить?",
                                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        self._start_suffix_task("rename", self.registry_date, item,
                                callback=lambda _: self._inspect_registry_folders())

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
        self._set_registry_enabled(False)
        self.token_status.setText("Проверка соединения…")
        self._operation_started("Проверка токена Яндекс.Диска…")
        self._token_check = TokenCheck(self.env_service, token, self)
        self._token_check.result.connect(self._token_result)
        self._token_check.finished.connect(self._token_check_finished)
        self._token_check.start()

    def _token_result(self, valid, error):
        self.token_status.setText(error or ("Соединение установлено." if valid else "Неверный токен."))

    def _token_check_finished(self):
        self._operation_finished()
        self.token_check_button.setEnabled(True)
        self.update_button.setEnabled(self.app_info is not None and self._update_thread is None)
        self._token_check.deleteLater()
        self._token_check = None
        self._set_registry_enabled(True)

    def _set_update_busy(self, busy):
        self.update_button.setEnabled(not busy and self.app_info is not None and self._token_check is None)
        self.cancel_update_button.setEnabled(busy)
        self.send_button.setEnabled(not busy and not self.upload_in_progress and self.config is not None)
        self.token_check_button.setEnabled(not busy)
        self.token_save_button.setEnabled(not busy)
        self._set_registry_enabled(not busy)

    def _check_update(self):
        if not self.app_info or self._update_thread is not None or self._suffix_thread is not None or self.upload_in_progress:
            return
        token = self.env_service.load_token()
        if not token:
            self.update_status.setText("Сначала введите и сохраните токен Яндекс.Диска.")
            return
        try:
            app_info = self.config_service.load().app
            if app_info is None:
                raise ConfigError("В JSON не задан раздел app.")
        except ConfigError as exc:
            self.update_status.setText(str(exc))
            QMessageBox.warning(self, "Обновление", str(exc))
            return
        self.update_progress.show()
        self.update_progress.setRange(0, 0)
        self.update_status.setText("Проверка версии на Яндекс.Диске…")
        self._start_update_thread(UpdateService(app_info, token, config_path=self.config_service.config_path))

    def _start_update_thread(self, service, release=None):
        self._operation_started("Скачивание и проверка обновления…" if release else "Проверка обновлений…")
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
        self._operation_started(phase, percent if total else None)

    def _cancel_update(self):
        if self._update_thread is not None:
            self._update_thread.cancel()
            self.cancel_update_button.setEnabled(False)
            self.update_status.setText("Отмена обновления…")

    def _update_finished(self):
        self._operation_finished()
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

    def _choose_date(self, initial=None):
        dialog = QDialog(self)
        dialog.setWindowTitle("Дата загрузки")
        layout = QVBoxLayout(dialog)
        layout.addWidget(QLabel("Выберите дату для папки на Яндекс.Диске."))
        calendar = QCalendarWidget()
        calendar.setLocale(QLocale(QLocale.Russian, QLocale.Russia))
        calendar.setSelectedDate(QDate(initial.year, initial.month, initial.day) if initial else QDate.currentDate())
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
        if (self.upload_in_progress or self._update_thread is not None or self._suffix_thread is not None
                or self._token_check is not None or self._update_installing or not self.config):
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
        self._start_suffix_task("lookup", selected_date,
            callback=lambda suffix: self._upload_with_suffix(destination, selected_date, suffix),
            for_upload=True)

    def _upload_with_suffix(self, destination, selected_date, saved_suffix):
        if saved_suffix is not None:
            suffix = saved_suffix
        elif self.config.ask_date_suffix:
            suffix = self._choose_suffix()
            if suffix is None:
                self.current_state_label.setText("Отправка отменена")
                return
        else:
            suffix = ""

        selected_files = self._source_files
        folder = self.source_input.text().strip() if not selected_files else ""
        if folder and Path(folder).is_file():
            selected_files, folder = (Path(folder),), ""
        if not folder and not selected_files:
            folder = self.local_inputs[destination.id].text().strip()
        if folder:
            valid, message = PathValidator.validate_local_directory(folder)
            if not valid:
                QMessageBox.warning(self, "Папка недоступна", message)
                folder = ""
        if not folder and not selected_files:
            folder, selected_files = self._pick_source(destination.label)
            if not folder and not selected_files:
                self.current_state_label.setText("Отправка отменена")
                return

        remote = destination.resolve_path(selected_date, suffix)
        root = selected_files[0].parent if selected_files else Path(folder)
        task = UploadTask(root, remote, destination.id, destination.label, destination.extensions,
                          selected_files=selected_files)
        self.upload_in_progress = True
        self._set_busy(True)
        self.current_state_label.setText("Подготовка")
        self.current_detail_label.setText(f"{destination.label} → {remote}")
        self.progress_bar.setRange(0, 0)
        self.progress_bar.setFormat("Поиск файлов…")
        self.upload_worker.prepare()
        self.upload_queue.add_task(task)

    def _set_busy(self, busy):
        self.file_list.setEnabled(not busy)
        self.clear_source_button.setEnabled(not busy)
        if busy:
            self._operation_started("Подготовка загрузки и поиск файлов…")
        self.send_button.setEnabled(not busy and self.config is not None)
        self.source_input.setEnabled(not busy)
        self.browse_button.setEnabled(not busy)
        self.files_button.setEnabled(not busy)
        self.tabs.setTabEnabled(1, not busy)
        self.tabs.setTabEnabled(2, not busy)
        self.cancel_button.setEnabled(busy)

    def _cancel_upload(self):
        self.upload_worker.cancel()
        self.cancel_button.setEnabled(False)
        self.current_state_label.setText("Отмена загрузки…")
        self._operation_started("Отмена загрузки…")

    def on_task_started(self, task):
        if not self._closing and self.cancel_button.isEnabled():
            self.current_state_label.setText("Подготовка загрузки")
            self._operation_started("Подготовка загрузки…")

    def on_task_progress(self, task, uploaded, total):
        if self._closing or not self.cancel_button.isEnabled():
            return
        percent = min(99, uploaded * 100 // total) if total else 0
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(percent)
        self.progress_bar.setFormat(f"{percent}%")
        self.current_state_label.setText("Загрузка")
        self._operation_started("Загрузка файлов на Яндекс.Диск", percent if total else None)
        self.current_detail_label.setText(
            f"{task.label} · {self._format_size(uploaded)} / {self._format_size(total)}")

    def _finish(self, state, detail, success=False):
        self._operation_finished()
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
        if self._suffix_thread is not None:
            QMessageBox.information(self, "Приписки", "Дождитесь окончания обращения к Яндекс.Диску.")
            event.ignore()
            return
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

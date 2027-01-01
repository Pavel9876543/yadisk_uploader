"""Rarely changed configuration, edited as fields while preserving the original JSON."""

from copy import deepcopy
import re
from uuid import uuid4

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import (QCheckBox, QFormLayout, QGroupBox, QHBoxLayout, QLabel,
                            QLineEdit, QPushButton, QScrollArea, QVBoxLayout, QWidget,
                            QPlainTextEdit)

from services.config_service import ConfigError, parse_routing


APP_FIELDS = (
    ("name", "Название программы"), ("update_path", "Общая папка обновлений"),
    ("windows_archive_path", "ZIP для Windows"), ("windows_version_path", "Файл версии Windows"),
    ("android_apk_path", "APK для Android"), ("android_version_path", "Файл версии Android"),
    ("date_suffixes_path", "Общий файл приписок"),
    ("settings_path", "JSON настроек на Яндекс.Диске"),
)


class ConfigurationEditor(QScrollArea):
    def __init__(self, service, before_save, on_saved, parent=None, on_complete=None, transfer_actions=None):
        super().__init__(parent)
        self.service, self.before_save, self.on_saved = service, before_save, on_saved
        self.on_complete = on_complete
        self.transfer_actions = transfer_actions
        self.setWidgetResizable(True)
        self.reload()

    def reload(self):
        try:
            self.original = self.service.load_document()
            parse_routing(self.original)
            self.document = deepcopy(self.original)
            self.error = ""
        except ConfigError as exc:
            self.original = self.document = {}
            self.error = str(exc)
        self.rebuild()

    def group(self, title, layout):
        group = QGroupBox(title)
        body = QVBoxLayout(group)
        layout.addWidget(group)
        return body

    def field(self, layout, label, node, key, tag, optional=False, readonly=False):
        form = QFormLayout()
        form.setRowWrapPolicy(QFormLayout.WrapLongRows)
        field = QLineEdit(str(node.get(key, "")))
        field.setObjectName(tag)
        field.setReadOnly(readonly)
        if optional:
            field.setPlaceholderText("Не задано — используются прежние значения по умолчанию")
        def changed(value):
            if optional and not value.strip():
                node.pop(key, None)
            else:
                node[key] = value
        if not readonly:
            field.textChanged.connect(changed)
        form.addRow(label, field)
        layout.addLayout(form)
        return field

    def button(self, row, text, callback):
        button = QPushButton(text)
        button.clicked.connect(lambda: callback())
        row.addWidget(button)
        return button

    def rebuild(self):
        old = self.takeWidget()
        if old is not None:
            old.deleteLater()
        page = QWidget()
        layout = QVBoxLayout(page)
        hint = QLabel("Редкие настройки. Изменения применяются только после сохранения. Токен и локальные папки сохраняются отдельно.")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        if self.transfer_actions:
            export, import_, remote = self.transfer_actions
            row = QHBoxLayout()
            self.button(row, "Экспорт JSON…", export)
            self.button(row, "Импорт JSON…", import_)
            layout.addLayout(row)
            row = QHBoxLayout()
            self.button(row, "Обновить настройки через Яндекс.Диск", remote)
            layout.addLayout(row)
            note = QLabel("Полный экспорт содержит токен и локальные папки. Перед импортом рекомендуется сохранить текущие настройки.")
            note.setWordWrap(True)
            layout.addWidget(note)
        row = QHBoxLayout()
        self.save_button = self.button(row, "Сохранить конфигурацию", self.save)
        self.button(row, "Перечитать", self.reload)
        layout.addLayout(row)
        self.status = QLabel(self.error)
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        if self.document:
            app = self.document.get("app", {})
            body = self.group("Программа и обновления", layout)
            body.addWidget(QLabel("Версия: " + str(app.get("version", "не задана"))))
            for key, label in APP_FIELDS:
                self.field(body, label, app, key, "app." + key, optional=key not in ("name", "update_path"))
            body = self.group("Приписки к датам", layout)
            self.ask_suffix = QCheckBox("Спрашивать приписку при отправке")
            self.ask_suffix.setChecked(self.document.get("ask_date_suffix", False))
            self.ask_suffix.toggled.connect(lambda value: self.document.__setitem__("ask_date_suffix", value))
            body.addWidget(self.ask_suffix)
            body.addWidget(QLabel("Готовые приписки — по одной в строке"))
            self.suffixes = QPlainTextEdit("\n".join(self.document.get("date_suffixes", [])))
            self.suffixes.setMaximumHeight(160)
            self.suffixes.textChanged.connect(lambda: self.document.__setitem__(
                "date_suffixes", [line.strip() for line in self.suffixes.toPlainText().splitlines() if line.strip()]))
            body.addWidget(self.suffixes)
            body = self.group("Вопросы, категории и пути загрузки", layout)
            note = QLabel("В путях можно использовать {year}, {date}, {R}. Сохранённые идентификаторы категорий остаются прежними.")
            note.setWordWrap(True)
            body.addWidget(note)
            self.question(body, self.document, "root")
        layout.addStretch()
        self.setWidget(page)

    def question(self, layout, node, tag):
        self.field(layout, "Вопрос", node, "question", tag + ".question")
        options = node.get("options", [])
        for index, option in enumerate(options):
            body = self.group(option.get("label", "Новый раздел"), layout)
            identity = option.get("id", tag + "." + str(index))
            self.field(body, "Название варианта", option, "label", str(identity) + ".label")
            if "options" in option:
                self.question(body, option, tag + "." + str(index))
            else:
                self.field(body, "Путь на Яндекс.Диске", option, "yadisk_path", str(identity) + ".yadisk_path")
                ext = {"value": ", ".join(option.get("extensions", []))}
                field = self.field(body, "Расширения через запятую", ext, "value", str(identity) + ".extensions")
                field.textChanged.connect(lambda value, item=option: item.__setitem__(
                    "extensions", [part for part in re.split(r"[,;\s]+", value.strip()) if part]))
            row = QHBoxLayout()
            self.button(row, "Выше", lambda i=index: self.move(options, i, -1))
            self.button(row, "Ниже", lambda i=index: self.move(options, i, 1))
            self.button(row, "Удалить", lambda i=index: self.remove(options, i))
            body.addLayout(row)
        row = QHBoxLayout()
        self.button(row, "+ Категория файлов", lambda: self.add(node, False))
        self.button(row, "+ Раздел с вопросом", lambda: self.add(node, True))
        layout.addLayout(row)

    def add(self, parent, question):
        value = {"label": "Новый раздел", "question": "Выберите вариант", "options": []} if question else {
            "id": "category_" + uuid4().hex[:8], "label": "Новая категория", "yadisk_path": "/Архив/{date}", "extensions": [".jpg"]}
        parent.setdefault("options", []).append(value)
        self.rebuild()

    def move(self, options, index, step):
        target = index + step
        if 0 <= target < len(options):
            options[index], options[target] = options[target], options[index]
            self.rebuild()

    def remove(self, options, index):
        options.pop(index)
        self.rebuild()

    def save(self):
        started = False
        try:
            self.before_save()
            started = True
            config = self.service.save_document(self.document, self.original)
            self.original = deepcopy(self.document)
            self.on_saved(config)
            self.status.setText("Конфигурация сохранена. Предыдущий JSON: config.json.bak")
        except (ConfigError, OSError, ValueError) as exc:
            self.status.setText(str(exc))
        finally:
            if started and self.on_complete:
                self.on_complete()

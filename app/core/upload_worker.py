"""Keep upload work off the Qt GUI thread."""

from threading import Event
from time import sleep

from PyQt5.QtCore import QObject, pyqtSlot

from .file_selection import NoMatchingFiles, UploadCancelled, select_files, select_explicit_files
from .upload_task import TaskStatus
from integrations.yadisk_client import YadiskClient
from utils.logger import logger
from utils.error_translator import translate_exception


class UploadWorker(QObject):
    def __init__(self, queue, signals):
        super().__init__()
        self.queue = queue
        self.signals = signals
        self._stop = Event()
        self._cancel = Event()

    def prepare(self):
        # Called by the GUI before queuing the next (and only) folder.
        self._cancel.clear()

    def cancel(self):
        self._cancel.set()

    def stop(self):
        self._stop.set()
        self.cancel()

    def should_cancel(self):
        return self._stop.is_set() or self._cancel.is_set()

    @pyqtSlot()
    def run(self):
        while not self._stop.is_set():
            task = self.queue.get_next_task()
            if task is None:
                sleep(0.1)
                continue
            self._process_task(task)

    def _process_task(self, task):
        try:
            task.status = TaskStatus.IN_PROGRESS
            self.signals.task_started.emit(task)
            # Reject an empty/mismatched folder before any network requests.
            files = (select_explicit_files(task.selected_files, task.extensions, self.should_cancel)
                     if task.selected_files else select_files(task.local_path, task.extensions, self.should_cancel))
            if self.should_cancel():
                raise UploadCancelled("Загрузка прервана пользователем")
            with YadiskClient() as client:
                task.result = client.upload_folder(
                    task.local_path, task.yadisk_path, files=files, flat=bool(task.selected_files),
                    on_progress=lambda done, total: self.signals.task_progress.emit(task, done, total),
                    should_cancel=self.should_cancel,
                )
            if task.result.failed:
                task.status = TaskStatus.ERROR
                details = "\n".join(f"{name}: {message}" for name, message in task.result.failed[:10])
                if len(task.result.failed) > 10:
                    details += "\n… остальные ошибки в журнале."
                task.error_message = (f"Загружено: {task.result.uploaded}; пропущено: {task.result.skipped}; "
                                      f"ошибок: {len(task.result.failed)}.\n\n{details}")
                self.signals.task_error.emit(task, task.error_message)
            else:
                task.status = TaskStatus.DONE
                self.signals.task_finished.emit(task)
        except UploadCancelled:
            task.status = TaskStatus.CANCELLED
            self.signals.task_cancelled.emit(task)
        except Exception as exc:
            task.status = TaskStatus.ERROR
            task.error_message = str(exc) if isinstance(exc, NoMatchingFiles) else translate_exception(exc)
            logger.warning("Не удалось завершить загрузку %s: %s", task.category, task.error_message)
            self.signals.task_error.emit(task, task.error_message)

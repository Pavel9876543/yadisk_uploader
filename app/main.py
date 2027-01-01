import sys
import traceback

from PyQt5.QtWidgets import QApplication, QMessageBox

from ui.main_window import MainWindow
from utils.logger import LOG_PATH, logger


def main():
    # Qt5's embedded qt.conf can corrupt a Cyrillic install path on Windows.
    # Pass the wheel/bundle plugin directory directly as a Unicode Qt string.
    if sys.platform == "win32":
        from pathlib import Path
        import PyQt5
        from PyQt5.QtCore import QCoreApplication
        plugins = Path(PyQt5.__file__).parent / "Qt5" / "plugins"
        if plugins.is_dir():
            QCoreApplication.setLibraryPaths([str(plugins)])
    app = QApplication(sys.argv)
    window = MainWindow()
    if len(sys.argv) == 3 and sys.argv[1] == "--self-test":
        import json
        from pathlib import Path
        try:
            if window.config_error or not window.app_info:
                raise RuntimeError(window.config_error or "Missing app config")
            window.show()
            app.processEvents()
            Path(sys.argv[2]).write_text(json.dumps({"name": window.app_info.name,
                                                    "version": window.app_info.version}), encoding="utf-8")
        finally:
            window.upload_worker.stop()
            window.upload_thread.quit()
            if not window.upload_thread.wait(5000):
                raise RuntimeError("Self-test upload thread did not stop")
            window.close()
        return
    window.show()
    sys.exit(app.exec_())


def excepthook(exc_type, exc_value, exc_tb):
    if issubclass(exc_type, KeyboardInterrupt) or "--self-test" in sys.argv:
        sys.__excepthook__(exc_type, exc_value, exc_tb)
        return

    message = str(exc_value).strip() or exc_type.__name__
    details = "".join(traceback.format_exception(exc_type, exc_value, exc_tb))

    logger.critical(
        "Необработанное исключение: %s",
        message,
        exc_info=(exc_type, exc_value, exc_tb),
    )

    app = QApplication.instance()
    if app is None:
        print("Необработанная ошибка:", file=sys.stderr)
        print(message, file=sys.stderr)
        print(details, file=sys.stderr)
        return

    box = QMessageBox()
    box.setIcon(QMessageBox.Critical)
    box.setWindowTitle("Критическая ошибка")
    box.setText("Произошла непредвиденная ошибка.")
    box.setInformativeText(
        f"{message}\n\n"
        f"Подробности записаны в лог:\n{LOG_PATH}"
    )
    box.setDetailedText(details)
    box.exec_()


sys.excepthook = excepthook

if __name__ == "__main__":
    main()

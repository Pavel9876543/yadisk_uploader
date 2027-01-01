"""Configure the Qt5 wheel/bundle before creating QApplication."""

import sys
from pathlib import Path


def configure_qt_plugins():
    if sys.platform != "win32":
        return
    import PyQt5
    from PyQt5.QtCore import QCoreApplication

    # Qt5's embedded qt.conf can corrupt a Cyrillic install path on Windows.
    # A Unicode Qt string avoids that encoding round trip.
    plugins = Path(PyQt5.__file__).parent / "Qt5" / "plugins"
    if plugins.is_dir():
        QCoreApplication.setLibraryPaths([str(plugins)])

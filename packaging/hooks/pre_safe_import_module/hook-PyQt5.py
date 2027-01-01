"""Repair Qt5's encoded qt.conf prefix when a Windows wheel lives in a Unicode path.

Keep PyInstaller's standard Qt hooks and plugin selection. Only fix the wheel
locations they consume, using the Python package path instead of Qt's qt.conf.
"""

import sys


def pre_safe_import_module(api):
    if sys.platform != "win32":
        return
    from PyInstaller.utils.hooks.qt import pyqt5_library_info as info

    if info.version is None:
        return
    prefix = info.package_location / "Qt5"
    if not (prefix / "plugins").is_dir():
        return  # Non-wheel layouts remain the responsibility of the stock hooks.
    original = info.location["PrefixPath"].rstrip("/\\")
    for key, value in info.location.items():
        if value == original or value.startswith(original + "/"):
            info.location[key] = str(prefix).replace("\\", "/") + value[len(original):]
    info.qt_inside_package = True
    info.qt_lib_dir = prefix / "bin"

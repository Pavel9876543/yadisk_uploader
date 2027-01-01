"""Build the configured Windows onedir application; never make a ZIP archive."""

import os
import subprocess
import sys
import json
import tempfile
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "app"))
from services.config_service import ConfigService


def build():
    if os.name != "nt":
        raise RuntimeError("Run compile.bat on Windows. PyInstaller is not a cross-compiler.")
    # Fail before PyInstaller can silently omit an unavailable GUI dependency.
    from PyQt5 import QtCore, QtGui, QtWidgets  # noqa: F401
    import dotenv, yadisk, requests  # noqa: F401
    app = ConfigService(ROOT / "app/config/config.json").load().app
    if app is None:
        raise RuntimeError("Set app.name, app.version and app.update_path in app/config/config.json.")
    subprocess.run(
        [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--windowed",
         "--name", app.name, "--contents-directory", "_internal",
         "--paths", str(ROOT / "app"),
         "--additional-hooks-dir", str(ROOT / "packaging/hooks"),
         "--hidden-import", "PyQt5.QtCore", "--hidden-import", "PyQt5.QtGui",
         "--hidden-import", "PyQt5.QtWidgets",
         "--collect-submodules", "yadisk",
         "--add-data", f"app/config/config.json{os.pathsep}config",
         "--add-data", f"app/updater/install_update.ps1{os.pathsep}updater",
         "app/main.py"],
        cwd=ROOT, check=True,
    )
    output = ROOT / "dist" / app.name
    for required in (output / f"{app.name}.exe",
                     output / "_internal/config/config.json",
                     output / "_internal/updater/install_update.ps1"):
        if not required.is_file():
            raise RuntimeError(f"Missing build component: {required}")
    # Launch the packaged app away from the source directory. Missing PyQt5,
    # Qt DLLs or platform plugins must fail the build before reaching users.
    with tempfile.TemporaryDirectory(prefix="yadisk-build-check-") as temporary:
        marker = Path(temporary) / "self-test.json"
        env = os.environ.copy()
        for key in ("PYTHONPATH", "PYTHONHOME", "QT_PLUGIN_PATH", "QT_QPA_PLATFORM", "QT_QPA_PLATFORM_PLUGIN_PATH"):
            env.pop(key, None)
        env["APPDATA"] = temporary
        subprocess.run([str(output / f"{app.name}.exe"), "--self-test", str(marker)],
                       cwd=temporary, env=env, check=True, timeout=60)
        if json.loads(marker.read_text(encoding="utf-8")) != {"name": app.name, "version": app.version}:
            raise RuntimeError("Packaged application self-test failed")
    print("Packaged GUI self-test passed (PyQt5, Qt platform plugin, config and window).")
    version_file = ROOT / "dist" / PurePosixPath(app.windows_version_file).name
    version_file.write_text(app.version + "\n", encoding="utf-8")
    print(f"Application: {output}")
    print(f"Version file: {version_file}")
    print(f"Manually archive the EXE and the complete _internal folder into {app.name}.zip.")


if __name__ == "__main__":
    build()

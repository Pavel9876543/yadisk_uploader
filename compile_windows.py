"""Build the configured Windows onedir application; never make a ZIP archive."""

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "app"))
from services.config_service import ConfigService


def build():
    if os.name != "nt":
        raise RuntimeError("Run compile.bat on Windows. PyInstaller is not a cross-compiler.")
    app = ConfigService(ROOT / "app/config/config.json").load().app
    if app is None:
        raise RuntimeError("Set app.name, app.version and app.update_path in app/config/config.json.")
    subprocess.run(
        [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--windowed",
         "--name", app.name, "--contents-directory", "_internal",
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
    version_file = ROOT / "dist" / f"{app.name}_version.txt"
    version_file.write_text(app.version + "\n", encoding="utf-8")
    print(f"Application: {output}")
    print(f"Version file: {version_file}")
    print(f"Manually archive the EXE and the complete _internal folder into {app.name}.zip.")


if __name__ == "__main__":
    build()

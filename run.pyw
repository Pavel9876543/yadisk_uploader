"""Launch app/main.py on Windows; show a console only while installing dependencies."""

import ctypes
import os
from pathlib import Path
import subprocess
import sys
import traceback

ROOT = Path(__file__).resolve().parent
PYTHON = ROOT / ".venv/Scripts/python.exe"
PYTHONW = ROOT / ".venv/Scripts/pythonw.exe"
INSTALL_LOG = ROOT / "run_install.log"
PROBE = "import sys; assert sys.version_info >= (3,10); from PyQt5 import QtCore, QtGui, QtWidgets; import dotenv, yadisk, requests"


def dependencies_ready():
    if not PYTHON.is_file() or not PYTHONW.is_file():
        return False
    result = subprocess.run([str(PYTHON), "-c", PROBE], cwd=ROOT,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            creationflags=subprocess.CREATE_NO_WINDOW, timeout=30)
    return result.returncode == 0


def install_worker():
    """Runs in a separate console, copies installer output to a persistent log."""
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    with INSTALL_LOG.open("wb") as log:
        process = subprocess.Popen([os.environ.get("COMSPEC", "cmd.exe"), "/d", "/c",
                                    "call setup_python.bat"], cwd=ROOT, env=env,
                                   stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        try:
            for chunk in iter(lambda: process.stdout.read(4096), b""):
                log.write(chunk)
                log.flush()
                if sys.stdout is not None:
                    sys.stdout.buffer.write(chunk)
                    sys.stdout.buffer.flush()
        finally:
            process.stdout.close()
        return process.wait()


def install_dependencies():
    # python.exe gives the installer its own temporary console. This launcher
    # stays windowless; the console exits automatically when the worker finishes.
    console_python = Path(sys.executable).with_name("python.exe")
    return subprocess.run([str(console_python), str(ROOT / "run.pyw"), "--install-only"],
                          cwd=ROOT, creationflags=subprocess.CREATE_NEW_CONSOLE).returncode


def launch_source(arguments, wait=False):
    command = [str(PYTHONW), str(ROOT / "app/main.py"), *arguments]
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    if wait:
        return subprocess.run(command, cwd=ROOT, env=env,
                              creationflags=subprocess.CREATE_NO_WINDOW).returncode
    subprocess.Popen(command, cwd=ROOT, env=env, creationflags=subprocess.CREATE_NO_WINDOW)
    return 0


def show_error(message):
    if os.environ.get("CI"):
        if sys.stderr is not None:
            print(message, file=sys.stderr)
        return
    ctypes.windll.user32.MessageBoxW(None, message, "YadiskUploader — ошибка запуска", 0x10)


def main(arguments=None):
    arguments = list(sys.argv[1:] if arguments is None else arguments)
    if sys.platform != "win32":
        raise RuntimeError("Use run.sh on Linux; run.pyw is the Windows launcher.")
    if arguments == ["--install-only"]:
        return install_worker()
    wait = "--wait" in arguments
    if wait:
        arguments.remove("--wait")
    try:
        if not dependencies_ready():
            if install_dependencies() != 0:
                raise RuntimeError(f"Не удалось установить зависимости. Подробности: {INSTALL_LOG}")
            if not dependencies_ready():
                raise RuntimeError(f"Зависимости недоступны после установки. Подробности: {INSTALL_LOG}")
        return launch_source(arguments, wait)
    except Exception as exc:
        details = ROOT / "run.log"
        try:
            details.write_text(traceback.format_exc(), encoding="utf-8")
        except OSError:
            pass
        show_error(f"Не удалось запустить программу из исходников.\n\n{exc}\n\nЖурнал: {details}")
        return 1


if __name__ == "__main__":
    sys.exit(main())

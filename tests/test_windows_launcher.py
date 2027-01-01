import importlib.machinery
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
loader = importlib.machinery.SourceFileLoader("windows_launcher", str(ROOT / "run.pyw"))
spec = importlib.util.spec_from_loader(loader.name, loader)
launcher = importlib.util.module_from_spec(spec)
loader.exec_module(launcher)


class SourceLauncherTest(unittest.TestCase):
    def test_ready_environment_does_not_run_installer(self):
        with patch.object(launcher.sys, "platform", "win32"), \
             patch.object(launcher, "dependencies_ready", return_value=True), \
             patch.object(launcher, "install_dependencies") as install, \
             patch.object(launcher, "launch_source", return_value=0) as launch:
            self.assertEqual(launcher.main(["--self-test", "a b.json"]), 0)
            install.assert_not_called()
            launch.assert_called_once_with(["--self-test", "a b.json"], False)

    def test_missing_dependencies_are_installed_before_launch(self):
        with patch.object(launcher.sys, "platform", "win32"), \
             patch.object(launcher, "dependencies_ready", side_effect=[False, True]) as ready, \
             patch.object(launcher, "install_dependencies", return_value=0) as install, \
             patch.object(launcher, "launch_source", return_value=0) as launch:
            self.assertEqual(launcher.main([]), 0)
            self.assertEqual(ready.call_count, 2)
            install.assert_called_once_with()
            launch.assert_called_once_with([], False)

    def test_failed_installation_does_not_start_application(self):
        with TemporaryDirectory() as tmp, \
             patch.object(launcher, "ROOT", Path(tmp)), \
             patch.object(launcher.sys, "platform", "win32"), \
             patch.object(launcher, "dependencies_ready", return_value=False), \
             patch.object(launcher, "install_dependencies", return_value=1), \
             patch.object(launcher, "launch_source") as launch, \
             patch.object(launcher, "show_error") as error:
            self.assertEqual(launcher.main([]), 1)
            launch.assert_not_called()
            self.assertIn("установить зависимости", error.call_args.args[0])
            self.assertTrue((Path(tmp) / "run.log").is_file())

    def test_incomplete_installation_does_not_start_application(self):
        with TemporaryDirectory() as tmp, \
             patch.object(launcher, "ROOT", Path(tmp)), \
             patch.object(launcher.sys, "platform", "win32"), \
             patch.object(launcher, "dependencies_ready", return_value=False), \
             patch.object(launcher, "install_dependencies", return_value=0), \
             patch.object(launcher, "launch_source") as launch, \
             patch.object(launcher, "show_error"):
            self.assertEqual(launcher.main([]), 1)
            launch.assert_not_called()

    def test_launch_uses_windowless_python_and_source_file(self):
        with patch.object(subprocess, "CREATE_NO_WINDOW", 0x08000000, create=True), \
             patch.object(launcher.subprocess, "Popen") as start:
            self.assertEqual(launcher.launch_source(["a b", "Приписка"]), 0)
        args, kwargs = start.call_args
        self.assertEqual(args[0], [str(launcher.PYTHONW), str(ROOT / "app/main.py"), "a b", "Приписка"])
        self.assertEqual(kwargs["creationflags"], 0x08000000)

    def test_wait_preserves_application_exit_status(self):
        with patch.object(subprocess, "CREATE_NO_WINDOW", 0x08000000, create=True), \
             patch.object(launcher.subprocess, "run", return_value=SimpleNamespace(returncode=7)):
            self.assertEqual(launcher.launch_source([], wait=True), 7)


@unittest.skipUnless(sys.platform == "win32", "Native Windows process/console test")
class NativeSourceLauncherTest(unittest.TestCase):
    def test_first_install_and_repeat_launch_use_source_without_console(self):
        with TemporaryDirectory(prefix="Я.Диск исходники ") as tmp:
            project = Path(tmp) / "Uploader source"
            project.mkdir()
            for name in ("run.bat", "run.pyw", "setup_python.bat", "requirements.txt"):
                shutil.copyfile(ROOT / name, project / name)
            shutil.copytree(ROOT / "app", project / "app", ignore=shutil.ignore_patterns("__pycache__"))
            # A packaged executable must never be selected by the source launcher.
            fake_exe = project / "dist/YadiskUploader/YadiskUploader.exe"
            fake_exe.parent.mkdir(parents=True)
            fake_exe.write_bytes(b"not an executable")
            console_record = Path(tmp) / "console.json"
            main = project / "app/main.py"
            probe = ("import ctypes as _ct, pathlib as _pa, json as _js\n"
                     f"_pa.Path({str(console_record)!r}).write_text(_js.dumps({{'console': int(_ct.windll.kernel32.GetConsoleWindow()), 'source': __file__}}), encoding='utf-8')\n")
            main.write_text(probe + main.read_text(encoding="utf-8"), encoding="utf-8")
            env = os.environ.copy()
            env.update(CI="true", APPDATA=str(Path(tmp) / "AppData"), PYTHONUTF8="1")

            def start(marker):
                # cmd.exe uses its own quoting rules, not the C runtime quoting
                # used by subprocess.list2cmdline for an argument list.
                comspec = subprocess.list2cmdline([os.environ.get("COMSPEC", "cmd.exe")])
                command = f'{comspec} /d /s /c ""{project / "run.bat"}" --wait --self-test "{marker}""'
                result = subprocess.run(command,
                                        cwd=tmp, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                        creationflags=subprocess.CREATE_NO_WINDOW, timeout=100)
                log = project / "run_install.log"
                details = result.stdout.decode("utf-8", errors="replace")
                if log.exists():
                    details += log.read_text(encoding="utf-8", errors="replace")[-4000:]
                self.assertEqual(result.returncode, 0, details)
                self.assertTrue(marker.is_file(), details)
                self.assertEqual(json.loads(marker.read_text())["version"],
                                 json.loads((project / "app/config/config.json").read_text(encoding="utf-8"))["app"]["version"])
                observed = json.loads(console_record.read_text(encoding="utf-8"))
                self.assertEqual(observed["console"], 0)
                self.assertEqual(Path(observed["source"]).resolve(), main.resolve())

            start(Path(tmp) / "first.json")
            log = project / "run_install.log"
            self.assertTrue(log.is_file())
            before = log.stat().st_mtime_ns
            # With dependencies ready, the installer is not needed at all.
            (project / "setup_python.bat").unlink()
            start(Path(tmp) / "second.json")
            self.assertEqual(log.stat().st_mtime_ns, before)


if __name__ == "__main__":
    unittest.main()

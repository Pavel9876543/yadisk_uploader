import hashlib
import io
import json
import stat
import sys
import unittest
import zipfile
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

from services.config_service import AppInfo, CONFIG_PATH, ConfigError, parse_app_info
from services.update_service import (
    Release, UpdateCancelled, UpdateError, UpdateService, extract_archive, parse_release,
)

APP = AppInfo("YadiskUploader", "1.0.0", "/Programs/YadiskUploader")


def make_archive(path, version="1.0.1", *, wrapper=False, extras=(), include_helper=True,
                 name=APP.name):
    raw = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    raw["app"].update(name=name, version=version)
    prefix = f"{APP.name}/" if wrapper else ""
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zipped:
        zipped.writestr(prefix + f"{APP.name}.exe", b"MZ" + b"fake-exe")
        zipped.writestr(prefix + "_internal/config/config.json", json.dumps(raw, ensure_ascii=False))
        if include_helper:
            zipped.writestr(prefix + "_internal/updater/install_update.ps1", "test helper")
        zipped.writestr(prefix + "_internal/library.dll", b"dependency")
        for extra, value in extras:
            if isinstance(extra, str) and "\\" in extra:
                # Windows normalizes string names in writestr before writing them.
                # Preserve the hostile bytes so this tests rejection on every OS.
                info = zipfile.ZipInfo(extra)
                info.filename = extra
                extra = info
            zipped.writestr(extra, value)


class MemoryDisk:
    def __init__(self, resources):
        self.resources = resources
        self.downloaded = []
        self.closed = False

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.closed = True

    def get_meta(self, path, **kwargs):
        return SimpleNamespace(size=len(self.resources[path]))

    def download(self, path, target, **kwargs):
        self.downloaded.append(path)
        # Multiple chunks, just like network streaming.
        content = self.resources[path]
        for offset in range(0, len(content), 64):
            target.write(content[offset:offset+64])


class VersionTest(unittest.TestCase):
    def test_metadata_and_exact_filename(self):
        data = {"name": "Disk uploader", "version": "2.0.1", "update_path": "/updates/"}
        config = parse_app_info(data)
        self.assertEqual(config, AppInfo("Disk uploader", "2.0.1", "/updates"))
        for bad in ["../bad", "NUL", "a.exe"]:
            with self.assertRaises(ConfigError):
                parse_app_info({**data, "name": bad})

    def test_version_file_utf8_bom_and_optional_hash(self):
        self.assertEqual(parse_release(b"\xef\xbb\xbf1.2.3\r\n"), Release("1.2.3"))
        self.assertEqual(parse_release(("1.2.3\nsha256=" + "A" * 64).encode()),
                         Release("1.2.3", "a" * 64))
        for bad in (b"", b"bad version", b"1.0.0\nsha256=abc", b"x" * 5000):
            with self.subTest(bad=bad[:20]), self.assertRaises(UpdateError):
                parse_release(bad)

    def test_check_reads_version_only(self):
        remote = "/Programs/YadiskUploader/YadiskUploader_version.txt"
        disk = MemoryDisk({remote: b"1.0.0"})
        service = UpdateService(APP, "token", disk_factory=lambda: disk)
        self.assertEqual(service.check().version, APP.version)
        self.assertEqual(disk.downloaded, [remote])
        self.assertTrue(disk.closed)


class ArchiveTest(unittest.TestCase):
    def test_extract_flat_and_single_wrapped_build(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            for wrapper in (False, True):
                archive = root / f"{wrapper}.zip"
                stage = root / f"stage{wrapper}"
                make_archive(archive, wrapper=wrapper)
                progress = []
                extract_archive(archive, stage, APP, Release("1.0.1"),
                                lambda *args: progress.append(args))
                self.assertEqual((stage / f"{APP.name}.exe").read_bytes()[:2], b"MZ")
                self.assertEqual((stage / "_internal/library.dll").read_bytes(), b"dependency")
                self.assertEqual(progress[-1][1], progress[-1][2])

    def test_reject_zip_slip_links_and_ambiguous_names(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            link = zipfile.ZipInfo("_internal/link")
            link.create_system = 3
            link.external_attr = (stat.S_IFLNK | 0o777) << 16
            invalid = [("../escape.exe", b"x"), ("/absolute.exe", b"x"), ("C:/evil.exe", b"x"),
                       ("_internal/../../outside", b"x"), ("_internal/CON", b"x"),
                       ("_internal/a\\b", b"x"), ("_internal/LIBRARY.DLL", b"x"),
                       (link, b"../../outside"), ("unexpected.exe", b"x")]
            for index, extra in enumerate(invalid):
                with self.subTest(extra=extra):
                    archive = root / f"{index}.zip"
                    make_archive(archive, extras=[extra])
                    with self.assertRaises(UpdateError):
                        extract_archive(archive, root / f"stage{index}", APP, Release("1.0.1"))
            self.assertFalse((root / "escape.exe").exists())

    def test_reject_missing_components_wrong_version_or_name(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            for index, kwargs in enumerate((
                {"include_helper": False}, {"version": "2.0.0"}, {"name": "Other"}
            )):
                archive = root / f"{index}.zip"
                make_archive(archive, **kwargs)
                with self.assertRaises(UpdateError):
                    extract_archive(archive, root / f"stage{index}", APP, Release("1.0.1"))

    def test_download_preparation_and_checksum(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            archive = root / "release.zip"
            make_archive(archive)
            content = archive.read_bytes()
            remote = "/Programs/YadiskUploader/YadiskUploader.zip"
            disk = MemoryDisk({remote: content})
            release = Release("1.0.1", hashlib.sha256(content).hexdigest())
            work = root / "work"
            work.mkdir()
            with patch("services.update_service.tempfile.mkdtemp", return_value=str(work)):
                prepared = UpdateService(APP, "token", disk_factory=lambda: disk).prepare(release)
            self.assertEqual(prepared.release, release)
            self.assertTrue((prepared.stage_dir / f"{APP.name}.exe").is_file())
            self.assertFalse((work / "update.zip").exists())
            self.assertEqual(disk.downloaded, [remote])

    def test_bad_checksum_and_cancel_cleanup(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            archive = root / "release.zip"
            make_archive(archive)
            remote = "/Programs/YadiskUploader/YadiskUploader.zip"
            for index, release, cancellable in ((1, Release("1.0.1", "0" * 64), False),
                                                (2, Release("1.0.1"), True)):
                work = root / f"work{index}"
                work.mkdir()
                disk = MemoryDisk({remote: archive.read_bytes()})
                with patch("services.update_service.tempfile.mkdtemp", return_value=str(work)):
                    with self.assertRaises(UpdateCancelled if cancellable else UpdateError):
                        UpdateService(APP, "token", disk_factory=lambda: disk).prepare(
                            release, should_cancel=lambda: cancellable)
                self.assertFalse(work.exists())


if __name__ == "__main__":
    unittest.main()

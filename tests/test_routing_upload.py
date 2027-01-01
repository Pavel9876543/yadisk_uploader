import os
import sys
import threading
import unittest
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

from core.file_selection import NoMatchingFiles, UploadCancelled, select_files
from core.upload_task import UploadResult, UploadTask, TaskStatus
from core.upload_worker import UploadWorker
from integrations.yadisk_client import YadiskClient
from services.config_service import CONFIG_PATH, ConfigError, ConfigService, parse_routing, validate_suffix


def leaf(identifier="audio", label="Аудио"):
    return {"id": identifier, "label": label, "yadisk_path": "/Archive/{R}/{year}/{date}/Audio",
            "extensions": ["mp3", ".WAV", ".wav"]}


class RoutingTest(unittest.TestCase):
    def test_default_routes_and_presets(self):
        config = ConfigService().load()
        self.assertEqual([d.id for d in config.destinations], ["processed_photos", "raw_photos", "video"])
        self.assertEqual(len(config.root.options), 2)
        self.assertIn("Рождество", config.date_suffixes)
        self.assertIn(".cr3", config.destinations[1].extensions)
        self.assertIn(".mp4", config.destinations[2].extensions)
        self.assertIn(".jpg", config.destinations[0].extensions)

    def test_multiple_question_levels_and_date_tags(self):
        config = parse_routing({"question": "first", "options": [
            {"label": "next", "question": "second", "options": [
                {"label": "third", "question": "third", "options": [leaf()]}
            ]}, leaf("other", "Other")]})
        dest = config.destinations[0]
        self.assertEqual(dest.extensions, (".mp3", ".wav"))
        self.assertEqual(dest.resolve_path(date(2024, 12, 25), "Рождество", today=date(2026, 1, 1)),
                         "/Archive/2026/2024/2024.12.25 Рождество/Audio")
        self.assertEqual(dest.resolve_path(date(2024, 12, 25), today=date(2026, 1, 1)),
                         "/Archive/2026/2024/2024.12.25/Audio")
        literal = leaf()
        literal["yadisk_path"] = "/Audio"
        self.assertEqual(parse_routing({"question": "q", "options": [literal]}).destinations[0]
                         .resolve_path(date.today(), "Test"), "/Audio")

    def test_invalid_routing_never_falls_back(self):
        bad_leaves = []
        for field, value in [("yadisk_path", "relative"), ("yadisk_path", "/{unknown}"),
                             ("yadisk_path", "/../x"), ("extensions", []), ("extensions", ["*"])]:
            entry = leaf()
            entry[field] = value
            bad_leaves.append(entry)
        for entry in bad_leaves:
            with self.subTest(entry=entry), self.assertRaises(ConfigError):
                parse_routing({"question": "q", "options": [entry]})
        with self.assertRaises(ConfigError):
            parse_routing({"question": "q", "options": [leaf(), leaf(label="duplicate")]})
        with self.assertRaises(ConfigError):
            validate_suffix("bad/name")
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            path.write_text("{bad", encoding="utf-8")
            with self.assertRaises(ConfigError):
                ConfigService(config_path=path).load()

    def test_local_settings_survive_restart_and_do_not_rewrite_rules(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = root / "config.json"
            settings = root / "settings.json"
            config.write_bytes(CONFIG_PATH.read_bytes())
            original = config.read_bytes()
            service = ConfigService(config, settings)
            self.assertEqual(service.load_local_paths(), {})
            paths = {"processed_photos": "C:/Фото", "video": "D:/Видео", "raw_photos": ""}
            service.save_local_paths(paths)
            self.assertEqual(ConfigService(config, settings).load_local_paths(), paths)
            self.assertEqual(config.read_bytes(), original)


class SelectionTest(unittest.TestCase):
    def test_case_insensitive_recursive_extension_filter(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / "nested").mkdir()
            (folder / "nested" / "A.JPG").write_bytes(b"photo")
            (folder / "B.jpg").write_bytes(b"photo")
            (folder / "C.mp4").write_bytes(b"video")
            (folder / "nested" / "NOT.JPG").mkdir()
            self.assertEqual({p.name for p in select_files(folder, (".jpg",))}, {"A.JPG", "B.jpg"})
            self.assertEqual([p.name for p in select_files(folder, (".mp4",))], ["C.mp4"])
            with self.assertRaisesRegex(NoMatchingFiles, "не найдены"):
                select_files(folder, (".wav",))
            with self.assertRaises(UploadCancelled):
                select_files(folder, (".jpg",), lambda: True)

    def test_symlink_not_uploaded(self):
        with TemporaryDirectory() as tmp, TemporaryDirectory() as outside:
            folder = Path(tmp)
            source = Path(outside) / "private.jpg"
            source.write_bytes(b"test")
            try:
                (folder / "linked.jpg").symlink_to(source)
            except OSError:
                self.skipTest("symlinks unavailable")
            with self.assertRaises(NoMatchingFiles):
                select_files(folder, (".jpg",))


class MemoryServer:
    def __init__(self):
        self.lock = threading.Lock()
        self.paths = {"/"}
        self.uploaded = {}
        self.existing = set()
        self.concurrent = 0
        self.max_concurrent = 0
        self.sessions = []
        self.fail_names = set()
        self.on_read = None
        self.barrier = None
        self.sizes = {}
        self.moves = []
        self.events = []

    def factory(self):
        disk = FakeDisk(self)
        self.sessions.append(disk)
        return disk


class FakeDisk:
    def __init__(self, server):
        self.server = server
        self.closed = False

    def check_token(self):
        return True

    def close(self):
        self.closed = True

    def exists(self, path):
        with self.server.lock:
            return path in self.server.paths or path in self.server.existing

    def mkdir(self, path):
        with self.server.lock:
            self.server.paths.add(path)

    def upload(self, stream, path, **kwargs):
        server = self.server
        assert kwargs["overwrite"] is Path(path).name.startswith("__yadisk_video_")
        assert kwargs["n_retries"] == 2
        with server.lock:
            server.concurrent += 1
            server.events.append(("start", path, server.concurrent))
            server.max_concurrent = max(server.max_concurrent, server.concurrent)
        try:
            if server.barrier:
                server.barrier.wait(timeout=5)
            if Path(path).name in server.fail_names:
                raise PermissionError("test file failure")
            data = bytearray()
            while chunk := stream.read(1024):
                if server.on_read:
                    server.on_read()
                data.extend(chunk)
            with server.lock:
                server.uploaded[path] = bytes(data)
                server.sizes[path] = len(data)
                server.existing.add(path)
        finally:
            with server.lock:
                server.concurrent -= 1
                server.events.append(("finish", path, server.concurrent))

    def get_meta(self, path, **kwargs):
        return SimpleNamespace(type="file", size=self.server.sizes[path])

    def move(self, source, target, **kwargs):
        assert kwargs["overwrite"] is False
        assert kwargs["wait"] is True
        server = self.server
        if target in server.existing:
            raise FileExistsError(target)
        server.uploaded[target] = server.uploaded.pop(source)
        server.sizes[target] = server.sizes.pop(source)
        server.existing.remove(source)
        server.existing.add(target)
        server.moves.append((source, target))
        server.events.append(("rename", target, server.concurrent))


class UploadTest(unittest.TestCase):
    def test_parallel_streaming_filtered_nested_and_existing(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "nested").mkdir()
            (root / "ignore.mp4").write_bytes(b"ignored")
            (root / "skip.jpg").write_bytes(b"x")
            for idx in range(4):
                (root / "nested" / f"{idx}.JPG").write_bytes(b"x" * 2500)
            server = MemoryServer()
            server.existing.add("/disk/root/skip.jpg")
            server.barrier = threading.Barrier(4)
            progress = []
            with YadiskClient(disk_factory=server.factory) as client:
                result = client.upload_folder(root, "/disk/root", extensions=(".jpg",),
                                              on_progress=lambda done, total: progress.append((done, total)))
            self.assertEqual(result, UploadResult(4, 1))
            self.assertEqual(server.max_concurrent, 4)
            self.assertEqual(set(server.uploaded), {f"/disk/root/nested/{i}.JPG" for i in range(4)})
            self.assertIn("/disk/root/nested", server.paths)
            self.assertEqual(progress[-1], (10001, 10001))
            self.assertTrue(all(session.closed for session in server.sessions))

    def test_failure_does_not_prevent_other_files(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ("bad.jpg", "good.jpg"):
                (root / name).write_bytes(b"data")
            server = MemoryServer()
            server.fail_names.add("bad.jpg")
            with YadiskClient(disk_factory=server.factory) as client:
                result = client.upload_folder(root, "/", extensions=(".jpg",))
            self.assertEqual(result.uploaded, 1)
            self.assertEqual(result.failed[0][0], "bad.jpg")
            self.assertIn("/good.jpg", server.uploaded)

    def test_cancel_during_stream_does_not_start_other_files(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ("first.mp4", "second.mp4"):
                (root / name).write_bytes(b"x" * 10000)
            server = MemoryServer()
            cancel = threading.Event()
            server.on_read = cancel.set
            with YadiskClient(disk_factory=server.factory) as client:
                with self.assertRaises(UploadCancelled):
                    client.upload_folder(root, "/disk", should_cancel=cancel.is_set,
                                         extensions=(".mp4",), max_workers=1)
            self.assertEqual(server.uploaded, {})
            self.assertTrue(all(session.closed for session in server.sessions))

    def test_no_matching_files_never_creates_remote_folders(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "video.mp4").write_bytes(b"x")
            server = MemoryServer()
            with YadiskClient(disk_factory=server.factory) as client:
                with self.assertRaises(NoMatchingFiles):
                    client.upload_folder(root, "/disk", extensions=(".jpg",))
            self.assertEqual(server.paths, {"/"})

    def test_large_video_progress_does_not_overflow_and_stream_is_seekable(self):
        size = 5 * 1024**3 + 17
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            video = root / "large.mp4"
            # Sparse file, no multi-gigabyte allocation or network transfer.
            with video.open("wb") as file:
                file.truncate(size)
            server = MemoryServer()
            progress = []

            def fake_large_upload(disk, stream, path, **kwargs):
                self.assertTrue(stream.seekable())
                stream.seek(-17, os.SEEK_END)
                self.assertEqual(len(stream.read(17)), 17)
                self.assertEqual(stream.tell(), size)
                stream.seek(0)
                self.assertEqual(len(stream.read(1024)), 1024)
                stream.seek(0, os.SEEK_END)
                disk.server.uploaded[path] = b""
                disk.server.sizes[path] = size
                disk.server.existing.add(path)

            with patch.object(FakeDisk, "upload", fake_large_upload):
                with YadiskClient(disk_factory=server.factory) as client:
                    result = client.upload_folder(root, "/disk", extensions=(".mp4",),
                                                  on_progress=lambda done, total: progress.append((done, total)))
            self.assertEqual(result.uploaded, 1)
            self.assertEqual(progress[-1], (size, size))

    def test_worker_rejects_empty_before_authentication(self):
        from unittest.mock import Mock
        with TemporaryDirectory() as tmp:
            task = UploadTask(Path(tmp), "/disk", "video", "Видео", (".mp4",))
            signals = Mock()
            worker = UploadWorker(Mock(), signals)
            with patch("core.upload_worker.YadiskClient") as client:
                worker._process_task(task)
                client.assert_not_called()
            self.assertEqual(task.status, TaskStatus.ERROR)
            self.assertIn("не найдены", task.error_message)


if __name__ == "__main__":
    unittest.main()

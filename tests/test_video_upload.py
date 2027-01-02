import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from integrations.yadisk_client import YadiskClient
from test_routing_upload import MemoryServer, FakeDisk


class VideoUploadTest(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.server = MemoryServer()

    def run_upload(self, names, **kwargs):
        files = []
        for name in names:
            file = self.root / name
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_bytes(name.encode())
            files.append(file)
        with YadiskClient(disk_factory=self.server.factory) as client:
            return client.upload_folder(self.root, "/Видео", files=files, **kwargs)

    def test_video_uses_extensionless_staging_then_original_extension_and_is_sequential(self):
        result = self.run_upload(["nested/Запись.MOV", "second.mkv", "third.MP4"])
        self.assertEqual((result.uploaded, result.failed), (3, ()))
        self.assertEqual(self.server.max_concurrent, 1)
        self.assertEqual(set(self.server.uploaded), {"/Видео/nested/Запись.MOV", "/Видео/second.mkv", "/Видео/third.MP4"})
        for source, target in self.server.moves:
            self.assertNotIn(".", Path(source).name)
            self.assertEqual(Path(source).parent, Path(target).parent)
        kinds = [event[0] for event in self.server.events]
        self.assertEqual(kinds, ["start", "finish", "rename"] * 3)

    def test_lost_move_response_is_reconciled_without_reupload(self):
        original = FakeDisk.move
        def move(disk, *args, **kwargs):
            original(disk, *args, **kwargs)
            raise TimeoutError("Response lost")
        with patch.object(FakeDisk, "move", move):
            self.assertEqual(self.run_upload(["clip.avi"]).uploaded, 1)
        self.assertEqual(len(self.server.moves), 1)

    def test_existing_original_name_is_skipped(self):
        self.server.existing.add("/Видео/clip.mov")
        result = self.run_upload(["clip.mov"])
        self.assertEqual((result.uploaded, result.skipped), (0, 1))
        self.assertEqual(self.server.events, [])

    def test_different_extensions_with_same_stem_remain_distinct(self):
        result = self.run_upload(["clip.mov", "CLIP.mkv"])
        self.assertEqual(result.uploaded, 2)
        self.assertEqual(set(self.server.uploaded), {"/Видео/clip.mov", "/Видео/CLIP.mkv"})

    def test_photo_names_are_not_normalized(self):
        result = self.run_upload(["photo.JPG", "second.jPeG", "sound.WAV"])
        self.assertEqual(result.uploaded, 3)
        self.assertEqual(set(self.server.uploaded), {"/Видео/photo.JPG", "/Видео/second.jPeG", "/Видео/sound.WAV"})
        self.assertEqual(self.server.moves, [])

    def test_failed_rename_keeps_staging_and_continues_next_video(self):
        original = FakeDisk.move
        def move(disk, source, target, **kwargs):
            if target.endswith("first.mov"):
                raise PermissionError("Cannot rename")
            return original(disk, source, target, **kwargs)
        with patch.object(FakeDisk, "move", move):
            result = self.run_upload(["first.mov", "second.mov"])
        self.assertEqual(result.uploaded, 1)
        self.assertEqual(len(result.failed), 1)
        temporary = next(path for path in self.server.uploaded if "__yadisk_video_" in path)
        self.assertIn(temporary, result.failed[0][1])
        self.assertNotIn("/Видео/first.mov", self.server.uploaded)
        self.assertIn("/Видео/second.mov", self.server.uploaded)

    def test_short_remote_video_is_not_renamed(self):
        original = FakeDisk.get_meta
        def meta(disk, path, **kwargs):
            value = original(disk, path, **kwargs)
            value.size -= 1
            return value
        with patch.object(FakeDisk, "get_meta", meta):
            result = self.run_upload(["clip.mov"])
        self.assertEqual(result.uploaded, 0)
        self.assertEqual(len(result.failed), 1)
        self.assertEqual(self.server.moves, [])

    def test_competing_final_file_is_not_overwritten(self):
        def move(disk, source, target, **kwargs):
            disk.server.uploaded[target] = b"existing"
            disk.server.existing.add(target)
            raise FileExistsError(target)
        with patch.object(FakeDisk, "move", move):
            result = self.run_upload(["clip.mov"])
        self.assertEqual(result.uploaded, 0)
        self.assertEqual(self.server.uploaded["/Видео/clip.mov"], b"existing")
        self.assertEqual(len(self.server.uploaded), 2)

    def test_photos_remain_parallel_and_video_waits_for_them(self):
        import threading
        original = FakeDisk.upload
        barrier = threading.Barrier(4)
        def upload(disk, stream, path, **kwargs):
            if path.endswith(".jpg"):
                # Count overlap inside the fake transfer, before reading its body.
                disk.server.barrier = barrier
            else:
                disk.server.barrier = None
            return original(disk, stream, path, **kwargs)
        with patch.object(FakeDisk, "upload", upload):
            result = self.run_upload(["1.jpg", "2.jpg", "3.jpg", "4.jpg", "clip.mov", "sound.wav"])
        self.assertEqual(result.uploaded, 6)
        self.assertEqual(self.server.max_concurrent, 4)
        events = self.server.events
        video_index = next(i for i, e in enumerate(events) if e[0] == "start" and "__yadisk_video_" in e[1])
        self.assertEqual(sum(e[0] == "finish" for e in events[:video_index]), 4)
        rename_index = next(i for i, e in enumerate(events) if e[0] == "rename")
        audio_index = next(i for i, e in enumerate(events) if e[0] == "start" and e[1].endswith(".wav"))
        self.assertLess(rename_index, audio_index)


if __name__ == "__main__":
    unittest.main()

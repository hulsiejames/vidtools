"""Use disposable recordings for both the queue and the command-line tests."""

import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import threading
import unittest
from unittest.mock import patch

import trim_mkv as media
import video_files
import video_jobs as jobs


class FileTests(unittest.TestCase):
    def test_time_and_progress(self):
        self.assertEqual(media.timestamp("1:23:45.250"), 5025.25)
        self.assertEqual(media.timestamp("01:30"), 90)
        for invalid in ("0", "-1", "1:60", "1:00:60", "0:0:0.0001"):
            with self.assertRaises(ValueError):
                media.timestamp(invalid)
        progress = jobs.FileProgress(0)
        self.assertIn("ETA  00:00:05", progress.update(5, 0.5))
        self.assertIn("Finishing", progress.update(10, 0.99))

    def test_folders_and_history(self):
        with TemporaryDirectory() as tmp, patch.dict(os.environ, LOCALAPPDATA=tmp):
            root = Path(tmp)
            folders = [root / f"Folder {n:02}" for n in range(20)]
            for folder in reversed(folders[:19]):
                folder.mkdir()
            self.assertEqual(video_files.quick_folders(root, root), folders[:19])
            folders[-1].mkdir()
            self.assertEqual(video_files.quick_folders(root, root), [])
            history = video_files.RecentFolders()
            for i in (0, 1, 2, 3, 1):
                history.remember(folders[i])
            self.assertEqual(video_files.RecentFolders().items, [folders[i] for i in (1, 3, 2)])
            folders[3].rmdir()
            self.assertEqual(history.available(folders[1]), [folders[2]])


class MediaTests(unittest.TestCase):
    def test_trim_and_preview(self):
        with TemporaryDirectory() as tmp:
            source = Path(tmp) / "Sample [video] & audio.mkv"
            subprocess.run([
                media.tool("ffmpeg"), "-v", "error", "-f", "lavfi", "-i",
                "testsrc2=size=160x90:rate=25", "-f", "lavfi", "-i", "sine=frequency=440",
                "-t", "4", "-c:v", "ffv1", "-c:a", "pcm_s16le", str(source)
            ], check=True)
            original = source.read_bytes()
            video = jobs.Video(source, source.stat(), *media.inspect_video(source), cut=2)
            self.assertTrue(jobs.preview_frame(source, 1.5, 160, 90).startswith(b"P6"))
            cli = [sys.executable, media.__file__, str(source), "2"]
            subprocess.run([*cli, "--dry-run"], check=True, capture_output=True)
            self.assertFalse(video.copy.exists())
            events = []
            jobs.run_batch([video], False, threading.Event(), lambda *e: events.append(e))
            self.assertEqual(events[-1][:3], ("finished", 1, 0), events)
            self.assertEqual(source.read_bytes(), original)
            duration, _, tracks = media.inspect_video(video.copy)
            self.assertAlmostEqual(duration, 2, delta=0.1)
            self.assertEqual(tracks, video.tracks)
            self.assertNotEqual(subprocess.run(cli, capture_output=True).returncode, 0)
            subprocess.run([*cli, "--replace"], check=True, capture_output=True)
            self.assertLess(source.stat().st_size, len(original))
            self.assertFalse(list(Path(tmp).glob(".trim-mkv-*")))


if __name__ == "__main__":
    unittest.main()

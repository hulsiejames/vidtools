"""Local-only recovery of clip export attempts."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from clip_export import Clip, Export, TRANSITIONS
from export_history import ExportHistory, recover
from video_jobs import Video


class HistoryTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        env = patch.dict(os.environ, LOCALAPPDATA=folder.name)
        env.start()
        self.addCleanup(env.stop)
        source = root / "Résumé & summer.mkv"
        source.write_bytes(b"synthetic fixture")
        self.video = Video(source, source.stat(), duration=4, tracks={("video", "h264"): 1})
        self.plan = Export((Clip(2145, 2999), Clip(0, 500)), TRANSITIONS[1], root / "new.mp4")
        self.history = ExportHistory()

    def test_restart_and_rotation(self):
        self.history.MAX_BYTES = 1
        entry = self.history.start(self.video, self.plan)
        interrupted, = ExportHistory().records()
        self.assertEqual(interrupted["status"], "Started")
        self.assertEqual(recover(interrupted, self.video), list(self.plan.clips))
        self.assertTrue(self.history.finish(entry, "Failed", "Encoding clip 2 failed.\nBad packet"))
        failed, = ExportHistory().records()
        self.assertEqual(failed["status"], "Failed")
        self.assertEqual(failed["total"], "00:00:03.354")
        self.assertIn("Bad packet", failed["detail"])
        self.history.start(self.video, self.plan)
        with self.history.path.open("ab") as f:
            f.write(b'[]\n{"incomplete":\xff')
        self.assertEqual([r["status"] for r in ExportHistory().records()], ["Started", "Failed"])

    def test_invalid_record_or_source_never_restores(self):
        row = self.history.start(self.video, self.plan)
        for change in (dict(transition="unknown"), dict(in_out=[]), dict(in_out=[["0", "4.001"]]),
                       dict(in_out=[["0", None]]), dict(source="other.mkv"), dict(fingerprint=None)):
            with self.subTest(change=change), self.assertRaises(ValueError):
                recover(dict(row, **change), self.video)
        with self.assertRaisesRegex(ValueError, "folder"):
            recover(row, None)
        self.video.path.write_bytes(b"replaced file")
        with self.assertRaisesRegex(ValueError, "changed"):
            recover(row, self.video)

    def test_unwritable_log(self):
        self.history.path.parent.write_bytes(b"not a directory")
        entry = self.history.start(self.video, self.plan)
        self.assertFalse(self.history.finish(entry, "Stopped", ""))
        self.assertEqual(self.history.records(), [])

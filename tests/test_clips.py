"""Decode exported samples to check ordering, join effects, audio and file safety."""

from pathlib import Path
from statistics import pstdev
import subprocess
from tempfile import TemporaryDirectory
import threading
import unittest

from clip_export import Clip, Export, TRANSITIONS, render
from video_jobs import Video
import trim_mkv as media


def ffmpeg(*args):
    result = subprocess.run([media.tool("ffmpeg"), "-v", "error", "-nostdin", "-xerror", *args],
                            stdout=subprocess.PIPE, check=True, timeout=30, creationflags=media.NO_WINDOW)
    return result.stdout


def frame(path, time):
    return ffmpeg("-ss", str(time), "-i", path, "-frames:v", "1", "-an", "-pix_fmt", "rgb24",
                  "-f", "rawvideo", "-")


def sound(path, time, channel):
    return ffmpeg("-ss", str(time), "-i", path, "-map", f"0:a:{channel}", "-t", "0.1", "-ac", "1",
                  "-f", "s16le", "-")


class ClipTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.source = self.root / "A [sample] & O'Brien.mkv"
        self.dest = self.root / "My clips.mp4"
        ffmpeg("-f", "lavfi", "-i", "color=red:size=160x90:rate=25:d=2",
               "-f", "lavfi", "-i", "color=blue:size=160x90:rate=25:d=2",
               "-f", "lavfi", "-i", "sine=f=440:d=4", "-f", "lavfi", "-i", "sine=f=900:d=4",
               "-filter_complex", "[0:v][1:v]concat=n=2:v=1:a=0[v]", "-map", "[v]",
               "-map", "2:a", "-map", "3:a", "-c:a", "pcm_s16le", "-c:v", "libx264",
               "-g", "100", "-sc_threshold", "0", self.source)
        self.clips = (Clip(2560, 3360), Clip(280, 880))
        self.video = Video(self.source, self.source.stat(), *media.inspect_video(self.source))
        self.stop = threading.Event()

    def test_transitions_order_silence_and_duration(self):
        original = self.source.read_bytes()
        for i, transition in enumerate(TRANSITIONS):
            path = self.root / f"out {i}.mp4"
            plan = Export(self.clips, transition, path)
            progress = []
            length, size, tracks = render(self.video, plan, progress.append, self.stop)
            self.assertEqual(progress, sorted(progress))
            self.assertGreater(progress[-1], .88)
            self.assertEqual(plan.duration, 3400 if i else 1400)
            self.assertAlmostEqual(length, plan.duration/1000, delta=.075)
            self.assertEqual(size, path.stat().st_size)
            self.assertEqual(tracks[("audio", "aac")], 2)
            self.assertGreater(frame(path, .2)[2], 220)  # Blue first, then red.
            self.assertGreater(frame(path, length-.25)[0], 220)
            if i:
                pixels = frame(path, 1.4)
                if i == 1:
                    self.assertLess(max(pixels), 10)
                else:
                    self.assertGreater(pstdev(pixels), 12)
                    self.assertNotEqual(pixels, frame(path, 1.6))
                for channel in (0, 1):
                    self.assertGreater(max(sound(path, .3, channel)), 20)
                    self.assertEqual(max(sound(path, 1.4, channel)), 0)
                    self.assertGreater(max(sound(path, 3.1, channel)), 20)
            ffmpeg("-i", path, "-map", "0", "-f", "null", "-")
        self.assertEqual(self.source.read_bytes(), original)

    def test_no_sound_and_no_trailing_insert(self):
        silent = self.root / "silent.mp4"
        ffmpeg("-i", self.source, "-an", "-c:v", "copy", silent)
        v = Video(silent, silent.stat(), *media.inspect_video(silent))
        plan = Export((Clip(0, 1000),), TRANSITIONS[1], self.dest)
        length, _, tracks = render(v, plan, lambda _: None, self.stop)
        self.assertAlmostEqual(length, 1, delta=.05)
        self.assertEqual(dict(tracks), {("video", "h264"): 1})

    def test_invalid_range_and_cancel(self):
        for start, end in ((-1, 1000), (100, 100), (250, 200), (0, 4050), (20, 99)):
            with self.assertRaises(ValueError):
                Clip(start, end).validate(4000)
        for clips in ((), self.clips):
            plan = Export(clips, TRANSITIONS[0], self.dest)
            with self.assertRaises(media.Cancelled if clips else ValueError):
                render(self.video, plan, lambda _: self.stop.set(), self.stop)
            self.assertFalse(self.dest.exists())
            self.assertFalse(list(self.root.glob(".trim-mkv-*")))

    def test_destination_race_and_changed_source(self):
        plan = Export(self.clips, TRANSITIONS[0], self.dest)

        def create_destination(_):
            if not self.dest.exists():
                self.dest.write_bytes(b"already here")

        with self.assertRaises(FileExistsError):
            render(self.video, plan, create_destination, self.stop)
        self.assertEqual(self.dest.read_bytes(), b"already here")
        self.assertFalse(list(self.root.glob(".trim-mkv-*")))
        with self.source.open("ab") as f:
            f.write(b"new data")
        with self.assertRaisesRegex(RuntimeError, "source changed"):
            render(self.video, plan, lambda _: None, self.stop)

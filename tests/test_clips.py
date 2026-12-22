"""Decode exported samples to check ordering, join effects, audio and file safety."""

from pathlib import Path
from statistics import pstdev
import subprocess
from tempfile import TemporaryDirectory
import threading
import unittest

from clip_export import Clip, Export, SEPARATE, TRANSITIONS, render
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
            output, = render(self.video, plan, progress.append, self.stop)
            length, size, tracks = output.duration, output.size, output.tracks
            self.assertEqual(output.path, path)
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

    def test_fractional_cuts_keep_packet_times_in_order_across_joins(self):
        # A padding frame used to cross the declared join by up to two frames.
        cases = (("60", 1001, TRANSITIONS[1], []),
                 ("60000/1001", 1235, TRANSITIONS[2], []),
                 ("60", 1001, TRANSITIONS[0], ["-vf", "select='not(between(n,60,61))'"]))
        for i, (rate, cut, transition, options) in enumerate(cases):
            with self.subTest(rate=rate, transition=transition):
                source = self.root / f"input{i}.mkv"
                ffmpeg("-f", "lavfi", "-i", f"testsrc2=size=96x64:rate={rate}:d=4",
                       "-f", "lavfi", "-i", "sine=d=4", "-c:a", "pcm_s16le", *options,
                       "-fps_mode:v", "vfr", "-c:v", "libx264", "-g", "100", source)
                video = Video(source, source.stat(), *media.inspect_video(source))
                dest = self.root / f"joined{i}.mp4"
                plan = Export((Clip(0, cut), Clip(1509, 2150), Clip(801, 1234)), transition, dest)
                output, = render(video, plan, lambda _: None, self.stop)
                self.assertAlmostEqual(output.duration, plan.duration/1000, delta=.08)
                for stream in ("V:0", "a:0"):
                    packets = media.probe(dest, "-select_streams", stream, "-show_entries", "packet=dts_time")
                    times = [float(p["dts_time"]) for p in packets["packets"]]
                    self.assertGreater(len(times), 1)
                    self.assertTrue(all(a < b for a, b in zip(times, times[1:])))
                    if stream == "V:0":
                        self.assertIn((cut + plan.gap)/1000, times)
                        self.assertIn((cut + 641 + 2*plan.gap)/1000, times)
                # Decode to the null sink on the original packet clock. Forcing a
                # nominal frame rate here would round distinct VFR frames together.
                ffmpeg("-i", dest, "-map", "0", "-fps_mode:v", "passthrough",
                       "-enc_time_base:v", "demux", "-f", "null", "-")

    def test_no_sound_and_no_trailing_insert(self):
        silent = self.root / "silent.mp4"
        ffmpeg("-i", self.source, "-an", "-c:v", "copy", silent)
        v = Video(silent, silent.stat(), *media.inspect_video(silent))
        plan = Export((Clip(0, 1000),), TRANSITIONS[1], self.dest)
        output, = render(v, plan, lambda _: None, self.stop)
        self.assertAlmostEqual(output.duration, 1, delta=.05)
        self.assertEqual(dict(output.tracks), {("video", "h264"): 1})

    def test_separate_files_keep_only_selected_ranges_in_list_order(self):
        before = self.source.read_bytes()
        folder = self.root / "Separate clips"
        plan = Export((*self.clips, self.clips[0]), SEPARATE, folder)
        self.assertEqual(plan.duration, 2200)
        progress = []
        results = render(self.video, plan, progress.append, self.stop)
        self.assertEqual(progress, sorted(progress))
        self.assertAlmostEqual(progress[-1], 1)
        expected = [folder / f"Clip {i:03}.mp4" for i in range(1, 4)]
        self.assertEqual(sorted(folder.iterdir()), expected)
        self.assertEqual([r.path for r in results], expected)
        for output, clip, channel in zip(results, plan.clips, (2, 0, 2)):
            self.assertAlmostEqual(output.duration, clip.length/1000, delta=.05)
            self.assertEqual(output.size, output.path.stat().st_size)
            self.assertEqual(dict(output.tracks), {("audio", "aac"): 2, ("video", "h264"): 1})
            for t in (.05, output.duration - .13):
                self.assertGreater(frame(output.path, t)[channel], 220)
                for track in range(2):
                    self.assertGreater(max(sound(output.path, t, track)), 20)
        with self.assertRaises(FileExistsError):
            render(self.video, plan, lambda _: None, self.stop)
        self.assertEqual(self.source.read_bytes(), before)

    def test_separate_cancel_and_late_collision_leave_no_partial_files(self):
        folder = self.root / "Separate clips"
        plan = Export(self.clips, SEPARATE, folder)
        def cancel(fraction):
            if fraction >= self.clips[0].length / plan.duration:
                self.stop.set()

        with self.assertRaises(media.Cancelled):
            render(self.video, plan, cancel, self.stop)
        self.assertFalse(folder.exists())
        self.stop.clear()
        def collide(_):
            if not folder.exists():
                folder.mkdir()
                (folder / "Clip 001.mp4").write_bytes(b"already here")

        with self.assertRaises(FileExistsError):
            render(self.video, plan, collide, self.stop)
        self.assertEqual((folder / "Clip 001.mp4").read_bytes(), b"already here")
        self.assertFalse(list(self.root.glob(".trim-mkv-*")))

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

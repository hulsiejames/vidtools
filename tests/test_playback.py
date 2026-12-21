"""Play synthetic footage through the library without using the PC's speakers."""

import os
from pathlib import Path
import runpy
import subprocess
from tempfile import TemporaryDirectory
import time
import tkinter as tk
import traceback
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import trim_mkv as media
import video_playback as playback


class TestPlayback(unittest.TestCase):
    def test_seek_pause_resume_queue_and_switch(self):
        with TemporaryDirectory() as temp, patch.dict(os.environ, LOCALAPPDATA=temp):
            path = Path(temp) / "Colours.mkv"
            subprocess.run([
                media.tool("ffmpeg"), "-nostdin", "-v", "error", "-f", "lavfi", "-i",
                "color=red:s=160x90:r=25:d=1[r];color=blue:s=160x90:r=25:d=3[b];"
                "[r][b]concat=n=2:v=1:a=0", "-f", "lavfi", "-i", "sine=frequency=440:d=4",
                "-c:v", "ffv1", "-c:a", "pcm_s16le", str(path)
            ], check=True)
            gui = runpy.run_path(str(Path(__file__).resolve().parents[1] / "Video Trimmer.pyw"))
            root = tk.Tk()
            root.withdraw()
            errors = []
            root.report_callback_exception = lambda *a: errors.append("".join(traceback.format_exception(*a)))
            app = gui["App"](root)
            app.disk_space = lambda: None

            def wait(condition):
                deadline = time.monotonic() + 10
                while True:
                    root.update()
                    self.assertFalse(errors, errors)
                    if condition():
                        return
                    self.assertLess(time.monotonic(), deadline, app.tip["text"])
                    time.sleep(.01)

            def position():
                return media.timestamp(app.cut.get(), allow_zero=True)

            def space():
                key = SimpleNamespace(type=tk.EventType.KeyPress, state=8)  # Num Lock on
                self.assertEqual(app.play_key(key), "break")
                app.play_key(key)  # Key repeat should not toggle it again.
                app.release_space(key)

            try:
                with patch.object(playback, "Speaker") as speaker:
                    # Emulate an audio device consuming PCM at normal speed.
                    chunks = []
                    def write(data, stop):
                        chunks.append(any(data))
                        stop.wait(1 / playback.FPS)
                    speaker.return_value.write.side_effect = write
                    app.path.set(temp)
                    app.load()
                    wait(lambda: app.current and app.current.tracks)
                    video = app.current
                    app.set_time(1.25)
                    app.add()
                    space()
                    first = app.player
                    self.assertEqual(first.seconds, 1.25)
                    wait(lambda: position() > 1.4 and any(chunks))
                    self.assertGreater(app.image.get(90, 50)[2], 220)  # Blue after the seek.
                    app.mute_btn.invoke()
                    wait(lambda: not chunks[-1])
                    # Withdrawn widgets don't receive synthetic pointer events.
                    self.assertTrue(app.screen.bind("<Button-1>"))
                    app.toggle_play(SimpleNamespace(type=tk.EventType.ButtonPress))
                    self.assertIsNone(app.player)
                    paused = position()
                    wait(lambda: first.finished and not first.processes)
                    self.assertEqual(video.cut, 1.25)
                    app.play_btn.invoke()
                    self.assertEqual(app.player.seconds, paused)
                    wait(lambda: position() > paused)
                    app.add()
                    self.assertIsNone(app.player)
                    self.assertEqual(video.cut, position())
                    app.set_time(3.75)
                    space()
                    wait(lambda: app.player is None)
                    self.assertTrue(app.at_end)
                    space()
                    self.assertEqual(app.player.seconds, 0)
                    wait(lambda: position() > .08)
                    self.assertGreater(app.image.get(90, 50)[0], 220)
                    app.set_time(.5)
                    self.assertIsNone(app.player)
                    space()
                    last = app.player
                    app.view.selection_remove(str(id(video)))
                    wait(lambda: not app.current and not app.player and last.finished and not last.processes)
                    self.assertIsNone(app.image)
                    self.assertIn(video, app.drafts)
            finally:
                app.pause()
                # Cancel timers but let each widget unregister its own Tcl commands.
                for timer in root.tk.call("after", "info"):
                    root.tk.call("after", "cancel", timer)
                root.destroy()

    def test_invalid_source_stops(self):
        with TemporaryDirectory() as folder:
            player = playback.Playback(Path(folder) / "missing.mkv", 0, (160, 90), False)
            self.assertTrue(player.stop.wait(10))
            self.assertTrue(player.failed)
            self.assertFalse(player.frames)
            self.assertFalse(player.processes)

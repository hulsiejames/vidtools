"""Play synthetic footage through both tabs without using the PC's speakers."""

from contextlib import contextmanager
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
    @contextmanager
    def session(self):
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
                    hint = app.editor.play_hint if app.editor.video else app.play_hint
                    self.assertLess(time.monotonic(), deadline, hint["text"])
                    time.sleep(.01)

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
                    yield app, wait, chunks
            finally:
                app.editor.pause(refresh=False)
                app.pause(refresh=False)
                # Cancel timers but let each widget unregister its own Tcl commands.
                for timer in root.tk.call("after", "info"):
                    root.tk.call("after", "cancel", timer)
                root.destroy()

    def space(self, view):
        key = SimpleNamespace(type=tk.EventType.KeyPress, state=8)  # Num Lock on
        self.assertEqual(view.play_key(key), "break")
        view.play_key(key)  # Key repeat should not toggle it again.
        view.release_space(key)

    def test_seek_pause_resume_queue_and_switch(self):
        with self.session() as (app, wait, chunks):
            def position():
                return media.timestamp(app.cut.get(), allow_zero=True)

            video = app.current
            app.set_time(1.25)
            app.add()
            self.space(app)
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
            self.space(app)
            wait(lambda: app.player is None)
            self.assertTrue(app.at_end)
            self.space(app)
            self.assertEqual(app.player.seconds, 0)
            wait(lambda: position() > .08)
            self.assertGreater(app.image.get(90, 50)[0], 220)
            app.set_time(.5)
            self.assertIsNone(app.player)
            self.space(app)
            last = app.player
            app.view.selection_remove(str(id(video)))
            wait(lambda: not app.current and not app.player and last.finished and not last.processes)
            self.assertIsNone(app.image)
            self.assertIn(video, app.drafts)

    def test_editor_plays_source_without_changing_edits_or_queue(self):
        with self.session() as (app, wait, chunks):
            app.set_time(1.25)
            app.add()
            app.toggle_mute()
            app.open_editor()
            editor = app.editor
            editor.set_range(200, 700)
            editor.add()
            editor.edit()
            editor.set_range(250, 750)
            editor.cursor.set("00:00:01.375")
            clips = tuple(editor.clips)
            self.assertTrue(editor.line.canvas.bind("<KeyPress-space>"))
            self.assertTrue(editor.screen.bind("<Button-1>"))
            self.space(editor)
            first = editor.player
            self.assertEqual(first.seconds, 1.375)
            self.assertTrue(first.muted)
            wait(lambda: editor.position > 1500 and chunks)
            self.assertGreater(editor.image.get(90, 50)[2], 220)
            self.assertEqual(editor.bounds(), (250, 750))
            self.assertEqual(editor.project.editing, 0)
            self.assertFalse(any(chunks))
            editor.mute_btn.invoke()
            wait(lambda: any(chunks))
            self.assertFalse(app.muted)
            editor.mark(editor.start)
            start = editor.position
            wait(lambda: editor.position > start + 100)
            editor.mark(editor.end)
            editor.toggle_play(SimpleNamespace(type=tk.EventType.ButtonPress))
            paused = editor.position
            self.assertIsNone(editor.player)
            wait(lambda: first.finished and not first.processes)
            self.assertEqual(editor.position, paused)
            self.assertEqual(editor.bounds(), (start, paused))
            self.assertEqual(tuple(editor.clips), clips)
            editor.play_btn.invoke()
            self.assertEqual(editor.player.seconds, paused / 1000)
            wait(lambda: editor.position > paused)
            editor.seek(500)
            self.assertIsNone(editor.player)
            self.space(editor)
            wait(lambda: editor.position > 580)
            self.assertGreater(editor.image.get(90, 50)[0], 220)
            last = editor.player
            app.show_library()
            wait(lambda: last.finished and not last.processes)
            self.assertIsNone(editor.player)
            self.assertEqual(app.current.cut, 1.25)
            self.assertEqual(app.cut.get(), "00:00:01.250")
            app.open_editor()
            self.assertEqual(editor.bounds(), (start, paused))
            self.assertEqual(tuple(editor.clips), clips)
            editor.seek(3750)
            self.space(editor)
            wait(lambda: editor.at_end)
            self.assertIsNone(editor.player)
            self.space(editor)
            self.assertEqual(editor.player.seconds, 0)
            replay = editor.player
            editor.pause()
            wait(lambda: replay.finished and not replay.processes)

    def test_invalid_source_stops(self):
        with TemporaryDirectory() as folder:
            player = playback.Playback(Path(folder) / "missing.mkv", 0, (160, 90), False)
            self.assertTrue(player.stop.wait(10))
            self.assertTrue(player.failed)
            self.assertFalse(player.frames)
            self.assertFalse(player.processes)

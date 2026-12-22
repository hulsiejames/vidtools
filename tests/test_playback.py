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
                # On Windows, cancelling playback can return just before the
                # decoder releases the last open handle to the temporary video.
                deadline = time.monotonic() + 2
                while True:
                    try:
                        path.unlink(missing_ok=True)
                        break
                    except PermissionError as error:
                        if getattr(error, "winerror", None) != 32 or time.monotonic() >= deadline:
                            raise
                        time.sleep(.02)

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
            wait(lambda: app.player and position() > .54)
            self.assertEqual(app.player.seconds, .5)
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
            wait(lambda: editor.position > 580)
            self.assertEqual(editor.player.seconds, .5)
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

    def test_library_drag_steps_and_pause_during_seek(self):
        with self.session() as (app, wait, chunks):
            def position():
                return media.timestamp(app.cut.get(), allow_zero=True)

            def drag(x):
                with patch.object(app.timeline, "winfo_width", return_value=418):
                    app.scrub(SimpleNamespace(x=x+9))

            drag(15)
            app.finish_seek()
            self.assertFalse(app.playing)
            self.space(app)
            first = app.player
            wait(lambda: position() > .25)
            drag(40)
            drag(175)
            wait(lambda: first.finished and not first.processes)
            self.assertTrue(app.playing)
            self.assertIsNone(app.player)
            self.assertIsNone(app.resume_tick)
            self.assertAlmostEqual(position(), 1.75, delta=.01)
            app.finish_seek()
            wait(lambda: app.player and position() > 1.8)
            self.assertAlmostEqual(app.player.seconds, 1.75, delta=.01)
            app.steps[0].invoke()  # Back a minute, clamped to zero.
            app.nudge(1)
            app.nudge(1)
            wait(lambda: app.player and position() > 2.05)
            self.assertEqual(app.player.seconds, 2)
            app.nudge(-1)
            self.space(app)
            self.assertFalse(app.playing)
            self.assertIsNone(app.resume_tick)
            app.nudge(-1)
            self.assertFalse(app.playing)
            self.space(app)
            app.nudge(1)
            app.open_editor()
            self.assertIsNone(app.resume_tick)
            self.assertFalse(app.playing or app.editor.playing)

    def test_filmstrip_range_arrow_go_and_pending_tab_switch(self):
        with self.session() as (app, wait, chunks):
            app.open_editor()
            editor = app.editor
            line = editor.line
            line.width = 400
            self.space(editor)
            wait(lambda: editor.position > 80)
            line.press(SimpleNamespace(x=40, y=50))
            line.drag(SimpleNamespace(x=410, y=50))
            line.drag(SimpleNamespace(x=135, y=50))
            self.assertIsNone(editor.resume_tick)
            self.assertIsNone(editor.player)
            line.release(SimpleNamespace(x=135, y=50))
            wait(lambda: editor.player and editor.position > 1400)
            self.assertAlmostEqual(editor.player.seconds, 1.35, delta=.01)
            self.assertEqual(editor.bounds(), (400, 1350))
            editor.key(SimpleNamespace(widget=line.canvas, keysym="Right", state=0))
            target = editor.position
            wait(lambda: editor.player and editor.position > target)
            self.assertEqual(editor.player.seconds, target/1000)
            editor.edit_playhead(None)
            editor.cursor.set("00:00:00.500")
            editor.go()
            wait(lambda: editor.player and editor.position > 550)
            self.assertEqual(editor.player.seconds, .5)
            self.assertEqual(editor.bounds(), (400, 1350))
            self.space(editor)
            line.press(SimpleNamespace(x=45, y=50))
            line.release(SimpleNamespace(x=45, y=50))
            self.assertFalse(editor.playing)
            self.space(editor)
            editor.seek(editor.limit)
            self.assertFalse(editor.playing)
            self.assertEqual(editor.position, editor.limit)
            self.space(editor)
            editor.seek(1200)
            app.show_library()
            self.assertIsNone(editor.resume_tick)
            self.assertFalse(editor.playing or app.playing)

    def test_invalid_source_stops(self):
        with TemporaryDirectory() as folder:
            player = playback.Playback(Path(folder) / "missing.mkv", 0, (160, 90), False)
            self.assertTrue(player.stop.wait(10))
            self.assertTrue(player.failed)
            self.assertFalse(player.frames)
            self.assertFalse(player.processes)

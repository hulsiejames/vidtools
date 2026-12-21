"""Exercise the real library/editor boundaries without showing windows or dialogs."""

import os
from pathlib import Path
import runpy
import shutil
import subprocess
from tempfile import TemporaryDirectory
import threading
import time
import tkinter as tk
from tkinter import messagebox
import traceback
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from clip_export import TRANSITIONS
import trim_mkv as media


class EditorQueueTests(unittest.TestCase):
    def test_export_waits_for_trim_and_keeps_its_approved_snapshot(self):
        with TemporaryDirectory() as temp, patch.dict(os.environ, LOCALAPPDATA=temp):
            root = tk.Tk()
            root.withdraw()
            try:
                self.exercise(root, Path(temp))
            finally:
                # Cancel timers but let each widget unregister its own Tcl commands.
                for timer in root.tk.call("after", "info"):
                    root.tk.call("after", "cancel", timer)
                root.destroy()

    def exercise(self, root, folder):
        source = folder / "A.mkv"
        subprocess.run([media.tool("ffmpeg"), "-nostdin", "-v", "error", "-f", "lavfi", "-i",
                        "testsrc2=size=160x90:rate=25:d=4", "-c:v", "ffv1", str(source)], check=True)
        shutil.copyfile(source, folder / "B.mkv")
        gui = runpy.run_path(str(Path(__file__).resolve().parents[1] / "Video Trimmer.pyw"))
        app = gui["App"](root)
        app.disk_space = lambda: None
        errors = []
        root.report_callback_exception = lambda *args: errors.append("".join(traceback.format_exception(*args)))

        def wait(condition):
            deadline = time.monotonic() + 15
            while True:
                root.update()
                self.assertFalse(errors, errors)
                if condition():
                    return
                self.assertLess(time.monotonic(), deadline, "Timed out processing the queue")
                time.sleep(.01)

        def select(video):
            app.view.selection_set(str(id(video)))
            app.selection()

        gate = threading.Event()
        started = threading.Event()
        original = media.trim

        def pause_trim(*args, **kwargs):
            started.set()
            gate.wait(10)
            return original(*args, **kwargs)

        with patch.object(messagebox, "showerror", lambda *a, **kw: errors.append(str(a))), \
                patch.object(media, "trim", pause_trim):
            try:
                app.path.set(str(folder))
                app.load()
                wait(lambda: len(app.videos) == 2 and not app.pending_read)
                a, b = app.videos
                select(a)
                a.cut = 2
                app.waiting[a] = False
                app.dispatch()
                wait(started.is_set)
                select(b)
                app.open_editor()
                ed = app.editor
                self.assertIs(ed.video, b)
                def press(key, modifiers=0):
                    return ed.key(SimpleNamespace(widget=ed.line.canvas, keysym=key, state=0x40008 | modifiers))

                self.assertIsNone(press("Right", 4))  # Ctrl
                self.assertEqual(ed.position, 0)
                press("i")
                press("Right")
                press("Left", 1)  # Shift
                press("Left", 1)
                press("o")
                press("a")
                self.assertEqual((ed.clips[0].start, ed.clips[0].end), (0, 800))
                ed.set_range(2000, 3000)
                ed.add()
                ed.move(-1)
                ed.edit()
                ed.set_range(2000, 3200)
                ed.add()
                self.assertTrue(ed.has_unsaved())
                dest = folder / "joined.mp4"
                with patch.object(gui["filedialog"], "asksaveasfilename", return_value=str(dest)):
                    ed.export()
                    self.assertTrue(app.reserved(dest))
                    self.assertIs(app.active, a)
                    self.assertTrue(app.locked(b))
                    self.assertFalse(app.stop.is_set())
                    ed.export()  # Unqueue only the export.
                    self.assertFalse(app.reserved(dest))
                    self.assertIs(app.active, a)
                    ed.export()
                self.assertFalse(dest.exists())
                ed.transition.set(TRANSITIONS[0])
                ed.set_range(3300, 3900)
                ed.add()  # Does not change the already approved export.
                app.show_library()
                app.open_editor()
                self.assertEqual(len(ed.clips), 3)
                self.assertEqual(ed.clips[0].start, 2000)
                self.assertEqual(ed.transition.get(), TRANSITIONS[0])
                gate.set()
                wait(lambda: not app.busy and not app.waiting)
                self.assertTrue(a.copy.is_file())
                self.assertEqual(app.completed, 2)
                self.assertAlmostEqual(media.inspect_video(dest)[0], 4, delta=.08)
                self.assertTrue(ed.has_unsaved())
                self.assertFalse(app.locked(b))
                self.assertIn(dest, [v.path for v in app.videos])
                app.show_library()
                select(a)
                app.open_editor()
                self.assertEqual(ed.clips, [])
            finally:
                gate.set()

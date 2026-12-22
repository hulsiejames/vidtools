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

from clip_export import Clip, Export, SEPARATE, TRANSITIONS
from export_history import ExportHistory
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
                saved, = ExportHistory().records()
                self.assertEqual(saved["status"], "Exported")
                self.assertEqual(saved["source"], str(b.path))
                self.assertEqual(saved["transition"], TRANSITIONS[1])
                self.assertEqual(saved["in_out"], [["00:00:02.000", "00:00:03.200"],
                                                   ["00:00:00.000", "00:00:00.800"]])
                dialog = app.show_export_log()
                with patch.object(messagebox, "askyesno", return_value=False) as confirm:
                    dialog.restore.invoke()
                    confirm.assert_called_once()
                self.assertEqual(len(ed.clips), 3)
                dialog.destroy()
                app.show_library()
                select(a)
                app.open_editor()
                self.assertEqual(ed.clips, [])
                plan = Export((Clip(77, 775), Clip(2101, 3204)), TRANSITIONS[2], folder / "failed.mp4")
                run = media.run_copy

                def fail_join(command, *args):
                    if "concat" in command:
                        raise RuntimeError("Non-monotonic DTS")
                    run(command, *args)

                with patch.object(media, "run_copy", fail_join), patch.object(messagebox, "showerror") as alert:
                    app.queue_export(a, plan)
                    wait(lambda: not app.busy)
                    self.assertIn("Export log", alert.call_args.args[1])
                self.assertFalse(plan.destination.exists())
                app.show_library()
                ed.projects.clear()
                app.history = ExportHistory()
                app.filter.set("no matching video")
                dialog = app.show_export_log()
                dialog.find.set("B.mkv")
                self.assertEqual(dialog.selected()["status"], "Exported")
                dialog.find.set("FAILED")
                self.assertEqual(len(dialog.view.get_children()), 1)
                details = dialog.detail.get("1.0", "end")
                for value in ("A.mkv", "00:00:02.101", "Joining clips", "Non-monotonic DTS"):
                    self.assertIn(value, details)
                dialog.restore.invoke()
                self.assertIs(ed.video, a)
                self.assertEqual(tuple(ed.clips), plan.clips)
                self.assertEqual(ed.position, 77)
                self.assertEqual(ed.transition.get(), plan.transition)
                self.assertFalse(app.busy or app.waiting or plan.destination.exists())
                self.export_separate(app, gui, folder, wait)
            finally:
                gate.set()

    def export_separate(self, app, gui, folder, wait):
        ed = app.editor
        app.subdirs.set(True)
        existing = folder / "A clips"
        existing.mkdir()
        target = folder / "A clips (2)"
        ed.combo.current(ed.combo["values"].index(SEPARATE))
        self.assertIn("00:00:01.801", ed.total["text"])
        with patch.object(gui["filedialog"], "askdirectory", return_value=""):
            ed.export_btn.invoke()
            self.assertFalse(app.busy)
        with patch.object(gui["filedialog"], "askdirectory", return_value=str(folder)):
            ed.export_btn.invoke()
            self.assertTrue(app.reserved(target))
            ed.transition.set(TRANSITIONS[1])
            wait(lambda: not app.busy)
        self.assertFalse(list(existing.iterdir()))
        self.assertFalse(app.reserved(target))
        outputs = sorted(target.iterdir())
        self.assertEqual(len(outputs), 2)
        self.assertTrue(all(path in [v.path for v in app.videos] for path in outputs))
        self.assertTrue(ed.has_unsaved())
        app.show_library()
        ed.projects.clear()
        dialog = app.show_export_log()
        self.assertEqual(dialog.selected()["status"], "Exported")
        self.assertEqual(dialog.selected()["destination"], str(target))
        dialog.restore.invoke()
        self.assertEqual(ed.transition.get(), SEPARATE)
        self.assertIn("00:00:01.801", ed.total["text"])

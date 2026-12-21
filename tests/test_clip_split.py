"""Exercise the clip editor divider with a pending edit and no visible window."""

from pathlib import Path
import tkinter as tk
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from clip_editor import ClipEditor
from video_jobs import Video


class ClipSplitTests(unittest.TestCase):
    def test_drag_limits_and_pending_edit(self):
        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        app = SimpleNamespace(root=root, cut=tk.StringVar(value="0"),
                              show_library=lambda: None, export_for=lambda video: None)
        with patch("clip_editor.FrameLoader"), patch("clip_timeline.FrameLoader"):
            editor = ClipEditor(app)
        path = Path(__file__)
        editor.open(Video(path, path.stat(), duration=60, tracks={("video", "h264"): 1}))
        split = editor.split

        def layout(width):
            editor.page.place(x=0, y=0, width=width, height=618)
            root.update_idletasks()
            split.arrange()
            root.update_idletasks()
            return split.left.winfo_width(), split.right.winfo_width()

        self.assertEqual(layout(1010), (477, 477))
        editor.set_range(1000, 6000)
        editor.add()
        editor.edit()
        editor.set_range(1250, 5700)
        editor.seek(3250)
        editor.line.zoom(2)

        def state():
            return (editor.position, editor.bounds(), editor.selected(), editor.project.editing,
                    tuple(editor.clips), editor.total["text"], editor.line.low, editor.line.span,
                    editor.line.canvas.winfo_width())

        before = state()
        split.press(SimpleNamespace(x=6))
        split.drag(SimpleNamespace(x_root=split.winfo_rootx()+1500))
        self.assertEqual(layout(1010), (636, 318))
        self.assertEqual(editor.add_btn.grid_info()["rowspan"], 2)
        self.assertEqual(state(), before)
        split.drag(SimpleNamespace(x_root=split.winfo_rootx()-400))
        self.assertEqual(layout(1010), (318, 636))
        self.assertEqual(editor.add_btn.grid_info()["rowspan"], 1)
        self.assertEqual(state(), before)
        self.assertEqual(layout(1920), (622, 1242))
        self.assertEqual(split.move(800), "break")
        self.assertEqual(layout(1920), (1064, 800))
        self.assertEqual(layout(1220), (664, 500))
        self.assertEqual(layout(1920), (1064, 800))
        split.reset(None)
        self.assertEqual(layout(1920), (932, 932))
        editor.hide()

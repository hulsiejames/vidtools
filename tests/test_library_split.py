"""Check divider behaviour without displaying a window."""

import tkinter as tk
from types import SimpleNamespace
import unittest

from video_ui import LibrarySplit


class LibrarySplitTests(unittest.TestCase):
    def test_drag_limits_restore_and_reset(self):
        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        split = LibrarySplit(root)

        def layout(width):
            split.place(x=0, y=0, width=width, height=700)
            root.update_idletasks()
            split.arrange()  # A withdrawn window gets no Configure events.
            root.update_idletasks()
            return split.left.winfo_width(), split.right.winfo_width()

        original = layout(1880)
        split.press(SimpleNamespace(x=6))
        split.drag(SimpleNamespace(x_root=split.winfo_rootx() + 906))
        dragged = layout(1880)
        self.assertEqual(dragged, (900, 964))
        self.assertEqual(layout(970), (548, 406))
        self.assertEqual(layout(1880), dragged)
        split.move(5000)
        self.assertEqual(layout(1880)[0], split.MIN_LIST)
        split.move(-1)
        self.assertEqual(layout(1880)[1], split.MIN_EDITOR)
        split.reset(None)
        self.assertEqual(layout(1880), original)

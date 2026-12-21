"""Shared colours and controls for the library and clip editor."""

import tkinter as tk


BG, WHITE, INK, MUTED = "#f1f5f8", "#ffffff", "#14253b", "#52657a"
LINE, SOFT, TEAL, DARK = "#d9e2ea", "#eaf0f5", "#007968", "#005f53"
MINT, RED, PALE = "#73ebc4", "#af353f", "#dbf5ee"


def font(px=14, bold=False):
    return ("Segoe UI Semibold" if bold else "Segoe UI", -px)


def label(parent, text="", px=14, color=INK, bold=False, **kw):
    return tk.Label(parent, text=text, font=font(px, bold), fg=color, bg=parent["bg"],
                    anchor="w", bd=0, padx=0, pady=0, **kw)


def button(parent, title, action, kind="light", padx=14, pady=8):
    normal, hover, text = {
        "teal": (TEAL, DARK, WHITE), "light": (SOFT, "#deeaef", INK),
        "navy": (INK, "#283b55", WHITE), "red": (RED, "#952c37", WHITE),
    }[kind]
    b = tk.Button(parent, text=title, command=action, font=font(14, True), relief="flat",
                  borderwidth=0, highlightthickness=0, padx=padx, pady=pady, cursor="hand2",
                  bg=normal, fg=text, activebackground=hover, activeforeground=text,
                  disabledforeground="#97abba" if kind == "light" else "#bad6d3")
    b.bind("<Enter>", lambda e: b.configure(bg=hover) if b["state"] == "normal" else None)
    b.bind("<Leave>", lambda e: b.configure(bg=normal) if b["state"] == "normal" else None)
    return b


def panel(parent, bg=WHITE, **kw):
    return tk.Frame(parent, bg=bg, highlightthickness=1, highlightbackground=LINE, **kw)


class SplitView(tk.Frame):
    """Resize two panels without losing the chosen proportion on window resize."""
    GAP = 16
    DEFAULT = .5

    def __init__(self, parent):
        super().__init__(parent, bg=BG)
        self.share = self.DEFAULT
        self.offset = self.GAP // 2
        self.left, self.right = panel(self), panel(self)
        self.grip = tk.Canvas(self, bg=BG, highlightthickness=0, cursor="sb_h_double_arrow",
                              takefocus=True)
        self.grip.bind("<Button-1>", self.press)
        self.grip.bind("<B1-Motion>", self.drag)
        self.grip.bind("<Double-1>", self.reset)
        self.grip.bind("<Home>", self.reset)
        self.grip.bind("<Left>", lambda e: self.move(self.right.winfo_width() + 24))
        self.grip.bind("<Right>", lambda e: self.move(self.right.winfo_width() - 24))
        for event in ("<Enter>", "<Leave>", "<FocusIn>", "<FocusOut>", "<Configure>"):
            self.grip.bind(event, self.draw)
        self.bind("<Configure>", self.arrange)

    def draw(self, event):
        g = self.grip
        x, y = self.GAP // 2, g.winfo_height() // 2
        active = g.focus_get() == g or event.type == tk.EventType.Enter
        g.delete("all")
        g.create_line(x, y-24, x, y+24, fill=TEAL if active else "#99adbf",
                      width=4, capstyle="round")

    def arrange(self, event=None, *, requested=None):
        width = self.winfo_width() - self.GAP
        if width < 3:
            return
        minimum, maximum = self.limits(width)
        target = round(width * self.share) if requested is None else requested
        right = max(minimum, min(target, maximum))
        if requested is not None:
            self.share = right / width
        left = max(1, width - right)
        self.left.place(x=0, width=left, relheight=1)
        self.grip.place(x=left, width=self.GAP, relheight=1)
        self.right.place(x=left + self.GAP, width=right, relheight=1)

    def press(self, event):
        self.offset = event.x
        self.grip.focus_set()

    def drag(self, event):
        left = event.x_root - self.winfo_rootx() - self.offset
        self.move(self.winfo_width() - self.GAP - left)

    def move(self, right):
        self.arrange(requested=right)
        return "break"  # Divider arrow keys must not also seek in the editor.

    def reset(self, event):
        self.offset = self.GAP // 2
        self.share = self.DEFAULT
        self.arrange()
        return "break"


class LibrarySplit(SplitView):
    MIN_LIST, MIN_EDITOR = 548, 406
    DEFAULT = .35

    def limits(self, width):
        return self.MIN_EDITOR, width - self.MIN_LIST


class ClipSplit(SplitView):
    def limits(self, width):
        # Round the smaller pane up so neither pane can exceed two thirds.
        third = (width + 2) // 3
        return third, width - third


def field(parent, variable, mono=False):
    return tk.Entry(parent, textvariable=variable, bg=WHITE, fg=INK, insertbackground=TEAL,
                    relief="flat", highlightbackground="#bccbd6", highlightcolor=TEAL,
                    selectbackground=TEAL, selectforeground=WHITE, highlightthickness=1,
                    font=("Consolas", -19) if mono else font(), width=12, bd=6)


def middle(text, count):
    if len(text) <= count:
        return text
    return text[:count // 2] + "…" + text[-(count // 2 - 1):]

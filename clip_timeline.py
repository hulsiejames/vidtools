"""Zoomable, sampled timeline. Frame decoding never runs on Tk's thread."""

import queue
import threading
import tkinter as tk
from tkinter import ttk

from trim_mkv import clock
from video_jobs import preview_frame
from video_ui import DARK, INK, MUTED, TEAL, WHITE, button, font, label, panel


AMBER = "#ffb74d"
TRACK = "#1f3349"


class FrameLoader:
    """One worker per view. New requests supersede any outstanding batch."""
    def __init__(self, parent, receive):
        self.parent, self.receive = parent, receive
        self.requests, self.results = queue.Queue(), queue.SimpleQueue()
        self.token = 0
        self.timer = None
        threading.Thread(target=self._worker, daemon=True).start()
        self._drain()

    def cancel(self):
        self.token += 1
        if self.timer:
            self.parent.after_cancel(self.timer)
            self.timer = None

    def request(self, delay, path, frames):
        self.cancel()
        batch = self.token, path, frames
        self.timer = self.parent.after(delay, lambda: self.requests.put(batch))

    def _worker(self):
        while True:
            token, path, frames = self.requests.get()
            for index, ms, w, h in frames:
                if self.token != token:
                    break
                data = preview_frame(path, ms / 1000, w, h, lead=0)
                if token == self.token:
                    self.results.put((token, index, data))

    def _drain(self):
        while True:
            try:
                token, index, data = self.results.get_nowait()
            except queue.Empty:
                break
            if self.token == token:
                image = None
                if data:
                    try:
                        image = tk.PhotoImage(master=self.parent, data=data, format="PPM")
                    except tk.TclError:
                        pass
                self.receive(index, image)
        self.parent.after(55, self._drain)


class Timeline:
    HINT = "Click to seek   ·   Drag to select a range   ·   Scroll to zoom   ·   Space to play"

    def __init__(self, parent, editor):
        self.editor = editor
        self.frame = panel(parent)
        row = tk.Frame(self.frame, bg=WHITE)
        row.pack(fill="x", padx=12, pady=6)
        label(row, "Timeline", 16, INK, True).pack(side="left")
        self.hint = label(row, self.HINT, 13)
        self.hint.pack(side="left", padx=15)
        button(row, "Fit", self.fit, padx=11, pady=3).pack(side="right", padx=(6, 0))
        button(row, "+", lambda: self.zoom(2), padx=11, pady=3).pack(side="right")
        self.scale = label(row, "1×", 13, TEAL, True, width=7)
        self.scale.configure(anchor="center")
        self.scale.pack(side="right")
        button(row, "−", lambda: self.zoom(.5), padx=11, pady=3).pack(side="right")
        self.hover = label(row, "", 13, DARK, True)
        self.hover.pack(side="right", padx=12)
        self.canvas = tk.Canvas(self.frame, bg=INK, height=124, highlightthickness=0,
                                cursor="crosshair", takefocus=True)
        self.canvas.pack(fill="x")
        self.scroll = ttk.Scrollbar(self.frame, orient="horizontal", command=self.pan)
        self.scroll.pack(fill="x")
        self.canvas.bind("<Configure>", lambda e: self.resample())
        self.canvas.bind("<Button-1>", self.press)
        self.canvas.bind("<B1-Motion>", self.drag)
        self.canvas.bind("<ButtonRelease-1>", self.release)
        self.canvas.bind("<MouseWheel>", lambda e: self.zoom(2 if e.delta > 0 else .5, e.x))
        self.canvas.bind("<Motion>", lambda e: self.hover.config(text=clock(self.at(e.x)/1000)))
        self.canvas.bind("<Leave>", lambda e: self.hover.config(text=""))
        self.frames = FrameLoader(self.frame, self.got_frame)
        self.thumbs = {}
        self.width = self.span = self.limit = 1
        self.low = 0
        self.origin = None
        self.handle = None
        self.path = None

    def open(self, path, limit):
        self.path, self.limit = path, limit
        self.fit()

    def hide(self):
        self.frames.cancel()
        self.path = self.origin = self.handle = None
        self.thumbs.clear()
        self.canvas.delete("all")

    def fit(self):
        self.span, self.low = self.limit, 0
        self.resample()

    def at(self, x):
        return self.low + round(self.span * max(0, min(1, x / self.width)))

    def x(self, ms):
        return round((ms - self.low) / self.span * self.width)

    def zoom(self, factor, x=None):
        if x is None:
            x = self.x(self.editor.position)
            if not 0 <= x <= self.width:
                x = self.width / 2
        pivot = self.at(x)
        self.span = min(self.limit, max(1000, round(self.span / factor)))
        self.move(pivot - x * self.span / self.width)

    def move(self, low):
        self.low = max(0, min(self.limit-self.span, round(low)))
        self.resample()

    def pan(self, what, amount, units=None):
        if what == "moveto":
            self.move(float(amount) * self.limit)
        else:
            self.move(self.low + int(amount) * self.span * (.9 if units == "pages" else .1))

    def reveal(self, ms):
        if not self.low <= ms <= self.low + self.span:
            self.move(ms-self.span/2)
        # Keep the filmstrip, range handles and clip bars intact during playback.
        x = self.x(ms)
        self.canvas.coords("playhead", x, 21, x, 123)
        self.canvas.coords("pointer", x-6, 18, x+6, 18, x, 28)

    def press(self, event):
        self.canvas.focus_set()
        if event.y >= 97:
            for i, clip in reversed(list(enumerate(self.editor.clips))):
                start, end = self.x(clip.start), self.x(clip.end)
                if start <= event.x <= max(start+3, end):
                    self.editor.view.selection_set(str(i))
                    self.editor.view.see(str(i))
                    self.editor.seek(clip.start)
                    return
        self.origin = event.x
        self.handle = None
        for value, ms in zip((self.editor.start, self.editor.end), self.editor.bounds()):
            if ms is not None and abs(self.x(ms)-event.x) <= 6:
                self.handle = value
                break
        self.editor.seek(self.at(event.x), hold=True)

    def drag(self, event):
        if self.origin is None:
            return
        value = self.at(event.x)
        if self.handle:
            self.handle.set(clock(value/1000))
        elif abs(event.x-self.origin) >= 4:
            self.editor.set_range(*sorted((self.at(self.origin), value)))
        self.editor.seek(value, hold=True)

    def release(self, event):
        if self.origin is not None and abs(event.x-self.origin) >= 4:
            self.drag(event)
        self.origin = self.handle = None
        self.editor.finish_seek()

    def resample(self):
        if self.path is None or self.canvas.winfo_width() < 10:
            return
        self.width = self.canvas.winfo_width() - 1
        self.scale.config(text=f"{self.limit/self.span:.1f}×".replace(".0×", "×"))
        self.scroll.set(self.low/self.limit, (self.low+self.span)/self.limit)
        c = self.canvas
        c.delete("all")
        self.thumbs.clear()
        count = max(5, min(32, round(self.width/128)))
        requests = []
        for i in range(count):
            x, right = round(i*self.width/count), round((i+1)*self.width/count)
            c.create_rectangle(x, 25, right-1, 96, fill=TRACK, outline=INK)
            c.create_text((x+right)/2, 60, text="···", fill="#8da7b9", tags=f"slot{i}")
            ms = min(self.at((x+right)/2), max(0, self.limit-100))
            requests.append((i, ms, right-x-1, 72))
        self.slot_count = count
        self.frames.request(140, self.path, requests)
        # Even spacing makes the same pixel map to the same time across all rows.
        ticks = max(3, self.width // 168)
        for i in range(ticks + 1):
            x = round(i*self.width/ticks)
            position = self.at(x)
            stamp = clock(position/1000)
            if self.span >= 1000*ticks*4:
                stamp = stamp.split(".")[0]
            edge = 7 if not i else -7 if i == ticks else 0
            c.create_text(x+edge, 11, anchor="w" if not i else "e" if i == ticks else "center",
                          text=stamp, font=("Consolas", -12), fill="#e5eff7")
            c.create_line(x, 19, x, 24, fill="#9ab0c5")
        self.draw()

    def got_frame(self, index, image):
        self.canvas.delete(f"slot{index}")
        x = round(index*self.width/self.slot_count)
        if image:
            self.thumbs[index] = image
            self.canvas.create_image(x, 25, anchor="nw", image=image)
            self.canvas.tag_raise("overlay")
        else:
            self.canvas.create_text(x+self.width/self.slot_count/2, 60, text="—", fill="white")

    def draw(self):
        if self.path is None:
            return
        c = self.canvas
        c.delete("overlay")
        c.create_rectangle(0, 97, self.width+1, 124, fill=TRACK, outline="", tags="overlay")
        for i, clip in enumerate(self.editor.clips):
            left, right = self.x(clip.start), self.x(clip.end)
            if right < 0 or left > self.width:
                continue
            left, right = max(0, left), min(self.width, right)
            color = "#97ecd3" if self.editor.selected() == i else "#37b59f"
            c.create_rectangle(left, 101, max(left+3, right), 120, fill=color, outline=INK, tags="overlay")
            if right-left >= 24:
                c.create_text((left+right)/2, 110, text=str(i+1), fill=INK,
                              font=font(12, True), tags="overlay")
        a, b = self.editor.bounds()
        if a is not None and b is not None and a < b:
            c.create_rectangle(self.x(a), 26, self.x(b), 95, width=3, outline="#67f5d3", tags="overlay")
        for ms in (a, b):
            if ms is not None:
                x = self.x(ms)
                c.create_line(x, 25, x, 97, fill="#67f5d3", width=3, tags="overlay")
                c.create_rectangle(x-5, 51, x+5, 72, fill="#67f5d3", outline=INK, tags="overlay")
        x = self.x(self.editor.position)
        c.create_line(x, 21, x, 123, width=3, fill=AMBER, tags=("overlay", "playhead"))
        c.create_polygon(x-6, 18, x+6, 18, x, 28, fill=AMBER, tags=("overlay", "pointer"))

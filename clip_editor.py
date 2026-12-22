"""The clip workspace for a single selected recording."""

from dataclasses import dataclass, field as factory
import os
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

import trim_mkv as media
from clip_export import Clip, Export, EXPORT_MODES, SEPARATE, TRANSITIONS
from clip_timeline import FrameLoader, Timeline
from video_preview import PlaybackView
from video_ui import BG, INK, MUTED, RED, TEAL, WHITE, ClipSplit, button, field, font, label, middle, panel


def stamp(ms):
    return media.clock(ms/1000)


def parse(text):
    try:
        return round(media.timestamp(text, allow_zero=True)*1000)
    except (ValueError, OverflowError):
        return None


@dataclass
class Project:
    clips: list = factory(default_factory=list)
    transition: str = TRANSITIONS[1]
    position: int = 0
    start: str = ""
    end: str = ""
    editing: int | None = None
    result: str = ""
    exported: tuple | None = None


class ClipEditor(PlaybackView):
    def __init__(self, app, mute_state=None):
        super().__init__(app.root, mute_state)
        self.app = app
        self.page = tk.Frame(app.root, bg=BG)
        self.image = None
        self.projects = {}
        self.video = None
        self.project = Project()
        self.limit = 1
        self.position = 0
        self.cursor = tk.StringVar()
        self.start = tk.StringVar()
        self.end = tk.StringVar()
        self.transition = tk.StringVar()
        self._layout()
        self.preview = FrameLoader(self.page, self._show_image)
        for value in (self.start, self.end):
            value.trace_add("write", lambda *_: self.line.draw())
        self.transition.trace_add("write", lambda *_: self.refresh())
        app.root.bind("<KeyPress>", self.key, add="+")

    @property
    def clips(self):
        return self.project.clips

    def has_unsaved(self):
        for project in self.projects.values():
            if project.clips and (tuple(project.clips), project.transition) != project.exported:
                return True
            a, b = ((self.start.get(), self.end.get()) if self.video and self.project is project
                    else (project.start, project.end))
            if a or b:
                if project.editing is None:
                    return True
                clip = project.clips[project.editing]
                if (parse(a), parse(b)) != (clip.start, clip.end):
                    return True
        return False

    def _layout(self):
        head = tk.Frame(self.page, bg=BG)
        head.pack(fill="x", padx=20, pady=(9, 8))
        button(head, "‹  Videos", self.app.show_library, padx=11, pady=4).pack(side="left")
        playback = tk.Frame(head, bg=BG)
        playback.pack(side="left", padx=(8, 0))
        self.playback_buttons(playback)
        self.duration = label(head, "", 14, MUTED, True)
        self.duration.pack(side="right")
        self.title = label(head, "", 18, INK, True)
        self.title.pack(side="left", padx=14, fill="x", expand=True)

        bottom = panel(self.page)
        bottom.pack(fill="x", side="bottom")
        self.export_btn = button(bottom, "Export MP4…", self.export, "teal", 20, 10)
        self.export_btn.pack(side="right", padx=(12, 20), pady=10)
        self.export_btn.unbind("<Enter>")
        self.export_btn.unbind("<Leave>")
        label(bottom, "Export mode", 14, INK, True).pack(side="left", padx=(20, 9))
        self.combo = ttk.Combobox(bottom, textvariable=self.transition, state="readonly",
                                  values=EXPORT_MODES, font=font(), width=16)
        self.combo.pack(side="left", ipady=4)
        self.total = label(bottom, "", 15, TEAL, True)
        self.total.pack(side="left", padx=16)
        report = tk.Frame(bottom, bg=WHITE)
        report.pack(side="left", fill="x", expand=True)
        self.status = label(report, "", 13, MUTED)
        self.status.pack(fill="x")
        self.progress = ttk.Progressbar(report, maximum=100)

        self.line = Timeline(self.page, self)
        self.line.frame.pack(side="bottom", fill="x", padx=20, pady=(10, 12))
        self.split = ClipSplit(self.page)
        self.split.pack(fill="both", expand=True, padx=20)
        preview, side = self.split.left, self.split.right
        tools = tk.Frame(preview, bg=WHITE)
        tools.pack(fill="x", side="bottom", padx=10, pady=8)
        steps = []
        for title, ms in [("−10s", -10000), ("−1s", -1000), ("+1s", 1000), ("+10s", 10000)]:
            step = button(tools, title, lambda d=ms: self.seek(self.position+d), padx=8, pady=5)
            step.pack(side="left", padx=(0, 4))
            steps.append(step)
        go = button(tools, "Go", self.go, padx=10, pady=5)
        go.pack(side="right", padx=(5, 0))
        self.playhead = self.time_field(tools, self.cursor)
        self.playhead.pack(side="right")
        self.playhead.bind("<Return>", self.go)
        self.playhead.bind("<Button-1>", self.edit_playhead)
        self.playhead.bind("<KeyPress>", self.edit_playhead)

        compact_steps = False

        def fit_transport(event):
            nonlocal compact_steps
            compact = event.width < 390
            if compact == compact_steps:
                return
            compact_steps = compact
            tools.pack_configure(padx=5 if compact else 10)
            for step in steps:
                step.configure(padx=2 if compact else 8)
            go.configure(padx=3 if compact else 10)

        preview.bind("<Configure>", fit_transport)
        self.screen = tk.Canvas(preview, bg=INK, highlightthickness=0, width=1, height=1)
        self.screen.pack(fill="both", expand=True)
        self.screen.bind("<Configure>", self.resize_preview)
        side.columnconfigure(0, weight=1)
        side.rowconfigure(3, weight=1)
        self.heading = label(side, "Select a range", 16, INK, True)
        self.heading.grid(row=0, column=0, sticky="w", padx=12, pady=(8, 4))
        self.escape = button(side, "Clear range", self.reset, padx=8, pady=2)
        self.escape.grid(row=0, column=0, sticky="e", padx=12)
        marks = tk.Frame(side, bg=WHITE)
        marks.grid(row=1, column=0, sticky="ew", padx=12)
        fields = []
        for i, (name, value) in enumerate([("Set in", self.start), ("Set out", self.end)]):
            mark = button(marks, name, lambda v=value: self.mark(v), padx=8, pady=5)
            mark.grid(row=0, column=i*2, sticky="ew")
            entry = self.time_field(marks, value)
            entry.grid(row=0, column=i*2+1, padx=(4, 7), sticky="ew")
            marks.columnconfigure(i*2+1, weight=1)
            entry.bind("<Return>", lambda e, v=value: self.go(e, v))
            fields.append((mark, entry))
        self.add_btn = button(marks, "Add clip", self.add, "teal", 10, 5)
        self.add_btn.grid(row=0, column=4)
        self.tip = label(side, "", 13, MUTED, justify="left")
        self.tip.grid(row=2, column=0, sticky="ew", padx=12, pady=6)

        box = tk.Frame(side, bg=WHITE)
        box.grid(row=3, column=0, sticky="nsew", padx=12)
        columns = ("#", "In", "Out", "Length")
        self.view = ttk.Treeview(box, show="headings", columns=columns, selectmode="browse", height=3)
        ttk.Style(side).configure("CompactClips.Treeview", font=font(12))
        for n, col in enumerate(columns):
            self.view.heading(col, text=col)
            self.view.column(col, width=39 if not n else 111, minwidth=30, anchor="center", stretch=bool(n))
        scroll = ttk.Scrollbar(box, orient="vertical", command=self.view.yview)
        self.view.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.view.pack(side="left", expand=True, fill="both")
        self.view.tag_configure("alt", background="#f5f8fb")
        self.view.bind("<<TreeviewSelect>>", self.row_change)
        self.view.bind("<Double-1>", lambda e: self.edit() if self.view.identify_row(e.y) else None)
        self.view.bind("<Delete>", lambda e: self.remove())
        self.empty = tk.Label(self.view, text="Add a clip to start your sequence", font=font(), fg=MUTED, bg=WHITE)
        row = tk.Frame(side, bg=WHITE)
        row.grid(row=4, column=0, sticky="ew", padx=12, pady=8)
        self.actions = []
        for name, action in [("Edit", self.edit), ("↑  Up", lambda: self.move(-1)),
                             ("↓  Down", lambda: self.move(1)), ("Remove", self.remove)]:
            control = button(row, name, action, padx=10, pady=5)
            control.pack(side="left", padx=(0, 6))
            self.actions.append(control)
        self.count = label(row, "", 13, MUTED, True)
        self.count.pack(side="right")

        clip_layout = (False, False)

        def fit_clips(event):
            nonlocal clip_layout
            self.tip.configure(wraplength=max(290, event.width - 26))
            stacked, compact = event.width < 476, event.width < 380
            if clip_layout == (stacked, compact):
                return
            clip_layout = (stacked, compact)
            # Keep both timestamps readable even at one third of the smallest window.
            for i, (mark, entry) in enumerate(fields):
                row, col = (i, 0) if stacked else (0, i*2)
                gap = (4 if row else 0, 0)
                mark.grid_configure(row=row, column=col, pady=gap)
                entry.grid_configure(row=row, column=col+1, pady=gap)
            marks.columnconfigure(3, weight=0 if stacked else 1)
            self.add_btn.grid_configure(column=2 if stacked else 4, rowspan=2 if stacked else 1)
            for control in self.actions:
                control.configure(padx=3 if compact else 10)
            self.view.configure(style="CompactClips.Treeview" if compact else "Treeview")
            self.view.column("#1", width=30 if compact else 39)

        side.bind("<Configure>", fit_clips)
        self.bind_playback(self.line.canvas, self.line.hint, self.playhead, self.view, self.split.grip)

    def time_field(self, parent, variable):
        entry = field(parent, variable)
        entry.configure(width=12, font=("Consolas", -15), justify="center")
        entry.bind("<FocusIn>", lambda e: entry.selection_range(0, "end"))
        return entry

    def open(self, v):
        self.video = v
        self.enable_playback(v)
        self.limit = round(v.duration*1000)
        key = media.fingerprint(v.before)
        initial = min(self.limit, parse(self.app.cut.get()) or 0)
        self.project = self.projects.setdefault(key, Project(position=initial))
        self.page.pack(fill="both", expand=True)
        self.title.config(text=middle(v.path.name, 75))
        self.duration.config(text=f"Source   {stamp(self.limit)}")
        self.start.set(self.project.start)
        self.end.set(self.project.end)
        self.position = self.project.position
        self.transition.set(self.project.transition)
        self.line.open(v.path, self.limit)
        self.redraw(self.project.editing)
        self.seek(self.position)
        self.line.canvas.focus_set()

    def hide(self):
        if self.video is None:
            return
        self.pause(refresh=False)
        self.project.position = self.position
        self.project.transition = self.transition.get()
        self.project.start, self.project.end = self.start.get(), self.end.get()
        self.preview.cancel()
        self.line.hide()
        self.screen.delete("all")
        self.image = self.video = None
        self.page.pack_forget()

    def key(self, event):
        if not self.video or isinstance(event.widget, (tk.Entry, ttk.Combobox)):
            return
        # Tk on Windows reports Num Lock as Mod1 (0x08). Only ignore Ctrl and Alt.
        if not str(event.widget).startswith(str(self.page)+".") or event.state & (0x04 | 0x20000):
            return
        key = event.keysym.lower()
        if key in ("left", "right"):
            self.seek(self.position + (100 if event.state & 1 else 1000) * (1 if key == "right" else -1))
        elif key in ("i", "o"):
            self.mark(self.start if key == "i" else self.end)
        elif key == "a":
            self.add()
        elif key == "escape":
            self.reset()
        else:
            return
        return "break"

    def edit_playhead(self, event):
        if self.playing:
            self.pause(refresh=False)
            self.resume_after_seek(hold=True)
            self.line.hint.config(text="Press Enter or Go to play from the new time.")

    def seek(self, ms, *, hold=False):
        resume = self.playing
        self.pause(refresh=False)
        self.at_end = False
        self.line.hint.config(text=self.line.HINT, fg=MUTED)
        self.set_position(ms)
        if resume:
            self.resume_after_seek(hold=hold)
        if not self.playing or hold:
            self.request_image()

    def finish_seek(self, event=None):
        # A drag may cross the right edge and come back. Only stop at the
        # actual end on release, so a deliberate seek never triggers replay.
        if self.resume_pending and self.position == self.limit:
            self.pause(refresh=False)
            self.line.hint.config(text="End of video. Press Space to replay from the start.", fg=MUTED)
        else:
            super().finish_seek(event)

    def set_position(self, ms):
        self.position = max(0, min(ms, self.limit))
        self.cursor.set(stamp(self.position))
        self.line.reveal(self.position)

    def go(self, event=None, value=None):
        ms = parse((value or self.cursor).get())
        if ms is None or not 0 <= ms <= self.limit:
            self.warning("Enter a time within the recording, e.g. 00:01:05.250.")
        else:
            self.seek(ms)
            self.line.canvas.focus_set()
            self.help()
        return "break"

    def preview_size(self):
        w, h = self.screen.winfo_width(), self.screen.winfo_height()
        return (w, h) if min(w, h) >= 12 else (368, 207)

    def resize_preview(self, event):
        if self.player:
            self.screen.coords("preview", event.width // 2, event.height // 2)
            self.resize_playback()
        else:
            self.request_image()

    def start_playback(self):
        if not self.video or self.app.closing:
            return
        ms = parse(self.cursor.get())
        if ms is None or not 0 <= ms <= self.limit:
            self.line.hint.config(fg=RED, text="Enter a time within the recording, e.g. 00:01:05.250.")
            return
        if ms == self.limit or (self.at_end and ms == self.position):
            ms = 0
        self.at_end = False
        self.preview.cancel()
        self.screen.delete("caption")
        self.set_position(ms)
        self.play_from(self.video.path, ms / 1000)

    def playback_frame(self, seconds, data):
        # Advance the playhead only. In, Out and the clip list remain user-controlled.
        self.set_position(round(seconds * 1000))
        if self.image:
            self.image.configure(data=data, format="PPM")
        else:
            self._show_image(0, tk.PhotoImage(master=self.screen, data=data, format="PPM"))

    def playback_paused(self, stale):
        self.line.hint.config(text=self.line.HINT, fg=MUTED)
        if stale:
            self.request_image()

    def playback_failed(self):
        self.app.check_missing(True)

    def request_image(self):
        if not self.video:
            return
        w, h = self.screen.winfo_width(), self.screen.winfo_height()
        if min(w, h) < 12:
            return
        self.screen.delete("caption")
        if not getattr(self, "image", None):
            self.screen.create_text(w/2, h/2, text="Loading frame…", fill=WHITE, font=font(),
                                    tags="caption")
        else:
            self.screen.coords("preview", w // 2, h // 2)
            self.screen.create_rectangle(8, h-30, 130, h-7, fill=INK, outline="", tags="caption")
            self.screen.create_text(69, h-19, text=stamp(self.position), fill=WHITE,
                                    font=("Consolas", -14), tags="caption")
        self.preview.request(100, self.video.path, [(0, min(self.position, max(0, self.limit-100)), w, h)])

    def _show_image(self, _, image):
        self.image = image
        c = self.screen
        c.delete("all")
        if image:
            c.create_image(c.winfo_width() // 2, c.winfo_height() // 2, image=image, tags="preview")
        else:
            c.create_text(c.winfo_width()/2, c.winfo_height()/2, text="Frame unavailable. Try an earlier time.",
                          fill=WHITE, font=font())

    def selected(self):
        rows = self.view.selection()
        return int(rows[0]) if rows else None

    def bounds(self):
        return tuple(ms if ms is not None and 0 <= ms <= self.limit else None
                     for ms in (parse(self.start.get()), parse(self.end.get())))

    def mark(self, value):
        value.set(stamp(self.position))
        self.help()
        self.line.canvas.focus_set()

    def set_range(self, a, b):
        self.start.set(stamp(a))
        self.end.set(stamp(b))
        self.help()

    def warning(self, message):
        self.tip.config(text=message, fg=RED)

    def help(self):
        self.tip.config(text="I  Set in    ·    O  Set out    ·    A  Add or update    ·    Shift + ←/→  0.1s", fg=MUTED)

    def add(self):
        a, b = self.bounds()
        if a is None or b is None:
            self.warning("Choose both In and Out, or drag across the timeline.")
            return
        clip = Clip(a, b)
        try:
            clip.validate(self.limit)
        except ValueError as exc:
            self.warning(str(exc))
            return
        i = self.project.editing
        if i is None:
            self.clips.append(clip)
            i = len(self.clips)-1
        else:
            self.clips[i] = clip
        self.project.result = ""
        self.reset(i)

    def reset(self, index=None):
        self.project.editing = None
        self.start.set("")
        self.end.set("")
        self.redraw(index)
        self.line.canvas.focus_set()

    def edit(self):
        i = self.selected()
        if i is not None and self.project.editing is None:
            self.project.editing = i
            clip = self.clips[i]
            self.set_range(clip.start, clip.end)
            self.redraw(i)
            self.seek(clip.start)
            self.line.canvas.focus_set()

    def move(self, offset):
        i = self.selected()
        if i is not None and self.project.editing is None and 0 <= i+offset < len(self.clips):
            self.clips.insert(i+offset, self.clips.pop(i))
            self.project.result = ""
            self.redraw(i+offset)

    def remove(self):
        i = self.selected()
        if i is not None and self.project.editing is None:
            self.clips.pop(i)
            self.project.result = ""
            self.redraw(min(i, len(self.clips)-1) if self.clips else None)

    def row_change(self, event=None):
        i = self.selected()
        for btn, enabled in zip(self.actions, (True, i != 0, i != len(self.clips)-1, True)):
            allowed = i is not None and self.project.editing is None and enabled
            btn.config(state="normal" if allowed else "disabled")
        self.line.draw()

    def redraw(self, selected=None):
        self.view.delete(*self.view.get_children())
        for i, clip in enumerate(self.clips):
            self.view.insert("", "end", iid=str(i), tags=("alt",) if i%2 else (),
                             values=(i+1, stamp(clip.start), stamp(clip.end), stamp(clip.length)))
        if self.clips:
            self.empty.place_forget()
        else:
            self.empty.place(relx=.5, rely=.62, anchor="center")
        if selected is not None:
            self.view.selection_set(str(selected))
            self.view.see(str(selected))
        edit = self.project.editing
        self.heading.config(text="Select a range" if edit is None else f"Editing clip {edit+1}")
        self.add_btn.config(text="Add clip" if edit is None else "Update")
        self.escape.config(text="Clear range" if edit is None else "Cancel edit")
        self.count.config(text=f"{len(self.clips)} clip" + ("" if len(self.clips)==1 else "s"))
        self.row_change()
        self.help()
        self.refresh()

    def refresh(self):
        if not self.video:
            return
        if self.project.transition != self.transition.get():
            self.project.result = ""
            self.project.transition = self.transition.get()
        plan = Export(tuple(self.clips), self.transition.get(), self.video.path)
        self.total.config(text=f"Total   {stamp(plan.duration)}")
        self.combo.config(state="readonly" if self.clips else "disabled")
        queued = self.app.export_for(self.video)
        running = queued and self.video is self.app.active
        can_save = self.clips and self.project.editing is None and not self.video.cut
        title = "Export separately…" if plan.separate else "Export MP4…"
        if queued:
            title = "Stop export" if running else "Unqueue export"
        enabled = queued or can_save
        self.export_btn.config(text=title, state="normal" if enabled else "disabled",
                               bg=RED if queued else TEAL if enabled else BG, disabledforeground=MUTED)
        self.progress.pack_forget()
        if running:
            self.progress.pack(fill="x", pady=(3, 0))
            self.tick()
        else:
            has_audio = any(kind == "audio" for kind, _ in self.video.tracks)
            codecs = "H.264 + AAC" if has_audio else "H.264"
            mode = "One MP4 per clip   ·   No gaps" if plan.separate else f"New MP4   ·   {codecs}   ·   Original kept"
            text = self.project.result or mode
            if queued:
                text = "Queued   ·   Later edits apply to your next export."
            elif self.video.cut:
                text = "Unqueue the quick trim in Videos to export."
            elif self.project.editing is not None:
                text = "Update or cancel this edit before exporting."
            self.status.config(text=middle(text, 52), fg=MUTED)

    def tick(self):
        if self.video and self.video is self.app.active and self.app.active_export:
            self.status.config(text=self.app.eta.cget("text"), fg=TEAL)
            self.progress["value"] = self.app.progress["value"]

    def export(self):
        v = self.video
        if not v or self.app.closing:
            return
        self.pause()
        if self.app.export_for(v):
            self.app.stop_export(v)
            return
        if self.project.editing is not None or not self.clips:
            return
        if self.start.get() or self.end.get():
            self.warning("Add or clear the pending range before exporting.")
            return
        mode = self.transition.get()
        if mode == SEPARATE:
            base = v.path.stem + " clips"
            parent = filedialog.askdirectory(
                parent=self.app.root, initialdir=str(v.path.parent),
                title=f"Choose where to create “{base}” for numbered MP4s", mustexist=True)
            if not parent or self.video is not v:
                return
            destination = Path(parent) / base
            number = 2
            while os.path.lexists(destination) or self.app.reserved(destination):
                destination = Path(parent) / f"{base} ({number})"
                number += 1
        else:
            name = filedialog.asksaveasfilename(
                parent=self.app.root, title="Export sequence as a new MP4", initialdir=str(v.path.parent),
                initialfile=v.path.stem+".clips.mp4", defaultextension=".mp4",
                filetypes=[("MPEG-4 video", "*.mp4")], confirmoverwrite=False)
            if not name or self.video is not v:
                return
            destination = Path(name)
        plan = Export(tuple(self.clips), mode, destination)
        try:
            self.app.queue_export(v, plan)
        except (OSError, ValueError) as exc:
            messagebox.showerror("Cannot export clips", str(exc), parent=self.app.root)

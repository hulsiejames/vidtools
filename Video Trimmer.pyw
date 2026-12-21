"""Windows folder browser and batch interface for trim_mkv.py."""

import os
from dataclasses import replace as snapshot
from pathlib import Path
import queue
import shutil
import sys
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk

sys.dont_write_bytecode = True
import trim_mkv as media
import video_files as files
from video_jobs import FileProgress, Video, label_time, preview_frame, run_batch, scan
from video_playback import Playback
from clip_editor import ClipEditor
from clip_export import Export, run_export
from video_ui import (BG, WHITE, INK, MUTED, LINE, SOFT, TEAL, DARK, MINT, RED, PALE,
                      LibrarySplit, button, field, font, label, middle, panel)


PW, PH = 368, 207


def background(target, *args):
    threading.Thread(target=target, args=args, daemon=True).start()


def table(parent, columns, multi=True):
    box = tk.Frame(parent, bg=WHITE)
    box.pack(fill="both", expand=True)
    view = ttk.Treeview(box, show="headings", columns=[c[0] for c in columns],
                        selectmode="extended" if multi else "browse", height=4)
    bar = ttk.Scrollbar(box, orient="vertical", command=view.yview)
    view.configure(yscrollcommand=bar.set)
    bar.pack(side="right", fill="y")
    view.pack(side="left", fill="both", expand=True)
    for n, (name, width) in enumerate(columns):
        view.heading(name, text=name, anchor="w" if n == 0 else "center")
        view.column(name, stretch=(n == 0), minwidth=88 if n == 0 else width,
                    width=width, anchor="w" if n == 0 else "center")
    # Long recording names and nested folders can look alike when truncated.
    hover = tk.Label(view, font=font(13), bg=INK, fg=WHITE, padx=8, pady=5, justify="left")
    def full_name(event):
        key = view.identify_row(event.y)
        if not key or view.identify_column(event.x) != "#1":
            hover.place_forget()
            return
        value = view.set(key, "File name").strip()
        _, y, width, height = view.bbox(key, "#1")
        hover.config(text=value, wraplength=max(100, view.winfo_width()-28))
        if hover.winfo_reqwidth() <= width - 8:
            hover.place_forget()
        else:
            below = y + height
            top = below if below + hover.winfo_reqheight() < view.winfo_height() else y - hover.winfo_reqheight()
            hover.place(x=3, y=max(0, top))
    view.bind("<Motion>", full_name)
    for event in ("<Leave>", "<Button>", "<MouseWheel>", "<Key>", "<Configure>"):
        view.bind(event, lambda e: hover.place_forget())
    return view


class App:
    def __init__(self, root):
        self.root = root
        root.title("Video Trimmer")
        icon_path = Path(__file__).with_suffix(".ico")
        if icon_path.is_file():
            try:
                root.iconbitmap(default=str(icon_path))
            except tk.TclError:
                pass
        root.configure(bg=BG)
        w, h = min(1220, root.winfo_screenwidth()-36), min(780, root.winfo_screenheight()-90)
        root.geometry(f"{w}x{h}+{max(0,(root.winfo_screenwidth()-w)//2)}+{max(0,(root.winfo_screenheight()-h)//2-25)}")
        root.minsize(1010, 680)
        root.protocol("WM_DELETE_WINDOW", self.close)
        style = ttk.Style()
        style.theme_use("clam")
        style.configure("Treeview", font=font(), rowheight=37, fieldbackground=WHITE,
                        background=WHITE, foreground=INK, borderwidth=0, bordercolor=WHITE)
        style.configure("Treeview.Heading", font=font(13, True), background="#f1f5f8",
                        foreground=MUTED, borderwidth=0, padding=(7, 8), relief="flat")
        style.map("Treeview", background=[("selected", PALE)], foreground=[("selected", DARK)])
        style.map("Treeview.Heading", background=[("active", "#e8eff4")])
        style.configure("Horizontal.TProgressbar", background=TEAL, troughcolor=SOFT, borderwidth=0)
        self.events, self.frames, self.estimates = queue.SimpleQueue(), queue.SimpleQueue(), queue.SimpleQueue()
        self.folder = None
        self.videos, self.by_id, self.selected = [], {}, []
        self.sort_by, self.reverse = "File name", False
        # Only Tk changes these ordered queues. Each worker receives one private
        # snapshot, never an editable row or the rest of the pending queue.
        self.drafts = {}
        self.waiting = {}
        self.active = self.destination = None
        self.active_export = None
        self.completed = self.failed = self.saved_bytes = 0
        self.closing = self.reviewing = self.confirming = False
        self.file_task = None
        self.file_video = self.file_destination = None
        self.file_stop = threading.Event()
        self.checking = self.in_menu = False
        self.context_menu = None
        self.next_check = 0
        self.recent_folders = files.RecentFolders()
        self.pending_read = 0
        self.sequence = 0
        self.delay = None
        self.player = self.play_tick = self.resize_tick = None
        self.updating_time = self.muted = self.space_down = False
        self.at_end = self.awaiting_frame = False
        self.stop_scan, self.stop = threading.Event(), threading.Event()
        self.path = tk.StringVar()
        self.subdirs = tk.BooleanVar()
        self.cut = tk.StringVar(value="00:00:00")
        self.filter = tk.StringVar()
        self.layout()
        self.editor = ClipEditor(self)
        self.cut.trace_add("write", self.seek)
        self.filter.trace_add("write", lambda *_: self.populate())
        self.selection()
        self.footer()
        background(self.frame_worker)
        background(self.estimate_worker)
        root.after(40, self.poll)
        root.after(3000, self.watch_folder)
        root.bind("<FocusIn>", self.focus_check, add="+")
        root.bind("<Control-o>", lambda e: self.browse() if not self.editor.video else None)
        root.bind("<F5>", lambda e: self.load() if not self.editor.video else None)
        root.bind("<Return>", self.enter)

    def layout(self):
        top = tk.Frame(self.root, bg=INK)
        top.pack(fill="x")
        icon = tk.Canvas(top, width=34, height=34, bg=INK, highlightthickness=0)
        icon.pack(side="left", padx=(22, 11), pady=14)
        icon.create_line(3, 10, 3, 4, 13, 4, fill=MINT, width=3)
        icon.create_line(21, 30, 31, 30, 31, 24, fill=MINT, width=3)
        icon.create_polygon(11, 8, 11, 26, 26, 17, fill=MINT)
        label(top, "Video Trimmer", 23, WHITE, True).pack(side="left")
        tabs = tk.Frame(top, bg=INK)
        tabs.pack(side="left", padx=32, fill="y")
        self.tabs = []
        for title, command in [("Videos", self.show_library), ("Clip editor", self.open_editor)]:
            holder = tk.Frame(tabs, bg=INK)
            holder.pack(side="left", fill="y", padx=4)
            tab = tk.Button(holder, text=title, command=command, bd=0, relief="flat", padx=18,
                            font=font(15, True), cursor="hand2", fg=WHITE, bg=INK,
                            activebackground=DARK, activeforeground=WHITE, disabledforeground="#879cb3")
            tab.pack(fill="both", expand=True)
            self.tabs.append((tab, holder))
        self.set_tab(0)
        self.space = label(top, "Keep the beginning of each recording", 14, "#bed0df")
        self.space.pack(side="right", padx=22)

        self.library = tk.Frame(self.root, bg=BG)
        self.library.pack(fill="both", expand=True)
        nav = tk.Frame(self.library, bg=BG)
        nav.pack(fill="x", padx=20, pady=14)
        self.browse_btn = button(nav, "Choose folder…", self.browse, "teal")
        self.browse_btn.pack(side="left")
        self.path_entry = field(nav, self.path)
        self.path_entry.pack(side="left", fill="both", expand=True, padx=10)
        self.reload_btn = button(nav, "Refresh", self.load)
        self.reload_btn.pack(side="left")
        self.recursive = tk.Checkbutton(nav, text="Include subfolders", variable=self.subdirs,
                                        command=self.toggle_subdirs, bg=BG, activebackground=BG,
                                        fg=INK, font=font(), cursor="hand2", bd=0)
        self.recursive.pack(side="left", padx=(14, 0))

        bottom = panel(self.library)
        bottom.pack(side="bottom", fill="x")
        self.action = button(bottom, "Review trims", self.review, "teal", 23, 10)
        self.action.pack(side="right", padx=(12, 20), pady=13)
        self.clear_btn = button(bottom, "Clear queue", self.clear)
        self.clear_btn.pack(side="right")
        text = tk.Frame(bottom, bg=WHITE)
        text.pack(side="left", padx=20, pady=10, fill="x", expand=True)
        self.headline = label(text, "", 16, INK, True)
        self.headline.pack(fill="x")
        self.note = label(text, "", 13, MUTED)
        self.note.pack(fill="x", pady=(3, 0))

        self.split = LibrarySplit(self.library)
        self.split.pack(fill="both", expand=True, padx=20, pady=(0, 14))
        left, right = self.split.left, self.split.right

        # Progress has its own space so the queue actions never disappear.
        self.trim_bar = tk.Frame(left, bg=PALE)
        self.cancel_btn = button(self.trim_bar, "Stop trims", self.cancel, "red", 10, 6)
        self.cancel_btn.pack(side="right", padx=(8, 12), pady=10)
        self.meter = tk.Frame(self.trim_bar, bg=PALE)
        self.meter.pack(side="right", padx=7, pady=8)
        self.eta = label(self.meter, "", 13, TEAL, True)
        self.eta.pack(fill="x", pady=(0, 5))
        self.progress = ttk.Progressbar(self.meter, length=282, maximum=100)
        self.progress.pack(fill="x")
        task = tk.Frame(self.trim_bar, bg=PALE)
        task.pack(side="left", fill="x", expand=True, padx=(14, 0), pady=8)
        self.running_title = label(task, "", 14, DARK, True)
        self.running_title.pack(fill="x")
        self.running_name = label(task, "", 13, INK)
        self.running_name.pack(fill="x")

        row = self.list_header = tk.Frame(left, bg=WHITE)
        row.pack(fill="x", padx=16, pady=12)
        self.count = label(row, "Videos", 18, INK, True)
        self.count.pack(side="left")
        self.search = field(row, self.filter)
        self.search.pack(side="right")
        label(row, "Find", 13, MUTED).pack(side="right", padx=8)
        lower = tk.Frame(left, bg=WHITE)
        lower.pack(fill="x", side="bottom", padx=14, pady=10)
        self.open_btn = button(lower, "Open in player", self.open_video, pady=6)
        self.open_btn.pack(side="right")
        self.stop_move = button(lower, "Stop move", self.stop_moving, "red", 9, 6)
        self.list_note = label(lower, "Use Ctrl or Shift to select multiple videos.", 13, MUTED)
        self.list_note.pack(side="left")
        cols = [("File name", 160), ("Duration", 96), ("Size", 95), ("Keep until", 105), ("Status", 99)]
        self.view = table(left, cols)
        for name, _ in cols:
            self.view.heading(name, command=lambda col=name: self.sort(col))
        self.view.tag_configure("alt", background="#f8fafc")
        self.view.tag_configure("ready", foreground=TEAL)
        self.view.tag_configure("bad", foreground=RED)
        self.view.bind("<<TreeviewSelect>>", self.selection)
        self.view.bind("<Double-1>", self.row_double)
        self.view.bind("<Button-3>", self.file_menu)
        self.view.bind("<Control-a>", self.select_all)
        self.view.bind("<Delete>", lambda e: self.remove())
        self.empty = tk.Frame(self.view, bg=WHITE)
        self.empty_title = label(self.empty, "Choose a video folder", 19, INK, True)
        self.empty_title.pack(anchor="center")
        self.empty_hint = label(self.empty, "Or paste a folder path above and press Enter.", 14, MUTED)
        self.empty_hint.pack(anchor="center", pady=6)
        self.empty.place(relx=.5, rely=.54, anchor="center")

        editor = tk.Frame(right, bg=WHITE)
        editor.pack(fill="both", expand=True, padx=18, pady=13)
        heading = tk.Frame(editor, bg=WHITE)
        heading.pack(fill="x", pady=(0, 7))
        self.play_btn = button(heading, "▶  Play", self.toggle_play, "teal", 5, 2)
        self.play_btn.configure(width=8)
        self.play_btn.pack(side="right")
        self.mute_btn = button(heading, "Mute", self.toggle_mute, padx=4, pady=2)
        self.mute_btn.configure(width=7)
        self.mute_btn.pack(side="right", padx=6)
        self.chosen = label(heading, "Frame preview", 16, INK, True)
        self.chosen.pack(side="left", fill="x", expand=True)
        self.screen = tk.Canvas(editor, width=PW, height=PH, bg="#152237", highlightthickness=0)
        self.screen.pack(fill="x")
        self.screen.bind("<Button-1>", self.toggle_play)
        tools = tk.Frame(editor, bg=WHITE)
        tools.pack(fill="x")
        self.timeline = tk.Canvas(tools, height=32, bg=WHITE, highlightthickness=0, cursor="hand2")
        self.timeline.pack(fill="x", pady=(2, 0))
        self.timeline.bind("<Button-1>", self.scrub)
        self.timeline.bind("<B1-Motion>", self.scrub)
        self.timeline.bind("<Configure>", lambda e: self.draw_timeline())
        self.timeline.bind("<Left>", lambda e: self.nudge(-1))
        self.timeline.bind("<Right>", lambda e: self.nudge(1))
        marks = tk.Frame(tools, bg=WHITE)
        marks.pack(fill="x")
        label(marks, "00:00:00", 12, MUTED).pack(side="left")
        self.end = label(marks, "--:--:--", 12, MUTED)
        self.end.pack(side="right")
        controls = tk.Frame(tools, bg=WHITE)
        controls.pack(fill="x", pady=(8, 4))
        label(controls, "Keep until", 16, INK, True).pack(side="left")
        self.input = field(controls, self.cut, True)
        self.input.configure(justify="center", width=14)
        self.input.pack(side="right")
        self.input.bind("<FocusIn>", lambda e: self.input.selection_range(0, "end"))
        self.input.bind("<Button-1>", lambda e: self.pause())
        nudge = tk.Frame(tools, bg=WHITE)
        nudge.pack(fill="x", pady=(3, 8))
        self.steps = []
        for i, (title, seconds) in enumerate([("−1 min", -60), ("−10 s", -10), ("+10 s", 10), ("+1 min", 60)]):
            nudge.columnconfigure(i, weight=1, uniform="step")
            step = button(nudge, title, lambda n=seconds: self.nudge(n), padx=3, pady=5)
            step.grid(row=0, column=i, sticky="ew", padx=(0 if not i else 6, 0))
            self.steps.append(step)
        acts = tk.Frame(editor, bg=WHITE)
        acts.pack(fill="x", side="bottom", pady=(4, 0))
        self.remove_btn = button(acts, "Unqueue", self.remove)
        self.remove_btn.pack(side="right", padx=(8, 0))
        self.add_btn = button(acts, "Add to queue", self.add, "navy")
        self.add_btn.pack(side="left", expand=True, fill="x")
        self.tip = label(tools, "", 13, MUTED, justify="left", wraplength=PW-4, height=2)
        self.tip.configure(anchor="nw")
        self.tip.pack(fill="x")

        def fit_preview(event):
            # Leave room for the timestamp and queue buttons even on short displays.
            available = (event.height - heading.winfo_reqheight() - 7
                         - tools.winfo_reqheight() - acts.winfo_reqheight() - 4)
            self.screen.configure(height=max(1, min(available, event.width * 9 // 16)))
            self.tip.configure(wraplength=max(1, event.width - 4))

        editor.bind("<Configure>", fit_preview)
        self.screen.bind("<Configure>", self.resize_preview)
        # Bind before Treeview handles Space. Leave Find and folder text input alone.
        for widget in (self.view, self.timeline, self.screen, self.input, self.split.grip, self.play_btn):
            widget.bind("<KeyPress-space>", self.play_key)
            widget.bind("<KeyRelease-space>", self.release_space)
            widget.bind("<FocusOut>", self.release_space, add="+")

    def set_tab(self, active):
        for index, (tab, holder) in enumerate(self.tabs):
            holder.configure(bg=MINT if index == active else INK)
            tab.pack_configure(pady=(0, 3))
            tab.configure(fg=MINT if index == active else "#d0deeb")

    def show_library(self):
        if self.editor.video:
            self.editor.hide()
            self.set_tab(0)
            self.library.pack(fill="both", expand=True)
            self.view.focus_set()
            self.refresh_tab()
            self.check_missing(True)

    def refresh_tab(self):
        v = self.current
        allow = self.editor.video or (len(self.selected) == 1 and v.tracks and v.duration > 0
                                       and (self.export_for(v) or (not self.locked(v) and v not in self.waiting)))
        self.tabs[1][0].config(state="normal" if allow else "disabled")

    def open_editor(self):
        v = self.current
        if (self.editor.video or self.closing or self.reviewing or len(self.selected) != 1
                or not v.tracks or not v.duration
                or ((self.locked(v) or v in self.waiting) and not self.export_for(v))):
            return
        try:
            if media.fingerprint(v.path.stat()) != media.fingerprint(v.before):
                raise ValueError("This video changed. Refresh the list to read the new file.")
        except (OSError, ValueError) as error:
            self.check_missing(True)
            messagebox.showerror("Cannot open editor", str(error), parent=self.root)
            return
        self.pause()
        self.library.pack_forget()
        self.set_tab(1)
        self.editor.open(v)

    @property
    def current(self):
        return self.selected[0] if self.selected else None

    def queued(self):
        return list(self.drafts)

    @property
    def busy(self):
        return self.active is not None or self.file_video is not None

    @staticmethod
    def same_file(a, b):
        return (a is b or a.path == b.path or
                (a.before.st_ino and os.path.samestat(a.before, b.before)))

    def locked(self, video):
        if video is None:
            return False
        return (isinstance(self.waiting.get(video), Export)
                or video.path in (self.destination, self.file_destination)
                or any(self.same_file(video, task) for task in (self.active, self.file_video) if task))

    def editable(self):
        return bool(self.selected) and not any(self.locked(v) for v in self.selected)

    def display_name(self, v):
        # A queued recording moved elsewhere stays visible until it is processed.
        return str(v.path.relative_to(self.folder)) if v.path.is_relative_to(self.folder) else str(v.path)

    def in_folder(self, path):
        return path.parent == self.folder or (self.subdirs.get() and path.is_relative_to(self.folder))

    def focus_check(self, event):
        if event.widget is self.root or time.monotonic() >= self.next_check:
            self.root.after(150, self.check_missing)

    def watch_folder(self):
        self.check_missing()
        self.root.after(3500, self.watch_folder)

    def check_missing(self, force=False):
        if (self.checking or not self.videos or self.in_menu or self.reviewing or self.closing
                or (not force and time.monotonic() < self.next_check)):
            return
        self.next_check = time.monotonic() + 1
        self.checking = True
        snapshot = [(v, v.path) for v in self.videos if not self.locked(v)]
        def worker():
            gone = []
            try:
                gone = files.missing_entries(snapshot)
            finally:
                self.send("missing", gone)
        background(worker)

    def on_missing(self, gone):
        self.checking = False
        if self.in_menu or self.reviewing:
            return
        # Discard stale scan results after moving files, refreshing, or undoing a deletion.
        missing = [v for v, path in gone if self.by_id.get(str(id(v))) is v
                   and path == v.path and not self.locked(v) and not os.path.lexists(path)]
        if missing:
            self.forget(missing)
            self.note.config(text=f"Removed {len(missing)} missing recording{'s' if len(missing) != 1 else ''} from the list.")

    def forget(self, videos):
        """Remove rows in place to keep other edits, selection and scrolling intact."""
        if not videos:
            return
        removed = {v for v in videos if not self.locked(v)}
        if not removed:
            return
        if self.editor.video in removed:
            self.show_library()
        next_pos = self.view.index(str(id(self.current))) if self.current and self.view.exists(str(id(self.current))) else 0
        self.videos = [v for v in self.videos if v not in removed]
        for v in removed:
            key = str(id(v))
            self.waiting.pop(v, None)
            self.drafts.pop(v, None)
            v.cut = 0
            self.by_id.pop(key, None)
            if self.view.exists(key):
                self.view.delete(key)
        remaining = self.view.get_children()
        if not remaining:
            self.populate()
        else:
            self.count.config(text=f"Videos   {len(remaining)}")
            if not self.view.selection():
                key = remaining[min(next_pos, len(remaining)-1)]
                self.view.selection_set(key)
                self.view.focus(key)
                self.view.see(key)
            if removed.intersection(self.selected):
                self.selection()
        self.footer()
        self.disk_space()

    def prune_queue(self):
        missing = []
        for video in (self.review_jobs if self.reviewing else self.queued()):
            try:
                video.path.lstat()
            except FileNotFoundError:
                missing.append(video)
            except OSError:
                continue
        if not missing:
            return False
        if self.reviewing:
            self.dismiss()
        self.forget(missing)
        messagebox.showwarning("Queue changed", "Some recordings are gone and were removed from the queue. "
                               "Review the remaining trims before continuing.")
        return True

    def enter(self, event):
        if self.reviewing or self.closing:
            return
        if event.widget == self.path_entry:
            self.load()
        elif event.widget == self.input:
            self.add()

    def browse(self):
        if self.file_task or self.reviewing or self.closing:
            return
        path = filedialog.askdirectory(parent=self.root, title="Choose a folder of videos",
                                       initialdir=str(self.folder or Path.home()), mustexist=True)
        if path:
            self.path.set(path)
            self.load()

    def toggle_subdirs(self):
        if self.path.get() and not self.load():
            self.subdirs.set(not self.subdirs.get())

    def load(self):
        if self.file_task or self.reviewing or self.closing:
            return False
        raw = self.path.get().strip().strip('"')
        if not raw:
            self.browse()
            return False
        path = Path(os.path.expandvars(raw)).expanduser().absolute()
        if not path.is_dir():
            messagebox.showerror("Folder unavailable", f"Cannot open this directory.\n\n{path}")
            return False
        self.stop_scan.set()
        self.stop_scan = token = threading.Event()
        self.folder = path
        self.path.set(str(path))
        self.path_entry.xview_moveto(1)
        # Keep a single row for each outstanding job even across folder changes.
        self.videos = [v for v in self.videos if v.cut or v is self.active or v in self.waiting]
        self.by_id = {str(id(v)): v for v in self.videos}
        self.pending_read = 0
        self.filter.set("")
        self.view.delete(*self.view.get_children())
        self.empty_title.config(text="Looking for videos…")
        self.empty_hint.config(text="")
        self.selection()
        self.footer()
        self.disk_space()
        def post(kind, *args):
            if not token.is_set():
                self.events.put((token, kind, args))
        known = frozenset(v.path for v in self.videos)
        background(scan, path, self.subdirs.get(), token, post, known)
        for v in self.drafts:
            if v.estimate is None:
                self.estimates.put((token, v, v.cut))
        return True

    def disk_space(self):
        if self.folder:
            try:
                free = shutil.disk_usage(self.folder).free
                self.space.config(text=f"{media.size(free)} free on {self.folder.anchor}")
            except OSError:
                self.space.config(text="")

    def send(self, kind, *args):
        self.events.put((None, kind, args))

    def poll(self):
        try:
            if self.active:
                self.show_elapsed()
            for _ in range(100):
                try:
                    token, kind, args = self.events.get_nowait()
                except queue.Empty:
                    break
                if token is None or not token.is_set():
                    getattr(self, "on_" + kind)(*args)
                if self.closing and not self.busy:
                    return
        finally:
            if not (self.closing and not self.busy):
                self.root.after(45, self.poll)

    def on_list(self, videos, errors):
        pinned = {v.path: v for v in self.videos if v.cut or self.in_folder(v.path)
                  or v in self.waiting or v is self.active}
        self.videos = [pinned.pop(v.path, v) for v in videos] + list(pinned.values())
        self.list_note.config(text="Right-click for file actions. Ctrl or Shift selects more.")
        self.by_id = {str(id(v)): v for v in self.videos}
        self.pending_read = len(videos)
        self.populate()
        self.footer()
        if errors:
            messagebox.showwarning("Some paths could not be read", str(errors[0])[:400])

    def on_info(self, video, info, error):
        self.pending_read -= 1
        if str(id(video)) not in self.by_id:
            if not self.pending_read:
                self.list_note.config(text="Right-click for file actions. Ctrl or Shift selects more.")
            return
        if info:
            video.duration, video.start, video.tracks = info
            video.status = "Ready" if video.can_replace else "Copy only"
        else:
            video.detail, video.status = error, "Unreadable"
        self.update_row(video)
        if video in self.selected:
            self.selection()
        if not self.pending_read:
            self.list_note.config(text="Right-click for file actions. Ctrl or Shift selects more.")
            if self.sort_by != "File name":
                self.populate()
        else:
            self.list_note.config(text=f"Reading details for {self.pending_read} more…")

    def sort(self, name):
        self.reverse = not self.reverse if self.sort_by == name else False
        self.sort_by = name
        self.populate()

    def populate(self):
        keep = self.view.selection()
        self.view.delete(*self.view.get_children())
        needle = self.filter.get().casefold()
        key = {"File name": lambda v: str(v.path).casefold(), "Duration": lambda v: v.duration,
               "Size": lambda v: v.bytes, "Keep until": lambda v: v.cut, "Status": lambda v: v.status}
        visible = [v for v in self.videos if needle in self.display_name(v).casefold()]
        visible.sort(key=key[self.sort_by], reverse=self.reverse)
        for i, v in enumerate(visible):
            self.view.insert("", "end", iid=str(id(v)))
            self.update_row(v, i)
        for name in key:
            marker = ("  ▾" if self.reverse else "  ▴") if name == self.sort_by else ""
            self.view.heading(name, text=name + marker)
        self.count.config(text=f"Videos   {len(visible)}" if self.folder else "Videos")
        if visible:
            self.empty.place_forget()
            selection = [k for k in keep if self.view.exists(k)]
            first = next((v for v in visible if self.in_folder(v.path) and not self.locked(v)), visible[0])
            self.view.selection_set(selection or [str(id(first))])
        elif self.folder:
            self.empty_title.config(text="No matches" if needle else "No videos found")
            self.empty_hint.config(text="Try another name." if needle else "Choose another folder or include subfolders.")
            self.empty.place(relx=.5, rely=.54, anchor="center")
        self.selection(preserve=True)

    def update_row(self, v, index=None):
        key = str(id(v))
        if not self.view.exists(key):
            return
        striped = (index % 2 if index is not None else "alt" in self.view.item(key, "tags"))
        tags = ["alt"] if striped else []
        if v.status in ("Unreadable", "Failed"):
            tags.append("bad")
        elif v.cut or v.status in ("Saved", "Replaced"):
            tags.append("ready")
        name = self.display_name(v)
        values = ("  " + name, label_time(v.duration) if v.duration else "—", media.size(v.bytes),
                  label_time(v.cut) if v.cut else "—", v.status)
        self.view.item(key, values=values, tags=tags)

    def select_all(self, event):
        self.view.selection_set([k for k in self.view.get_children() if not self.locked(self.by_id[k])])
        return "break"

    def row_double(self, event):
        if self.view.identify_region(event.x, event.y) == "cell":
            if self.view.identify_column(event.x) == "#4":
                self.input.focus_set()
                self.input.selection_range(0, "end")
            else:
                self.open_video()
        return "break"

    def open_video(self):
        if not self.current or self.locked(self.current):
            return
        self.pause()
        try:
            os.startfile(str(self.current.path))
        except OSError as exc:
            self.check_missing(True)
            messagebox.showerror("Cannot open player", str(exc))

    def file_menu(self, event):
        if self.closing or self.reviewing or self.in_menu:
            return
        key = self.view.identify_row(event.y)
        v = self.by_id.get(key)
        if not v or self.locked(v):
            return
        if self.view.selection() != (key,):
            self.view.selection_set(key)
            self.selection()
        self.pause()
        self.view.focus(key)
        self.view.focus_set()
        if not os.path.lexists(v.path):
            self.check_missing(True)
            return
        menu = self.build_file_menu(v)
        self.in_menu = True
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            self.in_menu = False
            menu.grab_release()
            self.root.after(100, self.dispatch)
        return "break"

    def build_file_menu(self, v):
        # On Windows Tk delivers the selected command after tk_popup returns.
        if self.context_menu is not None:
            self.context_menu.destroy()
        style = dict(tearoff=False, font=font(), bg=WHITE, fg=INK, activebackground=PALE,
                     activeforeground=DARK, borderwidth=1)
        menu = self.context_menu = tk.Menu(self.root, **style)

        # Bind both the row and the exact folder when building each command.
        def entry(text, command, destination=None, *, parent=menu, **options):
            if self.file_task and command not in ("open", "properties"):
                options["state"] = "disabled"
            parent.add_command(label=text, command=lambda: self.root.after_idle(
                self.file_action, v, command, destination), **options)

        entry("Open in player", "open")
        entry("Properties", "properties")
        menu.add_separator()
        choices = files.quick_folders(self.folder, v.path.parent)
        if choices:
            submenu = tk.Menu(menu, **style)
            for folder in choices:
                entry(middle(folder.name, 52), "quick", folder, parent=submenu)
            submenu.add_separator()
            entry("Browse other folders…", "move", parent=submenu)
            menu.add_cascade(label="Move to folder", menu=submenu,
                             state="disabled" if self.file_task else "normal")
        else:
            entry("Move to folder…", "move")
        entry("New folder and move…", "new")
        recent = self.recent_folders.available(v.path.parent)
        if recent:
            menu.add_separator()
            for folder in recent:
                same_name = any(p != folder and p.name.casefold() == folder.name.casefold() for p in recent)
                name = str(folder) if same_name or not folder.name else folder.name
                entry("Move again to " + middle(name, 40) + "…", "quick", folder)
        menu.add_separator()
        if v.tracks and v.duration > 0 and v not in self.waiting:
            entry("Open in clip editor", "editor")
        entry("Delete to Recycle Bin…", "recycle", foreground=RED, activeforeground=RED)
        return menu

    def file_action(self, video, command, destination=None):
        if (self.closing or self.locked(video) or self.reviewing
                or self.by_id.get(str(id(video))) is not video):
            return
        self.in_menu = True
        try:
            video.path.lstat()
            if command == "properties":
                files.show_properties(video.path, self.root.winfo_id())
                return
            if command == "open":
                os.startfile(str(video.path))
                return
            if command == "editor":
                if video is self.current:
                    self.open_editor()
                return
            if self.file_task:
                return
            files.check_source(video)
            dest = None
            if command == "recycle":
                extra = "\n\nThis also removes its queued trim." if video.cut else ""
                if not messagebox.askyesno("Move to Recycle Bin?",
                        f"Send this recording to the Windows Recycle Bin?\n\n{video.path}\n\n"
                        f"File size  {media.size(video.bytes)}{extra}", parent=self.root, icon="warning", default="no"):
                    return
            elif command == "new":
                name = simpledialog.askstring("New folder and move",
                            f"Move {middle(video.path.name, 55)} into a new folder under\n"
                            f"{middle(str(video.path.parent), 68)}\n\nNew folder name", parent=self.root)
                if name is None:
                    return
                dest = files.child_folder(video.path.parent, name)
            elif command == "quick":
                dest = destination
                if not dest or not dest.is_dir():
                    raise ValueError("This folder is no longer available. Choose another folder.")
                if not messagebox.askyesno("Move recording?", f"Move {video.path.name} to\n\n{dest}?", parent=self.root):
                    return
            else:
                picked = filedialog.askdirectory(parent=self.root, title=f"Move {video.path.name} to folder",
                            initialdir=str(video.path.parent), mustexist=True)
                if not picked:
                    return
                dest = Path(picked)
            self.start_file_task(video, command, dest)
        except (OSError, ValueError) as error:
            messagebox.showerror("File unavailable", str(error), parent=self.root)
        finally:
            self.in_menu = False
            self.check_missing(True)
            self.dispatch()

    def start_file_task(self, video, command, dest):
        if self.file_task or self.locked(video) or self.closing:
            return
        recycling = command == "recycle"
        target = None if recycling else dest / video.path.name
        if target and self.reserved(target):
            raise ValueError("That filename is reserved for a trimmed copy. Choose another folder.")
        self.file_video, self.file_destination = video, target
        self.file_task = "Recycling" if recycling else "Moving"
        self.file_stop = stop = threading.Event()
        self.move_progress = FileProgress(time.monotonic())
        self.list_note.config(text=self.file_task + " " + middle(video.path.name, 32))
        if not recycling:
            self.stop_move.config(text="Stop move", state="normal")
            self.stop_move.pack(side="right", padx=6)
        for widget in (self.path_entry, self.browse_btn, self.reload_btn, self.recursive):
            widget.config(state="disabled")
        if video in self.selected:
            self.selection()
        self.footer()

        def worker():
            outcome, error = None, ""
            try:
                if recycling:
                    files.recycle_video(video)
                else:
                    last_update = 0
                    def report(n):
                        nonlocal last_update
                        if time.monotonic() - last_update > .2:
                            last_update = time.monotonic()
                            self.send("move_progress", n)
                    outcome = files.move_video(video, dest, command == "new", stop, report)
            except media.Cancelled:
                error = "Move cancelled."
            except Exception as exc:
                error = str(exc) or "The file operation did not complete."
            self.send("file_result", video, outcome, error)
        background(worker)

    def stop_moving(self):
        self.file_stop.set()
        self.stop_move.config(text="Stopping…", state="disabled")

    def on_move_progress(self, fraction):
        self.list_note.config(text="Moving  ·  " + self.move_progress.update(time.monotonic(), fraction))

    def on_file_result(self, video, outcome, error):
        self.file_task = self.file_video = self.file_destination = None
        if not error and outcome is not None:
            self.recent_folders.remember(outcome[0].parent)
        if self.closing:
            self.finish_exit()
            return
        self.stop_move.pack_forget()
        for widget in (self.path_entry, self.browse_btn, self.reload_btn, self.recursive):
            widget.config(state="normal")
        self.list_note.config(text="Right-click for file actions. Ctrl or Shift selects more.")
        if error:
            if video in self.selected:
                self.selection()
            self.footer()
            self.note.config(text=middle(error, 72))
            if not self.file_stop.is_set():
                messagebox.showerror("File operation failed", error, parent=self.root)
            self.check_missing(True)
            self.dispatch()
            return
        if outcome is None:
            self.forget([video])
            self.note.config(text=f"Sent {middle(video.path.name, 50)} to the Recycle Bin.")
        else:
            old = media.fingerprint(video.before)
            video.path, video.before = outcome
            if old in self.editor.projects:
                self.editor.projects[media.fingerprint(video.before)] = self.editor.projects.pop(old)
            if self.in_folder(video.path) or video.cut:
                self.populate()
                if video in self.selected and self.view.exists(str(id(video))):
                    self.selection()
                    self.view.see(str(id(video)))
                self.footer()
            else:
                self.forget([video])
            self.note.config(text="Moved to " + middle(str(video.path.parent), 62) +
                             ("  ·  Trim still queued" if video.cut else ""))
        self.disk_space()
        self.dispatch()

    def selection(self, event=None, preserve=False):
        selected = [self.by_id[k] for k in self.view.selection() if k in self.by_id]
        if (preserve or event is not None) and selected == self.selected:
            return
        self.selected = selected
        self.refresh_tab()
        v = self.current
        n = len(self.selected)
        editable = self.editable()
        ready = editable and all(i.tracks for i in self.selected)
        self.chosen.config(text=(middle(v.path.name, 40) if n == 1 else
                                f"{n} videos selected" if n else "Frame preview"))
        self.end.config(text=label_time(v.duration) if v and v.duration else "--:--:--")
        self.open_btn.config(state="normal" if n == 1 and editable else "disabled")
        self.remove_btn.config(state="normal" if any(i.cut for i in self.selected) and editable else "disabled")
        self.add_btn.config(text=("Update queue" if v and all(i.cut for i in self.selected) else
                                  f"Add {n} to queue" if n > 1 else "Add to queue"))
        self.has_audio = bool(ready and any(kind == "audio" for kind, _ in v.tracks))
        self.play_btn.config(state="normal" if ready else "disabled")
        self.mute_btn.config(state="normal" if self.has_audio else "disabled")
        self.screen.config(cursor="hand2" if ready else "")
        for widget in [self.add_btn, self.input, *self.steps]:
            widget.config(state="normal" if ready else "disabled")
        self.placeholder("Loading frame…" if v else "Select a recording to preview it")
        self.cut.set(label_time(v.cut) if v else "00:00:00")

    def preview_size(self):
        if self.screen.winfo_width() <= 1:
            return PW, PH
        return self.screen.winfo_width(), self.screen.winfo_height()

    def resize_preview(self, event):
        if self.image:
            self.screen.coords("frame", event.width // 2, event.height // 2)
        else:
            self.placeholder(self.placeholder_text)
        if self.player:
            if self.resize_tick:
                self.root.after_cancel(self.resize_tick)
            self.resize_tick = self.root.after(180, self.resize_player)
        elif self.current and self.current.tracks and self.editable():
            self.seek()

    def placeholder(self, text):
        self.placeholder_text = text
        self.image = None
        self.screen.delete("all")
        width, height = self.preview_size()
        x, y = width // 2, height // 2 - 18
        self.screen.create_oval(x-20, y-20, x+20, y+20, outline="#68849c", width=2)
        self.screen.create_polygon(x-4, y-9, x-4, y+9, x+10, y, fill="#93acbd")
        self.screen.create_text(x, y+47, fill="#c8d9e7", font=font(), text=text)

    def draw_timeline(self):
        canvas, v = self.timeline, self.current
        canvas.delete("all")
        try:
            value = media.timestamp(self.cut.get())
        except (ValueError, OverflowError):
            value = 0
        ratio = min(1, value / v.duration) if v and v.duration else 0
        w = max(19, canvas.winfo_width()) - 9
        x = 9 + (w - 9) * ratio
        canvas.create_line(9, 16, w, 16, width=6, fill="#dce5ec", capstyle="round")
        canvas.create_line(9, 16, x, 16, width=6, fill=TEAL, capstyle="round")
        canvas.create_oval(x-7, 9, x+7, 23, fill=WHITE, outline=TEAL if v else MUTED, width=3)

    def scrub(self, event):
        if not self.editable() or not self.current.duration:
            return
        self.timeline.focus_set()
        ratio = max(0, min(1, (event.x - 9) / (self.timeline.winfo_width() - 18)))
        self.set_time(ratio * self.current.duration)

    def nudge(self, amount):
        if not self.editable():
            return
        try:
            now = media.timestamp(self.cut.get())
        except (ValueError, OverflowError):
            now = 0
        self.set_time(now + amount)

    def set_time(self, value):
        length = self.current.duration
        if length:
            value = min(value, max(0, length - .1))
        self.cut.set(label_time(round(max(0, value), 3)))

    def seek(self, *trace):
        if self.updating_time:
            return
        if trace:
            self.at_end = False
        self.pause(describe=False)
        self.cancel_frame()
        self.draw_timeline()
        v = self.current
        self.tip.config(fg=MUTED, text="")
        if not v:
            return
        if not self.editable():
            self.placeholder("Recording in use")
            self.tip.config(text="Select another recording to keep working while this file is processed.")
            return
        if not v.tracks:
            self.placeholder("Preview unavailable" if v.detail else "Reading video…")
            self.tip.config(text=middle(v.detail, 96) if v.detail else "Reading video details…")
            return
        try:
            seconds = media.timestamp(self.cut.get(), allow_zero=True)
        except (ValueError, OverflowError):
            seconds = 0
        if v.duration and seconds >= v.duration:
            self.tip.config(fg=RED, text=f"Choose a time before {label_time(v.duration)}.")
            return
        self.describe_cut(v, seconds)
        seq = self.sequence
        size = self.preview_size()
        self.delay = self.root.after(180, lambda: self.frames.put((seq, v.path, seconds, size)))

    def cancel_frame(self):
        self.sequence += 1
        if self.delay:
            self.root.after_cancel(self.delay)
            self.delay = None

    def describe_cut(self, v, seconds):
        self.tip.config(fg=MUTED, text="Drag to set the end. Click the preview or press Space to play.")
        if len(self.selected) > 1:
            self.tip.config(text="Previewing " + middle(v.path.name, 35) + ". The same time will apply to all selected videos.")
        elif v in self.waiting:
            mode = "replace original" if self.waiting[v] else "save copy"
            self.tip.config(text=f"Waiting to {mode}. Updating the cut sends it back for review.")
        elif v.status == "Failed":
            self.tip.config(text=middle(" ".join(v.detail.split()), 94), fg=RED)
        elif seconds:
            info = f"Remove the last {label_time(v.duration - seconds)}" if v.duration else "Length unknown"
            if v.estimate is not None and seconds == v.cut:
                info += f"  ·  About {media.size(v.bytes - v.estimate)} smaller"
            self.tip.config(text=info, fg=TEAL)
        elif v.detail:
            self.tip.config(text=middle(v.detail, 88))
        elif not v.duration:
            self.tip.config(text="Duration unavailable. Enter an elapsed time manually.")

    def play_key(self, event):
        if event.state & (0x04 | 0x20000):  # Preserve Ctrl+Space selection and Alt shortcuts.
            return
        if not self.space_down:
            self.space_down = True
            self.toggle_play(event)
        return "break"

    def release_space(self, event):
        self.space_down = False

    def toggle_mute(self):
        self.muted = not self.muted
        self.mute_btn.config(text="Unmute" if self.muted else "Mute")
        if self.player:
            self.player.muted = self.muted
        self.timeline.focus_set()

    def resize_player(self):
        self.resize_tick = None
        if self.player and self.player.size != self.preview_size():
            self.pause()
            self.toggle_play()

    def toggle_play(self, event=None):
        if (self.editor.video or self.closing or self.reviewing or not self.editable()
                or not all(v.tracks for v in self.selected)):
            return
        if event is None or event.type == tk.EventType.ButtonPress:
            self.timeline.focus_set()
        if self.player:
            self.pause()
            return
        v = self.current
        try:
            seconds = media.timestamp(self.cut.get(), allow_zero=True)
        except (ValueError, OverflowError):
            self.tip.config(fg=RED, text="Enter a valid start time to play.")
            return
        if v.duration and seconds >= v.duration:
            self.tip.config(fg=RED, text=f"Choose a time before {label_time(v.duration)}.")
            return
        if self.at_end:
            self.set_time(0)
            seconds = 0
        self.cancel_frame()
        self.awaiting_frame = True
        self.player = Playback(v.path, seconds, self.preview_size(), self.has_audio, self.muted)
        self.play_btn.config(text="Ⅱ  Pause")
        self.tip.config(fg=TEAL, text="Click the preview or press Space to pause at the time you want to keep.")
        self.show_playback()

    def show_playback(self):
        self.play_tick = None
        player = self.player
        if player.frames:
            seconds, data = player.frames.pop()
            if self.current.duration:
                seconds = min(seconds, max(0, self.current.duration - .001))
            # Reflect playback in the input without seeking again or editing a queued job.
            self.updating_time = True
            try:
                self.cut.set(label_time(seconds))
            finally:
                self.updating_time = False
            self.draw_timeline()
            self.on_image(self.sequence, data)
            self.awaiting_frame = False
        if player.finished and not player.frames:
            self.pause()
            if player.failed:
                self.tip.config(fg=RED, text="Cannot play from here. Try an earlier time or Open in player.")
                self.check_missing(True)
            else:
                self.at_end = True
                self.tip.config(fg=MUTED, text="End of video. Press Space to replay from the start.")
            return
        if player.audio_failed:
            player.audio_failed = False
            self.tip.config(fg=MUTED, text="Audio unavailable. Click the preview or press Space to pause.")
        self.play_tick = self.root.after(12, self.show_playback)

    def pause(self, *, describe=True):
        if not self.player:
            return
        self.player.cancel()
        self.player = None
        for tick in (self.play_tick, self.resize_tick):
            if tick:
                self.root.after_cancel(tick)
        self.play_tick = self.resize_tick = None
        self.play_btn.config(text="▶  Play")
        if describe:
            if self.awaiting_frame or not self.image or self.preview_size() != (self.image.width(), self.image.height()):
                # A quick pause can beat the first decoded frame or a pending resize.
                self.seek()
            else:
                self.describe_cut(self.current, media.timestamp(self.cut.get(), allow_zero=True))

    def frame_worker(self):
        while True:
            seq, path, seconds, size = self.frames.get()
            if seq == self.sequence:
                self.send("image", seq, preview_frame(path, seconds, *size))

    def on_image(self, seq, data):
        if seq != self.sequence:
            return
        if data:
            try:
                if self.image:
                    self.image.configure(data=data, format="PPM")
                else:
                    self.image = tk.PhotoImage(data=data, format="PPM")
                    self.screen.delete("all")
                    width, height = self.preview_size()
                    self.screen.create_image(width // 2, height // 2, image=self.image, tags="frame")
                return
            except tk.TclError:
                pass
        self.check_missing(True)
        self.placeholder("No frame here. Try an earlier time.")

    def add(self):
        if self.closing or self.reviewing or not self.editable():
            return
        self.pause()
        try:
            seconds = media.timestamp(self.cut.get())
            for v in self.selected:
                v.validate(seconds)
        except (ValueError, OverflowError) as error:
            messagebox.showwarning("Check the end time", str(error))
            self.input.focus_set()
            return
        for v in self.selected:
            if v in self.waiting and v.cut == seconds:
                continue
            self.waiting.pop(v, None)
            self.drafts[v] = None
            v.cut, v.status, v.detail, v.estimate = seconds, "To review", "", None
            self.update_row(v)
            self.estimates.put((self.stop_scan, v, seconds))
        self.remove_btn.config(state="normal")
        self.add_btn.config(text="Update queue")
        self.cut.set(label_time(seconds))
        self.footer()

    def estimate_worker(self):
        while True:
            token, video, seconds = self.estimates.get()
            if token.is_set() or seconds != video.cut or video not in self.drafts:
                continue
            try:
                value = media.estimate_bytes(video.path, video.bytes, video.start + seconds)
            except OSError:
                value = None
            self.events.put((token, "estimate", (video, seconds, value)))

    def on_estimate(self, video, seconds, value):
        if seconds == video.cut and video in self.drafts:
            video.estimate = value
            self.footer()
            if self.current is video and not self.player:
                self.seek()
            if self.reviewing:
                self.review_update()

    def remove(self, videos=None):
        if self.closing or self.reviewing:
            return
        outside = []
        targets = list(self.selected if videos is None else videos)
        for v in targets:
            if isinstance(self.waiting.get(v), Export):
                self.waiting.pop(v)
                v.status, v.detail = "Ready" if v.can_replace else "Copy only", "Export removed from queue."
                self.update_row(v)
                if not self.in_folder(v.path):
                    outside.append(v)
                continue
            if v.cut and not self.locked(v):
                self.waiting.pop(v, None)
                self.drafts.pop(v, None)
                v.cut, v.detail, v.estimate = 0, "", None
                v.status = "Ready" if v.can_replace else "Copy only"
                self.update_row(v)
                if not self.in_folder(v.path):
                    outside.append(v)
        self.forget(outside)
        if set(targets).intersection(self.selected):
            self.selection()
        self.footer()

    def clear(self):
        targets = list(self.waiting) + self.queued()
        if not targets or self.confirming or self.reviewing:
            return
        self.confirming = True
        try:
            if messagebox.askokcancel("Clear queue?", "Remove pending trims and exports? Current work will continue."):
                self.remove(targets)
        finally:
            self.confirming = False
            self.dispatch()

    def footer(self):
        jobs = self.queued()
        count = len(jobs)
        waiting = len(self.waiting)
        if self.active or waiting:
            heading = f"{waiting} waiting   ·   {count} to review   ·   {self.completed} completed"
        else:
            heading = f"{count} to review" if count else "Queue empty"
        self.headline.config(text=heading)
        note = "Choose a folder, select a video and set the time to keep."
        if count:
            note = "Review the cut times and choose how to save."
            if all(v.estimate is not None for v in jobs):
                smaller = sum(v.bytes - v.estimate for v in jobs)
                note = f"About {media.size(smaller)} smaller in total. Review before saving."
        elif self.active or waiting:
            note = "Choose another video and add a cut. Reviewed trims run one at a time."
        elif self.videos:
            note = f"{media.size(sum(v.bytes for v in self.videos))} of video in this folder. Add a trim to get started."
        self.note.config(text=note)
        self.clear_btn.config(state="normal" if (count or waiting) and not self.file_task else "disabled")
        ready = count and not any(self.locked(v) for v in jobs) and not (self.active and self.stop.is_set())
        self.action.config(state="normal" if ready else "disabled",
                           text=f"Review trims ({count})" if count else "Review trims",
                           disabledforeground="#778b9b", bg=TEAL if ready else SOFT)

    def review(self):
        jobs = self.queued()
        if (not jobs or self.closing or self.reviewing or self.prune_queue()
                or any(self.locked(v) for v in jobs) or (self.active and self.stop.is_set())):
            return
        self.pause()
        self.review_jobs = tuple(jobs)
        self.reviewing = True
        self.replace = tk.BooleanVar(value=False)
        modal = self.dialog = tk.Toplevel(self.root, bg=WHITE)
        modal.title("Review trims")
        modal.transient(self.root)
        modal.grab_set()
        modal.protocol("WM_DELETE_WINDOW", self.dismiss)
        modal.bind("<Escape>", lambda e: self.dismiss())
        x, y = self.root.winfo_rootx(), self.root.winfo_rooty()
        modal.geometry(f"785x544+{x + (self.root.winfo_width()-785)//2}+{y + (self.root.winfo_height()-544)//2}")
        modal.minsize(725, 515)
        box = tk.Frame(modal, bg=WHITE)
        box.pack(fill="both", expand=True, padx=21, pady=18)
        label(box, f"Review {len(jobs)} trim{'s' if len(jobs) != 1 else ''}", 21, INK, True).pack(fill="x")
        label(box, middle(str(self.folder), 80), 13, TEAL).pack(fill="x", pady=(4, 0))
        note = ("These trims will run after the current queue. The end can vary by a few frames."
                if self.active or self.waiting else "Each video starts at zero. The end can vary by a few frames.")
        label(box, note, 14, MUTED).pack(fill="x", pady=(4, 13))
        table_box = panel(box)
        table_box.pack(fill="both", expand=True)
        self.summary = table(table_box, [("File name", 260), ("Keep until", 112),
                                         ("Est. output", 108), ("Est. reduction", 123)], False)
        for v in jobs:
            self.summary.insert("", "end", iid=str(id(v)))
        options = tk.Frame(box, bg=WHITE)
        options.pack(fill="x", pady=(14, 7))
        allow = all(v.can_replace for v in jobs)
        for value, name in [(False, "Save separate copies"), (True, "Replace originals permanently")]:
            tk.Radiobutton(options, text=name, value=value, variable=self.replace, command=self.review_update,
                           font=font(15, True), fg=RED if value else INK, bg=WHITE, activebackground=WHITE,
                           state="disabled" if value and not allow else "normal", cursor="hand2").pack(side="left", padx=(0, 18))
        self.review_note = label(box, "", 13, MUTED, wraplength=680, justify="left")
        self.review_note.pack(fill="x")
        self.review_space = label(box, "", 13, MUTED)
        self.review_space.pack(fill="x", pady=5)
        actions = tk.Frame(box, bg=WHITE)
        actions.pack(fill="x", pady=(9, 0))
        self.save_btn = button(actions, "Save copies", self.start, "teal", 19)
        self.save_btn.unbind("<Enter>")
        self.save_btn.unbind("<Leave>")
        self.save_btn.pack(side="right")
        button(actions, "Back", self.dismiss).pack(side="right", padx=10)
        self.review_update()

    def review_update(self):
        jobs = self.review_jobs
        replace = self.replace.get()
        for v in jobs:
            est = v.estimate
            self.summary.item(str(id(v)), values=("  " + self.display_name(v),
                              label_time(v.cut), media.size(est) if est else "—",
                              media.size(v.bytes-est) if est else "—"))
        if replace:
            msg = "This permanently removes the footage after each cut. There is no Recycle Bin copy. Completed replacements cannot be undone."
        else:
            msg = "Copies go beside the originals with “.trimmed” in the name. Existing files will be left untouched."
            if not all(v.can_replace for v in jobs):
                msg += " Linked files and other formats require copies. Other formats are saved as MKV."
        self.review_note.config(text=msg, fg=RED if replace else MUTED)
        message = "Allow temporary space for the kept footage."
        if all(v.estimate for v in jobs):
            required = (max if replace else sum)(v.estimate for v in jobs)
            diff = sum(v.bytes - v.estimate for v in jobs)
            message = f"Allow about {media.size(required)} of free space.  "
            message += f"Replacing could free {media.size(diff)}." if replace else "Keeping both versions uses extra space."
        self.review_space.config(text=message)
        text = "Replace originals" if replace else "Save copies"
        if self.active or self.waiting:
            text = "Queue replacements" if replace else "Queue copies"
        self.save_btn.config(text=text,
                             bg=RED if replace else TEAL, activebackground=RED if replace else DARK)

    def dismiss(self):
        self.reviewing = False
        self.dialog.grab_release()
        self.dialog.destroy()

    def start(self):
        if not self.reviewing or self.prune_queue():
            return
        jobs, replace = self.review_jobs, self.replace.get()
        if replace and not messagebox.askyesno(
                "Replace original videos?", f"Permanently shorten {len(jobs)} original video{'s' if len(jobs) != 1 else ''} at the paths shown?\n\n"
                "This cannot be undone. Each file will be replaced only after its new copy passes the checks.",
                parent=self.dialog, icon="warning", default="no"):
            return
        self.dismiss()
        if not self.active and not self.waiting:
            self.completed = self.failed = self.saved_bytes = 0
        for v in jobs:
            if v not in self.drafts or self.locked(v):
                continue
            self.drafts.pop(v)
            self.waiting[v] = replace
            v.status = "Waiting"
            v.detail = ""
            self.update_row(v)
        self.dispatch()
        self.footer()
        if self.current in self.waiting:
            self.seek()

    def export_for(self, video):
        if self.active is video:
            return self.active_export
        plan = self.waiting.get(video)
        return plan if isinstance(plan, Export) else None

    def reserved(self, path):
        return path in (self.destination, self.file_destination) or any(
            path == (mode.destination if isinstance(mode, Export) else v.path if mode else v.copy)
            for v, mode in self.waiting.items())

    def queue_export(self, video, plan):
        if (self.closing or self.locked(video) or video in self.waiting or video.cut
                or self.by_id.get(str(id(video))) is not video):
            raise ValueError("Finish or unqueue the current work on this recording first.")
        plan.validate(video)
        if self.reserved(plan.destination):
            raise ValueError("That name is reserved for another job. Choose a different name.")
        if not self.active and not self.waiting:
            self.completed = self.failed = self.saved_bytes = 0
        self.waiting[video] = plan
        video.status, video.detail = "Export queued", ""
        self.update_row(video)
        self.selection()
        self.dispatch()
        self.footer()
        self.editor.refresh()

    def stop_export(self, video):
        if video is self.active and self.active_export:
            self.stop.set()
            self.show_elapsed(force=True)
            self.cancel_btn.config(text="Stopping…", state="disabled")
        elif isinstance(self.waiting.get(video), Export):
            self.remove([video])
            self.editor.refresh()

    def dispatch(self):
        """The only place allowed to start a trim or clip export. Called on the Tk thread."""
        if (self.active or not self.waiting or self.closing or self.confirming or self.in_menu):
            return
        v = next(iter(self.waiting))
        replacing = self.waiting[v]
        plan = replacing if isinstance(replacing, Export) else None
        target = plan.destination if plan else v.path if replacing else v.copy
        if (target == self.file_destination or v.path == self.file_destination or
                (self.file_video and (target == self.file_video.path or self.same_file(v, self.file_video)))):
            # A move or recycle on this row must settle before we can use its path.
            return
        self.waiting.pop(v)
        self.active, self.destination = v, target
        self.active_export = plan
        self.stop = threading.Event()
        self.file_progress = FileProgress(time.monotonic())
        self.running_name.config(text=middle(v.path.name, 36))
        title = "Exporting clips" if plan else "Trimming  ·  " + ("Replace" if replacing else "Copy")
        self.running_title.config(text=title)
        self.cancel_btn.config(state="normal", text="Stop export" if plan else "Stop trims",
                               command=(lambda: self.stop_export(v)) if plan else self.cancel)
        self.trim_bar.pack(before=self.list_header, fill="x")
        self.on_progress(1, 0)
        v.status = "Exporting" if plan else "Trimming"
        self.update_row(v)
        if not self.editable():
            self.selection()
        self.footer()
        # The worker ends before another is dispatched. Edits to other rows
        # cannot change this worker's timestamp, save mode or cancellation flag.
        if plan:
            self.editor.refresh()
            background(run_export, snapshot(v), plan, self.stop, self.send)
        else:
            if self.editor.video is v:
                self.show_library()
            background(run_batch, [snapshot(v)], replacing, self.stop, self.send)

    def on_begin(self, job, number, total):
        self.show_elapsed(force=True)

    def elapsed(self):
        return int(time.monotonic() - self.file_progress.started)

    def show_elapsed(self, force=False):
        # Tick even when FFmpeg has not sent another progress report.
        seconds = self.elapsed()
        if force or seconds != self.last_tick:
            self.last_tick = seconds
            status = "Stopping…" if self.stop.is_set() else self.trim_status
            self.eta.config(text=f"Elapsed {label_time(seconds)}   ·   {status}")
            self.editor.tick()

    def on_progress(self, number, fraction):
        self.trim_status = self.file_progress.update(time.monotonic(), fraction)
        self.progress["value"] = 100 * self.file_progress.fraction
        self.show_elapsed(force=True)

    def insert_copy(self, dest, actual, stat, tracks):
        # Add the new row without rebuilding the tree. Rebuilding can drop
        # selection, scroll position and a half-entered time for another video.
        if any(v.path == dest for v in self.videos):
            return
        new = Video(dest, stat, actual, 0, tracks, status="New copy")
        self.videos.append(new)
        key = str(id(new))
        self.by_id[key] = new
        if self.filter.get().casefold() not in self.display_name(new).casefold():
            return
        self.empty.place_forget()
        source_key = str(id(self.active))
        index = self.view.index(source_key)+1 if self.view.exists(source_key) else len(self.view.get_children())
        self.view.insert("", index, iid=key)
        self.update_row(new, index)
        self.count.config(text=f"Videos   {len(self.view.get_children())}")

    def on_done(self, job, dest, actual, written, replace):
        v = self.active
        v.status = "Replaced" if replace else "Saved"
        v.cut, v.estimate = 0, None
        v.detail = (f"{v.status} {middle(dest.name, 26)}  ·  {media.size(written)}\n"
                    f"Length {label_time(actual)}   ·   Elapsed {label_time(self.elapsed())}")
        try:
            stat = dest.stat()
            if replace:
                v.before, v.duration, v.start = stat, actual, 0
            elif self.in_folder(dest):
                self.insert_copy(dest, actual, stat, job.tracks)
        except OSError:
            v.detail += "  ·  Refresh the folder."
        self.update_row(v)

    def on_export_result(self, result, error, stopped):
        v, dest = self.active, self.destination
        if result is not None:
            actual, written, tracks = result
            v.status = "Exported"
            v.detail = f"Saved {middle(dest.name, 32)}  ·  {label_time(actual)}  ·  {media.size(written)}"
            try:
                if self.in_folder(dest):
                    self.insert_copy(dest, actual, dest.stat(), tracks)
            except OSError:
                v.detail += "  ·  Refresh the folder."
        else:
            v.status = "Stopped" if stopped else "Failed"
            v.detail = " ".join(error.split())
        self.update_row(v)
        project = self.editor.projects.get(media.fingerprint(v.before))
        if project is not None:
            project.result = v.detail
            if result:
                project.exported = (self.active_export.clips, self.active_export.transition)
                if project.exported != (tuple(project.clips), project.transition):
                    project.result = "Export saved. Your latest edits are still unsaved."
        self.on_finished(int(result is not None), int(bool(error) and not stopped), 0, False, stopped)
        if self.closing:
            return
        self.editor.refresh()
        if not self.active:
            self.note.config(text=middle(v.detail, 75))
        if error and not stopped:
            messagebox.showerror("Export failed", error, parent=self.root)

    def on_failed(self, job, message):
        v = self.active
        v.status, v.detail = "Failed", message
        self.drafts[v] = None
        self.update_row(v)

    def on_stopped(self, job):
        v = self.active
        v.status = "To review"
        self.drafts[v] = None
        self.update_row(v)

    def on_finished(self, complete, failed, savings, replace, stopped):
        previous = self.active
        self.active = self.destination = self.active_export = None
        self.completed += complete
        self.failed += failed
        if replace:
            self.saved_bytes += savings
        if self.closing:
            self.finish_exit()
            return
        if not previous.cut and not self.in_folder(previous.path) and previous is not self.editor.video:
            self.forget([previous])
        if previous in self.selected:
            self.selection()
        self.trim_bar.pack_forget()
        self.disk_space()
        self.footer()
        self.dispatch()
        if not self.active and not self.waiting:
            result = "Stopped" if stopped else "Finished"
            self.headline.config(text=f"{result}   ·   {self.completed} completed   ·   {len(self.drafts)} to review")
            details = []
            if self.failed:
                details.append(f"{self.failed} failed. Select a failed row to see why.")
            if self.saved_bytes:
                details.append(f"Freed {media.size(self.saved_bytes)}.")
            if self.drafts:
                details.append("Review pending cuts to run them.")
            if not details:
                details.append("Copies saved beside the originals." if self.completed else "No files changed.")
            self.note.config(text=" ".join(details))
        self.check_missing(True)

    def cancel(self):
        # Keep every unfinished cut, but require fresh confirmation to resume.
        for video, mode in self.waiting.items():
            if isinstance(mode, Export):
                video.status = "Ready" if video.can_replace else "Copy only"
                self.update_row(video)
                continue
            self.drafts[video] = None
            video.status = "To review"
            self.update_row(video)
        self.waiting.clear()
        self.refresh_tab()
        self.editor.refresh()
        if self.active:
            self.stop.set()
            self.show_elapsed(force=True)
            self.cancel_btn.config(state="disabled", text="Stopping…")
        self.footer()

    def finish_exit(self):
        if self.closing and not self.busy:
            self.stop_scan.set()
            self.root.destroy()

    def close(self):
        if self.closing or self.confirming:
            return
        self.pause()
        if self.busy or self.waiting or self.editor.has_unsaved():
            self.confirming = True
            try:
                running = self.busy or self.waiting
                prompt = ("Stop remaining work and exit? Completed files will stay. Clip lists are kept only in this session."
                          if running else "Exit and discard unexported clip selections? Your video files will stay as they are.")
                if not messagebox.askyesno("Stop and exit?" if running else "Discard clip selections?", prompt,
                        icon="warning", default="no", parent=self.root):
                    return
                self.closing = True
                self.cancel()
                if self.file_task == "Moving":
                    self.stop_moving()
            finally:
                self.confirming = False
                self.dispatch()
        self.closing = True
        self.finish_exit()


if __name__ == "__main__":
    window = tk.Tk()
    app = App(window)
    if len(sys.argv) > 1:
        app.path.set(sys.argv[1])
        window.after(80, app.load)
    window.mainloop()

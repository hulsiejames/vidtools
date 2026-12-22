"""Local clip export snapshots. Recovery never reuses an output path."""

from datetime import datetime
import json
import os
from pathlib import Path
import tkinter as tk
from tkinter import messagebox, ttk
from uuid import uuid4

from clip_export import Clip, EXPORT_MODES
import trim_mkv as media
from video_ui import BG, INK, MUTED, WHITE, button, field, font, label


def timestamp():
    return datetime.now().astimezone().isoformat(timespec="seconds")


class ExportHistory:
    MAX_BYTES = 1024 * 1024

    def __init__(self):
        base = os.environ.get("LOCALAPPDATA")
        self.path = Path(base) / "Video Trimmer" / "exports.log" if base else None

    def start(self, video, plan):
        entry = {
            "id": uuid4().hex, "time": timestamp(), "status": "Started",
            "source": str(video.path), "destination": str(plan.destination),
            "fingerprint": list(media.fingerprint(video.before)),
            "in_out": [[media.clock(c.start/1000), media.clock(c.end/1000)] for c in plan.clips],
            "transition": plan.transition, "total": media.clock(plan.duration/1000),
        }
        self.append(entry)
        return entry

    def finish(self, entry, status, detail):
        return self.append(dict(entry, time=timestamp(), status=status, detail=detail))

    def append(self, entry):
        if not self.path:
            return False
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            if self.path.exists() and self.path.stat().st_size >= self.MAX_BYTES:
                self.path.replace(self.path.with_suffix(".log.1"))
            with self.path.open("a", encoding="utf-8") as log:
                log.write(json.dumps(entry, ensure_ascii=False) + "\n")
            return True
        except (OSError, ValueError):
            # A locked or full log must never abort a render or jam the queue.
            return False

    def records(self):
        """Show the last event of each attempt, including interrupted ones."""
        if not self.path:
            return []
        rows, seen = [], set()
        for path in (self.path, self.path.with_suffix(".log.1")):
            try:
                lines = path.read_bytes().splitlines()
            except OSError:
                continue
            for line in reversed(lines):
                try:
                    row = json.loads(line)
                    fields = ("time", "status", "source", "transition", "total")
                    if not isinstance(row, dict) or not all(isinstance(row.get(k), str) for k in fields):
                        continue
                    pairs = row.get("in_out")
                    if not isinstance(pairs, list) or not all(
                            isinstance(pair, list) and len(pair) == 2 and all(isinstance(t, str) for t in pair)
                            for pair in pairs):
                        continue
                    attempt = row.get("id")
                    if attempt:
                        if attempt in seen:
                            continue
                        seen.add(attempt)
                    rows.append(row)
                except (ValueError, TypeError, RecursionError):
                    continue
        return rows


def recover(entry, video):
    """Only restore to the same recording already scanned by the library."""
    if video is None:
        raise ValueError("Open the recording's folder in Videos, then try again.\n\n" + entry["source"])
    if not video.tracks or video.duration <= 0:
        raise ValueError("The recording isn't ready. Wait for its details or refresh the folder.")
    fingerprint = entry.get("fingerprint")
    if (video.path != Path(entry["source"]) or fingerprint != list(media.fingerprint(video.before))
            or fingerprint != list(media.fingerprint(video.path.stat()))):
        raise ValueError("The recording has changed. Your current clips were left alone.")
    try:
        if entry["transition"] not in EXPORT_MODES or not entry["in_out"]:
            raise ValueError()
        clips = []
        for start, end in entry["in_out"]:
            clip = Clip(round(media.timestamp(start, allow_zero=True)*1000), round(media.timestamp(end)*1000))
            clip.validate(round(video.duration*1000))
            clips.append(clip)
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError):
        raise ValueError("The saved clip list or export mode is invalid.") from None
    return clips


class ExportLog(tk.Toplevel):
    def __init__(self, app):
        super().__init__(app.root, bg=BG, padx=16, pady=14)
        self.app = app
        self.title("Export log")
        self.transient(app.root)
        self.minsize(660, 460)
        self.rows = app.history.records()
        top = tk.Frame(self, bg=BG)
        top.pack(fill="x")
        label(top, "Clip exports", 19, INK, True).pack(side="left")
        self.find = tk.StringVar(self)
        search = field(top, self.find)
        search.configure(width=24)
        search.pack(side="right")
        label(top, "Find recording or status", 13, MUTED).pack(side="right", padx=8)

        table = tk.Frame(self, bg=BG)
        table.pack(fill="both", expand=True, pady=10)
        columns = ("When", "Status", "Recording", "Total")
        self.view = ttk.Treeview(table, columns=columns, show="headings", height=5, selectmode="browse")
        for name, width in zip(columns, (165, 105, 350, 120)):
            self.view.heading(name, text=name, anchor="w")
            self.view.column(name, width=width, stretch=name == "Recording")
        scroll = ttk.Scrollbar(table, command=self.view.yview)
        scroll.pack(side="right", fill="y")
        self.view.configure(yscrollcommand=scroll.set)
        self.view.pack(fill="both", expand=True)

        info = tk.Frame(self, bg=WHITE)
        info.pack(fill="both", expand=True)
        self.detail = tk.Text(info, wrap="word", height=9, width=48, font=font(), fg=INK,
                              padx=10, pady=6, relief="flat", state="disabled")
        scroll = ttk.Scrollbar(info, command=self.detail.yview)
        scroll.pack(side="right", fill="y")
        self.detail.configure(yscrollcommand=scroll.set)
        self.detail.pack(fill="both", expand=True)
        bottom = tk.Frame(self, bg=BG)
        bottom.pack(fill="x", pady=(12, 0))
        self.restore = button(bottom, "Restore clips", self.apply, "teal")
        self.restore.pack(side="right")
        button(bottom, "Close", self.destroy).pack(side="right", padx=10)
        label(bottom, "Saved on this PC. Open the source folder in Videos to restore.", 13, MUTED).pack(side="left")
        self.view.bind("<<TreeviewSelect>>", self.describe)
        self.find.trace_add("write", self.populate)
        self.bind("<Escape>", lambda _: self.destroy())
        self.populate()
        self.grab_set()
        search.focus_set()

    def populate(self, *_):
        self.view.delete(*self.view.get_children())
        needle = self.find.get().strip().casefold()
        for i, row in enumerate(self.rows):
            if needle in (row["source"] + " " + row["status"]).casefold():
                self.view.insert("", "end", iid=str(i), values=(
                    row["time"][:19].replace("T", " "), row["status"], Path(row["source"]).name, row["total"]))
        items = self.view.get_children()
        if items:
            self.view.selection_set(items[0])
        self.describe()

    def selected(self):
        selection = self.view.selection()
        return self.rows[int(selection[0])] if selection else None

    def describe(self, event=None):
        row = self.selected()
        self.restore.configure(state="normal" if row else "disabled")
        if row:
            lines = [row["source"]]
            if row.get("destination"):
                lines.append(f"Output   {row['destination']}")
            lines.append(f"Export mode   {row['transition']}")
            if row.get("detail"):
                lines.append(f"{row['detail']}")
            lines.extend(f"{i}.   {a}  –  {b}" for i, (a, b) in enumerate(row["in_out"], 1))
        else:
            lines = ["No matching exports." if self.rows else "No clip exports logged yet."]
        self.detail.configure(state="normal")
        self.detail.delete("1.0", "end")
        self.detail.insert("1.0", "\n".join(lines))
        self.detail.yview_moveto(0)
        self.detail.configure(state="disabled")

    def apply(self):
        row = self.selected()
        if row:
            try:
                if self.app.restore_export(row, self):
                    self.destroy()
            except (OSError, ValueError) as error:
                messagebox.showerror("Cannot restore clips", str(error), parent=self)

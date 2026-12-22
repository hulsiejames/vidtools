"""Tk playback controls shared by the library and the clip editor."""

import tkinter as tk

from video_playback import Playback
from video_ui import MUTED, RED, TEAL, button


class PlaybackView:
    """Each view owns its playhead and still frames. Only the mute setting is shared."""

    def __init__(self, root, mute_state=None):
        self.root = root
        self.mute_state = mute_state if mute_state is not None else tk.BooleanVar(root)
        self.player = self.play_tick = self.resize_tick = None
        self.resume_pending = False
        self.resume_tick = None
        self.space_down = self.at_end = self.awaiting_frame = False

    def playback_buttons(self, parent):
        self.play_btn = button(parent, "▶  Play", self.toggle_play, "teal", 5, 2)
        self.play_btn.configure(width=8)
        self.play_btn.pack(side="right")
        self.mute_btn = button(parent, "Mute", self.toggle_mute, padx=4, pady=2)
        self.mute_btn.configure(width=7)
        self.mute_btn.pack(side="right", padx=6)
        self.mute_state.trace_add("write", self.update_mute)
        self.update_mute()

    def bind_playback(self, timeline, hint, *widgets):
        self.play_focus = timeline
        self.play_hint = hint
        self.screen.bind("<Button-1>", self.toggle_play)
        # Bind before Treeview handles Space. Leave unrelated inputs alone.
        for widget in (timeline, self.screen, self.play_btn, *widgets):
            widget.bind("<KeyPress-space>", self.play_key)
            widget.bind("<KeyRelease-space>", self.release_space)
            widget.bind("<FocusOut>", self.release_space, add="+")

    def enable_playback(self, video):
        self.has_audio = bool(video and any(kind == "audio" for kind, _ in video.tracks))
        self.play_btn.config(state="normal" if video else "disabled")
        self.mute_btn.config(state="normal" if self.has_audio else "disabled")
        self.screen.config(cursor="hand2" if video else "")

    def play_key(self, event):
        if event.state & (0x04 | 0x20000):  # Preserve Ctrl+Space and Alt shortcuts.
            return
        if not self.space_down:
            self.space_down = True
            self.toggle_play(event)
        return "break"

    def release_space(self, event):
        self.space_down = False

    @property
    def muted(self):
        return self.mute_state.get()

    def toggle_mute(self):
        self.mute_state.set(not self.muted)
        self.play_focus.focus_set()

    def update_mute(self, *_):
        self.mute_btn.config(text="Unmute" if self.muted else "Mute")
        if self.player:
            self.player.muted = self.muted

    def toggle_play(self, event=None):
        if self.play_btn["state"] == "disabled":
            return
        if event is None or event.type == tk.EventType.ButtonPress:
            self.play_focus.focus_set()
        if self.playing:
            self.pause()
        else:
            self.start_playback()

    @property
    def playing(self):
        return self.player is not None or self.resume_pending

    def resume_after_seek(self, *, hold=False):
        """Keep Play active while dragging, without opening a decoder per pixel."""
        self.resume_pending = self.awaiting_frame = True
        self.play_btn.config(text="Ⅱ  Pause")
        self.play_hint.config(fg=TEAL, text="Seeking…")
        if not hold:
            self.finish_seek()

    def finish_seek(self, event=None):
        if self.resume_pending and not self.resume_tick:
            # Coalesce repeated arrow keys and quick button presses.
            self.resume_tick = self.root.after(90, self.resume_playback)

    def resume_playback(self):
        self.resume_tick = None
        self.pause(refresh=False)
        self.start_playback()

    def play_from(self, path, seconds):
        self.awaiting_frame = True
        self.player = Playback(path, seconds, self.preview_size(), self.has_audio, self.muted)
        self.play_btn.config(text="Ⅱ  Pause")
        self.play_hint.config(fg=TEAL, text="Click the preview or press Space to pause.")
        self.show_playback()

    def resize_playback(self):
        if self.resize_tick:
            self.root.after_cancel(self.resize_tick)
        self.resize_tick = self.root.after(180, self.resize_player)

    def resize_player(self):
        self.resize_tick = None
        if self.player and self.player.size != self.preview_size():
            self.pause(refresh=False)
            self.start_playback()

    def show_playback(self):
        self.play_tick = None
        player = self.player
        if player.frames:
            seconds, data = player.frames.pop()
            self.playback_frame(seconds, data)
            self.awaiting_frame = False
        if player.finished and not player.frames:
            self.pause()
            if player.failed:
                self.play_hint.config(fg=RED, text="Cannot play from here. Try an earlier time.")
                self.playback_failed()
            else:
                self.at_end = True
                self.play_hint.config(fg=MUTED, text="End of video. Press Space to replay from the start.")
            return
        if player.audio_failed:
            player.audio_failed = False
            self.play_hint.config(fg=MUTED, text="Audio unavailable. Click the preview or press Space to pause.")
        self.play_tick = self.root.after(12, self.show_playback)

    def pause(self, *, refresh=True):
        if not self.playing:
            return
        if self.player:
            self.player.cancel()
        self.player = None
        self.resume_pending = False
        for tick in (self.play_tick, self.resize_tick, self.resume_tick):
            if tick:
                self.root.after_cancel(tick)
        self.play_tick = self.resize_tick = self.resume_tick = None
        self.play_btn.config(text="▶  Play")
        if refresh:
            # A quick pause can beat the first decoded frame or a pending resize.
            stale = (self.awaiting_frame or not self.image or
                     self.preview_size() != (self.image.width(), self.image.height()))
            self.playback_paused(stale)

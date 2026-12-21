"""Bounded, read-only FFmpeg preview. Only the UI thread touches Tk."""

from collections import deque
from contextlib import contextmanager
import ctypes as ct
import os
import subprocess
import threading
import time

import trim_mkv as media
from video_jobs import preview_filter


FPS = 25
RATE = 48000
CHUNK = RATE * 4 // FPS  # 40 ms of 16-bit stereo PCM


class _WaveFormat(ct.Structure):
    _fields_ = [("format", ct.c_ushort), ("channels", ct.c_ushort), ("rate", ct.c_uint),
                ("bytes_per_sec", ct.c_uint), ("align", ct.c_ushort), ("bits", ct.c_ushort),
                ("extra", ct.c_ushort)]


class _WaveHeader(ct.Structure):
    _fields_ = [("data", ct.c_char_p), ("length", ct.c_uint), ("recorded", ct.c_uint),
                ("user", ct.c_size_t), ("flags", ct.c_uint), ("loops", ct.c_uint),
                ("next", ct.c_void_p), ("reserved", ct.c_size_t)]


class Speaker:
    """WinMM owns each PCM buffer until WHDR_DONE or waveOutReset."""

    def __init__(self):
        if os.name != "nt":
            raise OSError("Windows audio unavailable")
        self.api = ct.WinDLL("winmm")
        self.device = ct.c_void_p()
        self.pending = deque()
        fmt = _WaveFormat(1, 2, RATE, RATE * 4, 4, 16, 0)
        if self.api.waveOutOpen(ct.byref(self.device), -1, ct.byref(fmt), 0, 0, 0):
            raise OSError("No playback device")

    def release(self):
        header = self.pending.popleft()
        self.api.waveOutUnprepareHeader(self.device, ct.byref(header), ct.sizeof(header))

    def write(self, data, stop):
        if len(self.pending) >= 3:
            while not self.pending[0].flags & 1:  # WHDR_DONE
                if stop.wait(.004):
                    return
            self.release()
        # Keep the header (and its backing Python bytes) alive during playback.
        header = _WaveHeader(data, len(data))
        if self.api.waveOutPrepareHeader(self.device, ct.byref(header), ct.sizeof(header)):
            raise OSError("Cannot prepare audio")
        self.pending.append(header)
        if self.api.waveOutWrite(self.device, ct.byref(header), ct.sizeof(header)):
            raise OSError("Cannot play audio")

    def drain(self, stop):
        while self.pending and not self.pending[-1].flags & 1:
            if stop.wait(.004):
                break

    def close(self):
        self.api.waveOutReset(self.device)
        while self.pending:
            self.release()
        self.api.waveOutClose(self.device)


class Playback:
    """One seek or resume. A slow UI can only fall behind by one pending image."""

    def __init__(self, path, seconds, size, audio, muted=False):
        self.path, self.seconds, self.size = path, seconds, size
        self.muted = muted
        self.audio_failed = self.failed = self.finished = False
        self.frames = deque(maxlen=1)
        self.stop = threading.Event()
        self.started = threading.Event()
        self.lock = threading.Lock()
        self.processes = set()
        if audio:
            threading.Thread(target=self._audio, daemon=True).start()
        threading.Thread(target=self._video, daemon=True).start()

    @contextmanager
    def _decoder(self, *options):
        cmd = [media.tool("ffmpeg"), "-nostdin", "-v", "error", "-filter_threads", "2",
               "-ss", f"{self.seconds:.3f}", "-threads", "2", *media.input_options(self.path),
               "-i", str(self.path), *options, "pipe:1"]
        with subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, creationflags=media.NO_WINDOW) as process:
            with self.lock:
                self.processes.add(process)
                if self.stop.is_set():
                    process.kill()
            try:
                yield process
            finally:
                with self.lock:
                    if process.poll() is None:
                        process.kill()
                    self.processes.discard(process)

    def cancel(self):
        self.stop.set()
        self.started.set()
        # Interrupt pending pipe reads, including a seek deep into a large MKV.
        with self.lock:
            for process in self.processes:
                if process.poll() is None:
                    process.kill()

    def _video(self):
        w, h = self.size
        header = f"P6\n{w} {h}\n255\n".encode("ascii")
        filters = f"fps={FPS}:start_time=0," + preview_filter(w, h)
        try:
            with self._decoder("-map", "0:V:0", "-vf", filters, "-pix_fmt", "rgb24",
                               "-threads:v", "1", "-f", "rawvideo") as process:
                index = 0
                while not self.stop.is_set():
                    data = process.stdout.read(w * h * 3)
                    if len(data) != w * h * 3:
                        self.failed = not self.stop.is_set() and (not index or bool(process.wait()))
                        break
                    if not index:
                        self.origin = time.monotonic()
                        self.started.set()
                    delay = self.origin + index / FPS - time.monotonic()
                    if self.stop.wait(max(0, delay)):
                        break
                    self.frames.append((self.seconds + index / FPS, header + data))
                    index += 1
        except (OSError, RuntimeError):
            self.failed = True
        finally:
            self.finished = True
            self.cancel()

    def _audio(self):
        # Separate pipes allow video-only files and PCs without a sound device.
        speaker = None
        try:
            speaker = Speaker()
            if self.stop.is_set():
                return
            with self._decoder("-map", "0:a:0", "-af", "aresample=async=1:first_pts=0",
                               "-ac", "2", "-ar", str(RATE), "-f", "s16le") as process:
                index = 0
                while not self.stop.is_set():
                    data = process.stdout.read(CHUNK)
                    if not data:
                        if not self.stop.is_set():
                            self.audio_failed = bool(process.wait())
                            speaker.drain(self.stop)
                        break
                    self.started.wait()
                    if self.stop.is_set():
                        break
                    # Drop stale audio after a slow seek or device stall.
                    if self.origin + (index + 1) / FPS > time.monotonic():
                        speaker.write(bytes(len(data)) if self.muted else data, self.stop)
                    index += 1
        except (OSError, RuntimeError):
            self.audio_failed = True
        finally:
            if speaker:
                speaker.close()

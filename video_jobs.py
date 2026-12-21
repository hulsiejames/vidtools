"""File and media operations for Video Trimmer. No Tk calls in worker threads."""

from dataclasses import dataclass
import math
import os
from pathlib import Path
import subprocess

import trim_mkv as media


EXTENSIONS = set(media.NATIVE) | {
    ".avi", ".flv", ".f4v", ".wmv", ".asf", ".mpg", ".mpeg", ".ts", ".mts", ".m2ts",
    ".vob", ".3gp", ".3g2", ".ogv", ".mxf", ".m2v", ".divx", ".mpe", ".m2p", ".mod",
    ".tod", ".rm", ".rmvb", ".qt", ".mkv3d", ".hevc", ".h264", ".h265", ".dv", ".wtv",
}


def label_time(seconds):
    return media.clock(seconds).removesuffix(".000")


class FileProgress:
    """Estimate remaining time from this file's measured progress, in seconds."""
    def __init__(self, now):
        self.started = self.previous = now
        self.fraction = self.speed = 0.0

    def update(self, now, fraction):
        fraction = max(self.fraction, min(1.0, fraction))
        dt = now - self.previous
        if dt > 0 and fraction > self.fraction:
            rate = (fraction - self.fraction) / dt
            weight = 1.0 - math.exp(-dt / 3.0)
            self.speed = (self.speed + weight * (rate - self.speed)) if self.speed else rate
            self.previous, self.fraction = now, fraction
        percent = int(self.fraction * 100)
        if self.fraction >= .99:
            return f"{percent}%   ·   Finishing…"
        elapsed = now - self.started
        if elapsed < .55 or not self.speed:
            return f"{percent}%   ·   Calculating ETA…"
        average = self.fraction / elapsed
        # Limit the influence of a burst of cached reads at the start.
        speed = .5 * average + .5 * min(self.speed, 2 * average)
        remaining = max(1, math.ceil((1 - self.fraction) / speed))
        return f"{percent}%   ·   ETA  {label_time(remaining)}"


@dataclass(eq=False)
class Video:
    path: Path
    before: os.stat_result
    duration: float = 0
    start: float = 0
    tracks: object = None
    cut: float = 0
    estimate: int | None = None
    status: str = "Reading..."
    detail: str = ""

    @property
    def copy(self):
        ext = self.path.suffix.lower()
        if ext in media.NATIVE:
            return self.path.with_suffix(".trimmed" + ext)
        return self.path.with_name(self.path.name + ".trimmed.mkv")

    @property
    def can_replace(self):
        return self.path.suffix.lower() in media.NATIVE and self.before.st_nlink == 1 and not self.path.is_symlink()

    @property
    def bytes(self):
        return self.before.st_size

    def validate(self, seconds):
        if not self.tracks:
            raise ValueError(f"{self.path.name} is not ready. {self.detail}")
        if seconds <= 0 or (self.duration and seconds >= self.duration):
            end = label_time(self.duration) if self.duration else "the end of the file"
            raise ValueError(f"Choose a time after zero and before {end} for {self.path.name}.")


def scan(folder, recursive, stop, send, known_paths=()):
    """Publish the list before probing, so large folders are usable right away."""
    found, errors = [], []
    for base, folders, names in os.walk(folder, onerror=errors.append):
        if stop.is_set():
            return
        folders[:] = [d for d in folders if not d.startswith(".trim-mkv-")
                      and not os.path.islink(os.path.join(base, d))
                      and not getattr(os.path, "isjunction", os.path.islink)(os.path.join(base, d))]
        for name in names:
            path = Path(base, name)
            # A refresh must not open a queued file again. It can be in the
            # middle of being replaced, and its existing row already has metadata.
            if path.suffix.lower() in EXTENSIONS and path not in known_paths:
                try:
                    found.append(Video(path, path.stat()))
                except OSError as error:
                    errors.append(error)
        if not recursive:
            break
    found.sort(key=lambda v: str(v.path).casefold())
    send("list", found, errors)
    for video in found:
        if stop.is_set():
            break
        try:
            info = media.inspect_video(video.path)
            send("info", video, info, "")
        except Exception as error:
            send("info", video, None, str(error))


def preview_filter(width, height):
    return (f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
            f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:color=0x152237,setsar=1")


def preview_frame(path, seconds, width, height, *, lead=.15):
    """Fetch one frame just before the cut. PPM loads directly into Tk."""
    vf = preview_filter(width, height)
    cmd = [media.tool("ffmpeg"), "-nostdin", "-loglevel", "error", "-ss",
           f"{max(0, seconds - lead):.3f}", "-threads", "2", *media.input_options(path),
           "-i", str(path), "-map", "0:V:0", "-frames:v", "1", "-vf", vf,
           "-c:v", "ppm", "-f", "image2pipe", "pipe:1"]
    try:
        result = subprocess.run(cmd, capture_output=True, timeout=10, creationflags=media.NO_WINDOW)
        return result.stdout if result.returncode == 0 and result.stdout.startswith(b"P6") else None
    except (OSError, subprocess.TimeoutExpired, RuntimeError):
        return None


def run_batch(videos, replace, stop, send):
    """Sequential jobs limit disk contention. A failure affects only that file."""
    complete, failed, savings = 0, 0, 0
    for number, video in enumerate(videos, 1):
        if stop.is_set():
            break
        send("begin", video, number, len(videos))
        try:
            video.validate(video.cut)
            dest = video.path if replace else video.copy
            actual, written = media.trim(
                video.path, dest, video.cut, video.before, video.duration, video.tracks, replace,
                progress=lambda fraction: send("progress", number, fraction), stop=stop)
            savings += video.bytes - written
            complete += 1
            send("done", video, dest, actual, written, replace)
        except media.Cancelled:
            send("stopped", video)
            break
        except Exception as error:
            failed += 1
            send("failed", video, str(error))
    send("finished", complete, failed, savings, replace, stop.is_set())

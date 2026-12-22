"""Non-destructive, seek-based rendering for the clip editor. Times are integer ms."""

from collections import Counter
from dataclasses import dataclass
import os
from pathlib import Path
from tempfile import TemporaryDirectory

import trim_mkv as media


TRANSITIONS = ("Direct cut", "Black · 2 sec", "TV static · 2 sec")
SEPARATE = "Separate MP4s"
EXPORT_MODES = (*TRANSITIONS, SEPARATE)


@dataclass(frozen=True)
class Output:
    path: Path
    duration: float
    size: int
    tracks: Counter


@dataclass(frozen=True)
class Clip:
    start: int
    end: int

    @property
    def length(self):
        return self.end - self.start

    def validate(self, limit):
        if not 0 <= self.start < self.end <= limit:
            raise ValueError("Set In before Out, within this recording.")
        if self.length < 100:
            raise ValueError("Keep at least 0.1 seconds per clip.")


@dataclass(frozen=True)
class Export:
    clips: tuple[Clip, ...]
    transition: str
    destination: Path

    @property
    def separate(self):
        return self.transition == SEPARATE

    @property
    def gap(self):
        return 2000 if self.transition in TRANSITIONS[1:] else 0

    @property
    def duration(self):
        return sum(c.length for c in self.clips) + max(0, len(self.clips)-1) * self.gap

    def validate(self, video):
        if self.transition not in EXPORT_MODES or not self.clips:
            raise ValueError("Add at least one clip and select an export mode.")
        for clip in self.clips:
            clip.validate(round(video.duration * 1000))
        if not self.destination.parent.is_dir():
            raise ValueError("Choose an existing output location.")
        if not self.separate and self.destination.suffix.lower() != ".mp4":
            raise ValueError("Choose a new .mp4 file in an existing folder.")
        if os.path.lexists(self.destination) or self.destination == video.path:
            raise FileExistsError("That file or folder already exists. Choose a new location.")
        if media.fingerprint(video.path.stat()) != media.fingerprint(video.before):
            raise ValueError("The recording changed. Refresh the video list before editing.")


def _command():
    return [media.tool("ffmpeg"), "-hide_banner", "-nostdin", "-nostats", "-loglevel", "error",
            "-xerror", "-n"]


def _segment(source, output, clip, gap, transition, with_audio):
    # Seek at the input, so keeping the last minute of a long recording doesn't
    # require decoding all of the preceding hours. Pad only between clips.
    seconds = clip.length / 1000
    video = ["setpts=PTS-STARTPTS", "scale=ceil(iw/2)*2:ceil(ih/2)*2", "format=yuv420p"]
    if gap:
        static = transition == TRANSITIONS[2]
        color = "gray" if static else "black"
        video.append(f"tpad=stop_mode=add:stop_duration={gap/1000}:color={color}")
        if static:
            video.append(f"noise=c0s=100:c0f=t+u:enable='gte(t,{seconds:.3f}-0.001)'")
    # tpad starts at the decoded stream's end timestamp, which can be several
    # frames past the cut. Keep each part in [0, length) on Matroska's ms clock.
    # The encoder must use the same clock or it can round a frame back over the cut.
    video.extend(["settb=1/1000", f"trim=end_pts={clip.length + gap}"])
    cmd = _command() + ["-ss", f"{clip.start/1000:.3f}", "-t", f"{seconds:.3f}", *media.input_options(source),
                        "-i", str(source), "-map", "0:V:0", "-map_metadata", "-1", "-map_chapters", "-1",
                        "-vf", ",".join(video), "-c:v", "libx264", "-crf", "18", "-preset", "veryfast",
                        "-threads:v", "4", "-bf", "0", "-enc_time_base:v", "1:1000", "-fps_mode", "vfr"]
    if with_audio:
        # Keep separate audio tracks. Only joined exports need lossless
        # intermediate audio to avoid encoder delay at each join.
        length = f"{(clip.length+gap)/1000:.3f}"
        audio = (f"aresample=48000:async=1:first_pts=0,atrim=duration={seconds:.3f},"
                 f"apad=whole_dur={length},atrim=duration={length}")
        cmd += ["-map", "0:a", "-af", audio, "-ac", "2"]
        cmd += ["-c:a", "aac", "-b:a", "192k"] if transition == SEPARATE else ["-c:a", "pcm_s16le"]
    if transition == SEPARATE:
        cmd += ["-movflags", "+faststart"]
    return cmd + [str(output)]


def render(video, plan, progress, stop):
    """Encode in list order and publish the verified MP4 or folder as one unit."""
    def check():
        if stop.is_set():
            raise media.Cancelled()
        if media.fingerprint(video.path.stat()) != media.fingerprint(video.before):
            raise RuntimeError("The source changed during export. Nothing was saved.")

    check()
    plan.validate(video)
    dest = plan.destination
    audio_count = sum(n for (kind, _), n in video.tracks.items() if kind == "audio")
    total = plan.duration / 1000
    # The final pass copies video and encodes audio. Reserve part of the meter for it.
    weight = 1 if plan.separate else (.90 if audio_count else .96)
    with TemporaryDirectory(prefix=".trim-mkv-edit-", dir=dest.parent) as temp:
        folder = Path(temp)
        outputs = []
        if plan.separate:
            folder = folder / "clips"
            folder.mkdir()
            digits = max(3, len(str(len(plan.clips))))
        manifest = folder / "order.txt"
        parts = []
        completed = 0
        for i, clip in enumerate(plan.clips):
            check()
            gap = plan.gap if i+1 < len(plan.clips) else 0
            name = f"Clip {i+1:0{digits}d}.mp4" if plan.separate else f"part{i:05}.mkv"
            part = folder / name
            length = (clip.length + gap) / 1000
            command = _segment(video.path, part, clip, gap, plan.transition, audio_count)
            try:
                media.run_copy(command, length, lambda f: progress(weight * (completed + f*length) / total), stop)
            except RuntimeError as error:
                raise RuntimeError(f"Encoding clip {i+1} of {len(plan.clips)} failed.\n{error}") from error
            check()
            actual, _, tracks = media.inspect_video(part)
            audio_codec = "aac" if plan.separate else "pcm_s16le"
            if (abs(actual - length) > .25 or tracks[("video", "h264")] != 1
                    or tracks[("audio", audio_codec)] != audio_count):
                raise RuntimeError(f"Clip {i+1} could not be read at the requested length. Check its endpoints.")
            if plan.separate:
                outputs.append(Output(dest / name, actual, part.stat().st_size, tracks))
            else:
                # Only generated names enter FFmpeg's concat file syntax.
                parts.append(f"file {part.name}\nduration {length:.3f}\n")
            completed += length
            progress(weight * completed / total)
        check()
        if plan.separate:
            # Stage next to the destination so Stop or a failed clip leaves no
            # partial set. Windows rename also refuses a late name collision.
            if os.path.lexists(dest):
                raise FileExistsError("The output folder already exists. Nothing was saved.")
            os.rename(folder, dest)
            return outputs
        manifest.write_text("".join(parts), encoding="ascii")
        partial = folder / "joined.mp4"
        command = _command() + ["-protocol_whitelist", "file", "-f", "concat", "-safe", "1", "-i", str(manifest),
                                "-map", "0:V:0", "-map", "0:a?", "-c:v", "copy", "-c:a", "aac",
                                "-b:a", "192k", "-movflags", "+faststart", str(partial)]
        try:
            media.run_copy(command, total, lambda f: progress(weight + (1-weight)*f), stop)
        except RuntimeError as error:
            raise RuntimeError(f"Joining clips into MP4 failed.\n{error}") from error
        check()
        actual, _, tracks = media.inspect_video(partial)
        if (abs(actual - total) > .3 or tracks[("video", "h264")] != 1
                or tracks[("audio", "aac")] != audio_count):
            raise RuntimeError("The finished length or tracks failed verification. Nothing was saved.")
        written = partial.stat().st_size
        check()
        if os.name == "nt":
            os.rename(partial, dest)  # Windows refuses an existing name, even in a race.
        else:
            os.link(partial, dest)
        return [Output(dest, actual, written, tracks)]


def run_export(video, plan, stop, send):
    try:
        result = render(video, plan, lambda f: send("progress", 1, f), stop)
    except media.Cancelled:
        send("export_result", None, "Export stopped. Your clip list is still available.", True)
    except Exception as error:
        send("export_result", None, str(error) or "Export failed.", False)
    else:
        send("export_result", result, "", False)

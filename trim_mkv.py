"""Keep the beginning of a finished MKV recording using FFmpeg stream copy."""

import argparse
from collections import Counter
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import threading


NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
NATIVE = {".mkv": "matroska", ".webm": "webm", ".mp4": "mp4", ".m4v": "mp4", ".mov": "mov"}


def input_options(path):
    args = ["-protocol_whitelist", "file"]
    if path.suffix.lower() in (".mkv", ".webm"):
        args += ["-f", "matroska"]
    return args


def timestamp(value, *, allow_zero=False):
    """Accept elapsed seconds, M:SS or H:MM:SS with optional milliseconds."""
    value = value.strip()
    if not re.fullmatch(r"[0-9]+(?::[0-5]?[0-9]){0,2}(?:\.[0-9]{1,3})?", value):
        raise ValueError("Use HH:MM:SS, MM:SS or seconds, e.g. 01:23:45.500.")
    whole, _, fraction = value.partition(".")
    seconds = 0
    for field in whole.split(":"):
        seconds = seconds * 60 + int(field)
    ms = seconds * 1000 + int(fraction.ljust(3, "0"))
    if ms <= 0 and not allow_zero:
        raise ValueError("The cut time must be greater than zero.")
    return ms / 1000


def clock(seconds):
    ms = round(seconds * 1000)
    hours, ms = divmod(ms, 3600000)
    minutes, ms = divmod(ms, 60000)
    seconds, ms = divmod(ms, 1000)
    return f"{hours:02}:{minutes:02}:{seconds:02}.{ms:03}"


def size(n):
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if n < 1024 or unit == "TiB":
            return f"{n:.2f} {unit}" if unit != "B" else f"{n} B"
        n /= 1024


def tool(name):
    binary = name + (".exe" if os.name == "nt" else "")
    bundled = Path(__file__).resolve().parent / "ffmpeg" / binary
    if bundled.is_file():
        return str(bundled)
    found = shutil.which(binary)
    if not found:
        raise RuntimeError(f"Cannot find {binary}. Keep the ffmpeg folder next to this script or install FFmpeg on PATH.")
    return found


def probe(path, *options):
    command = [tool("ffprobe"), "-v", "error", *input_options(path), "-of", "json", *options, str(path)]
    try:
        result = subprocess.run(command, capture_output=True, encoding="utf-8", errors="replace",
                                timeout=30, creationflags=NO_WINDOW)
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f"Timed out reading {path.name}.") from exc
    if result.returncode:
        raise RuntimeError(result.stderr.strip() or f"Cannot read {path.name}.")
    return json.loads(result.stdout)


def inspect_video(path):
    data = probe(path, "-show_entries",
                 "format=duration,start_time:stream=codec_type,codec_name:stream_disposition=attached_pic")
    streams = data.get("streams", [])
    if not any(s.get("codec_type") == "video" and not s.get("disposition", {}).get("attached_pic")
               for s in streams):
        raise ValueError(f"No video track found in {path.name}.")
    tracks = Counter((s.get("codec_type"), s.get("codec_name")) for s in streams)
    info = data.get("format", {})
    return float(info.get("duration", 0)), float(info.get("start_time", 0)), tracks


def estimate_bytes(source, total, target):
    # The offline part may have a very different bitrate. Look for an actual
    # packet near the cut instead of assuming uniform bytes per second.
    try:
        data = probe(source, "-select_streams", "V:0", "-read_intervals",
                     f"{max(0, target):.3f}%+#480", "-show_entries", "packet=pts_time,pos")
        distance, pos = min((abs(float(p["pts_time"]) - target), int(p["pos"]))
                            for p in data.get("packets", []) if "pos" in p and "pts_time" in p)
        if distance < 0.5 and 0 < pos < total:
            return pos
    except (ValueError, RuntimeError):
        pass
    return None


def preview_space(source, total, target):
    pos = estimate_bytes(source, total, target)
    if pos is None:
        print("No reliable size estimate available for this cut.")
    else:
        print(f"Estimated output {size(pos)}. Replacing the original could free about {size(total - pos)}.")


def fingerprint(stat):
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns


class Cancelled(Exception):
    pass


def run_copy(command, cut, progress, stop):
    if progress is None:
        print("Copying tracks without re-encoding...", flush=True)
        if subprocess.run(command).returncode:
            raise RuntimeError("FFmpeg could not finish the trim. Check the recording and free disk space.")
        return

    # Keep stderr separate so a long warning cannot block the progress pipe.
    command[1:1] = ["-progress", "pipe:1", "-stats_period", "0.35"]
    with tempfile.TemporaryFile() as errors, subprocess.Popen(
            command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=errors, creationflags=NO_WINDOW) as child:
        def report():
            for line in child.stdout:
                if line.startswith(b"out_time_us="):
                    value = line.split(b"=", 1)[1].strip()
                    if value.isdigit():
                        progress(min(0.99, int(value) / 1000000 / cut))
        reader = threading.Thread(target=report, daemon=True)
        reader.start()
        while child.poll() is None:
            if stop.wait(0.12):
                child.terminate()
                child.wait()
                break
        reader.join()
        if stop.is_set():
            raise Cancelled()
        if child.returncode:
            errors.seek(max(0, errors.tell() - 1000))
            detail = errors.read().decode("utf-8", "replace").strip()
            raise RuntimeError(detail or "FFmpeg failed. Check the input and free disk space.")


def trim(source, destination, cut, before, duration, tracks, replace, *, progress=None, stop=None):
    if stop is None:
        stop = threading.Event()
    if stop.is_set():
        raise Cancelled()
    if cut <= 0 or (duration and cut >= duration):
        raise ValueError("Choose a time after the start and before the end of this video.")
    if fingerprint(source.stat()) != fingerprint(before):
        raise RuntimeError("This file changed after scanning. Refresh the folder and try again.")
    if replace and (source != destination or source.is_symlink() or before.st_nlink > 1
                    or source.suffix.lower() not in NATIVE):
        raise ValueError("Cannot replace this file. Save a separate copy instead.")
    if not replace and os.path.lexists(destination):
        raise FileExistsError(f"{destination.name} already exists. Move or rename it before retrying.")
    suffix = destination.suffix.lower()
    # Keep the temporary file on the destination volume. Never write into the
    # source, even in replacement mode. A failed copy leaves the source intact.
    with tempfile.TemporaryDirectory(prefix=".trim-mkv-", dir=destination.parent) as tmp:
        partial = Path(tmp) / ("part" + suffix)
        command = [
            tool("ffmpeg"), "-nostdin", "-hide_banner", "-loglevel", "error",
            "-stats" if progress is None else "-nostats",
            "-xerror", "-n", *input_options(source), "-i", str(source),
            "-t", f"{cut:.3f}", "-map", "0", "-map_metadata", "0", "-map_chapters", "0",
            "-c", "copy", "-abort_on", "empty_output",
        ]
        # A subtitle spanning the cut can otherwise extend the MKV for seconds.
        if any(kind == "subtitle" for kind, _ in tracks):
            command += ["-bsf:s", f"setts=duration='min(DURATION,max(0,{cut:.3f}/TB-PTS))'"]
        command += ["-f", NATIVE[suffix], str(partial)]
        run_copy(command, cut, progress, stop)

        actual, _, new_tracks = inspect_video(partial)
        written = partial.stat().st_size
        if new_tracks != tracks:
            raise RuntimeError("Track types or codecs changed. The trim was discarded.")
        # Reordered video frames and whole audio packets can extend past -t.
        if actual <= 0 or abs(actual - cut) > 1:
            raise RuntimeError(f"Unexpected output length ({clock(actual)}). The trim was discarded.")
        if fingerprint(source.stat()) != fingerprint(before):
            raise RuntimeError("The source changed during trimming. Finish recording before running this tool.")
        if stop.is_set():
            raise Cancelled()

        if replace:
            if written >= before.st_size or (duration and actual >= duration):
                raise RuntimeError("The trim would not shorten the file and save space. The original was kept.")
            os.replace(partial, destination)
        elif os.name == "nt":
            # On Windows, rename fails if the destination appeared during copying.
            os.rename(partial, destination)
        else:
            os.link(partial, destination)
    return actual, written


def print_result(destination, actual, written, before, replace):
    print(f"Saved {destination}")
    print(f"Actual length {clock(actual)}. File size {size(written)}.")
    saved = before.st_size - written
    if replace:
        print(f"Replaced the original and reduced the file by {size(saved)}.")
    elif saved > 0:
        print(f"Original kept. Removing it after checking the copy would save {size(saved)} overall.")
    else:
        print("Original kept. The new file is no smaller.")


def main():
    parser = argparse.ArgumentParser(
        description="Keep an MKV from the start to an elapsed time, without re-encoding.",
        epilog="By default, save NAME.trimmed.mkv beside the recording. The end can vary by a few frames. "
               "Allow temporary space for the kept part, even with --replace. Omit the time for prompts.")
    parser.add_argument("video", nargs="?", help="path to a finished .mkv recording")
    parser.add_argument("end", nargs="?", help="HH:MM:SS, MM:SS or seconds, optionally with milliseconds")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("-o", "--output", type=Path, help="save a new .mkv at this path")
    mode.add_argument("--replace", action="store_true", help="permanently replace the original after checks")
    parser.add_argument("--dry-run", action="store_true", help="preview the trim and estimated savings without writing")
    args = parser.parse_args()

    raw = args.video or input("Drop a finished MKV here or enter its path, then press Enter: ").strip().strip('"')
    source = Path(raw).expanduser().absolute()
    if source.suffix.lower() != ".mkv" or not source.is_file():
        raise ValueError(f"Choose an existing .mkv file. Received {source}")
    before = source.stat()
    duration, start, tracks = inspect_video(source)
    length = clock(duration) if duration else "unknown length"
    print(f"{source.name}  |  {length}  |  {size(before.st_size)}")
    cut = timestamp(args.end if args.end is not None else input("Keep up to (HH:MM:SS): "))
    if duration and cut >= duration:
        raise ValueError(f"Choose a time before the end of the recording ({length}).")
    print(f"Keep 00:00:00 to {clock(cut)}. The end can vary by a few frames.", flush=True)
    if args.dry_run or args.end is None:
        preview_space(source, before.st_size, start + cut)
    if args.dry_run:
        print("Preview only. No files changed.")
        return

    if args.end is None and not args.replace and args.output is None:
        print("Both options need free space for the kept part.")
        print("Press Enter for a separate copy. Type REPLACE to permanently remove the rest of the original.")
        choice = input("Enter / REPLACE / Q to cancel: ").strip().upper()
        if choice not in ("", "REPLACE"):
            print("Cancelled. No files changed.")
            return
        args.replace = choice == "REPLACE"

    if args.replace:
        if source.is_symlink() or before.st_nlink > 1:
            raise ValueError("This file is linked. Use a separate copy to avoid replacing a link.")
        destination = source
    else:
        destination = (args.output or source.with_suffix(".trimmed.mkv")).expanduser().absolute()
        if destination.suffix.lower() != ".mkv" or not destination.parent.is_dir():
            raise ValueError("Choose a .mkv output in an existing directory.")
        if os.path.lexists(destination):
            raise ValueError(f"Output already exists. Choose another name with -o. Existing file: {destination}")
    actual, written = trim(source, destination, cut, before, duration, tracks, args.replace)
    print_result(destination, actual, written, before, args.replace)


if __name__ == "__main__":
    try:
        main()
    except (KeyboardInterrupt, EOFError):
        sys.exit("\nCancelled.")
    except (OSError, ValueError, RuntimeError, OverflowError) as error:
        sys.exit(f"Error: {error}")

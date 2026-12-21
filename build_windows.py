"""Build the portable Windows GUI, or fetch only the pinned FFmpeg tools."""

import argparse
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import zipfile


ROOT = Path(__file__).resolve().parent
TOOLS = ROOT / "ffmpeg"
ARCHIVE = "https://github.com/GyanD/codexffmpeg/releases/download/9.1/ffmpeg-9.1-essentials_build.zip"
ARCHIVE_SHA256 = "b9bbbb3acece000cbeec994f856649354e52c773807841e78908374b24d658fd"
FILES = {
    "bin/ffmpeg.exe": "ed8f66cb877087a96f5bbb40a2944f0e764f2ad8870d5cb647360d912e62bc07",
    "bin/ffprobe.exe": "df0199f606faa88e9ad192732a7c3987acfb647663534c297772e17730611a08",
    "LICENSE": "8ceb4b9ee5adedde47b31e975c1d90c73ad27b6b165a1dcd80c7c545eb65b903",
    "README.txt": "693a04eb542211fceb84169b073578311c0fed751d716ff90806e0818c71e780",
}


def sha256(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def check_tools(folder):
    for member, expected in FILES.items():
        path = folder / Path(member).name
        if not path.is_file() or sha256(path) != expected:
            raise SystemExit(f"Missing or different file at {path}. Move the ffmpeg folder aside and retry.")


def prepare_tools():
    if not TOOLS.exists():
        with tempfile.TemporaryDirectory(dir=ROOT) as work:
            archive = Path(work) / "ffmpeg.zip"
            print("Downloading FFmpeg 9.1 essentials for Windows x64...", flush=True)
            with urllib.request.urlopen(ARCHIVE, timeout=90) as response, archive.open("wb") as out:
                shutil.copyfileobj(response, out)
            if sha256(archive) != ARCHIVE_SHA256:
                raise SystemExit("The FFmpeg release archive failed verification.")
            folder = Path(work) / "ffmpeg"
            folder.mkdir()
            with zipfile.ZipFile(archive) as bundle:
                for name in FILES:
                    member = "ffmpeg-9.1-essentials_build/" + name
                    with bundle.open(member) as source, (folder / Path(name).name).open("xb") as out:
                        shutil.copyfileobj(source, out)
            check_tools(folder)
            folder.rename(TOOLS)
    else:
        check_tools(TOOLS)
    print("Verified FFmpeg, FFprobe and accompanying notices.", flush=True)


def build():
    icon = "Video Trimmer.ico"
    python_license = Path(sys.base_prefix) / "LICENSE.txt"
    args = [
        sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--noupx",
        "--windowed", "--onefile", "--name", "Video Trimmer", "--icon", str(ROOT / icon),
        "--specpath", "build", "--add-data", f"{ROOT / icon}{os.pathsep}.",
        "--add-data", f"{python_license}{os.pathsep}licenses/python",
    ]
    for member in FILES:
        source = TOOLS / Path(member).name
        args.extend(["--add-data", f"{source}{os.pathsep}ffmpeg"])
    subprocess.run([*args, str(ROOT / "Video Trimmer.pyw")], cwd=ROOT, check=True)
    binary = ROOT / "dist" / "Video Trimmer.exe"
    print(f"{sha256(binary)}  {binary.name}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tools-only", action="store_true", help="Set up FFmpeg for the source version.")
    if sys.platform != "win32" or sys.maxsize <= 2**32:
        parser.error("Use 64-bit Python on Windows.")
    options = parser.parse_args()
    prepare_tools()
    if not options.tools_only:
        build()

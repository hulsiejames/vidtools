## Video Trimmer for Windows · First public beta

Download **Video-Trimmer-v0.1.0-beta.1-windows-x64.exe** and run it directly. This unsigned, portable build includes Python, Tk, FFmpeg and FFprobe. It can take a few seconds to unpack at startup.

Choose a folder, preview a recording and set **Keep until** to the end of the useful footage. Add the cut to the queue and choose **Review trims**. You can keep previewing and organising files while approved cuts run one at a time.

- Follow elapsed time and ETA per recording.
- Right-click to see properties, move a file to a new or recent folder, or use the Recycle Bin.
- Use the source ZIP for the Python GUI, MKV command-line tool, tests and build script.

**Try separate copies first.** Replacing an original permanently discards the tail. Both modes need space for the trimmed file, and the cut can vary by a few frames. Use finished recordings and keep backups of important files.

The SHA256SUMS file covers the executable, source ZIP and FFmpeg notices. The executable includes unmodified [FFmpeg 9.1 essentials](https://github.com/GyanD/codexffmpeg/releases/tag/9.1) under GPLv3. [Corresponding FFmpeg source archive](https://github.com/FFmpeg/FFmpeg/archive/74e4393595.tar.gz) · [Build details](https://www.gyan.dev/ffmpeg/builds/).

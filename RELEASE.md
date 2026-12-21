## Video Trimmer for Windows · Beta 2

Download **Video-Trimmer-v0.1.0-beta.2-windows-x64.exe** and run it directly. This unsigned, portable build includes Python, Tk, FFmpeg and FFprobe. It can take a few seconds to unpack at startup.

### What's new

- **Watch before you trim.** On **Videos**, move the timeline or enter a timestamp. Click the picture or press **Space** to play and pause. **Keep until** follows playback. An existing queued cut changes only when you choose **Update queue**.
- **Make the preview larger.** Drag the divider left or double-click it to reset the layout.
- **Keep several sections.** Select a recording and open **Clip editor**. Zoom into the filmstrip, mark ranges, reorder clips and export a new MP4. Join clips directly or insert two seconds of silent black or TV static between them.
- **Keep working during exports.** Clip exports and quick trims share the background queue and run one at a time.

### Before editing

The preview plays at 25 fps with the first audio track. **Mute** affects only the preview. Clip lists last until the app closes.

Clip exports leave the original untouched. They encode the first video track as H.264 and each audio track as stereo AAC. Subtitles, chapters, attachments and extra video tracks are omitted. Allow room for intermediate clips and the finished MP4.

**Try separate copies first for quick trims.** Quick trims copy the original streams, so the cut can vary by a few frames. Replacing an original permanently discards the tail. Use finished recordings and keep backups of important files.

The SHA256SUMS file covers the executable, source ZIP and FFmpeg notices. The executable includes unmodified [FFmpeg 9.1 essentials](https://github.com/GyanD/codexffmpeg/releases/tag/9.1) under GPLv3. [Corresponding FFmpeg source archive](https://github.com/FFmpeg/FFmpeg/archive/74e4393595.tar.gz) · [Build details](https://www.gyan.dev/ffmpeg/builds/).

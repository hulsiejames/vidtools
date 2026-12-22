# Video Trimmer

Keep the useful part of a recording and cut off everything after a timestamp. Browse a folder of finished recordings, play a section near each cutoff, and queue trims while another file is being saved. Quick trims use FFmpeg stream copy, preserving the encoded video and audio.

## Windows download

Open [Releases](https://github.com/hulsiejames/vidtools/releases) and download the **Windows x64 .exe** from Beta 2 or later for playback and clip editing. Run it directly. Python, Tk, FFmpeg and FFprobe are bundled. The executable is unsigned and unpacks its tools to a temporary folder when it starts. No installer or network connection is needed to trim files.

## In-app playback

On **Videos**, set the timeline or enter a timestamp, then click the picture, click **Play** or press **Space**. Pause the same way. **Keep until** follows the picture. Choose **Add to queue** or **Update queue** to apply the displayed time. Playing a queued video leaves its saved cutoff alone.

In both previews, click or drag the timeline, use a step button or press the arrow keys with the timeline focused. If the video was playing, it resumes from the new time after buffering. If it was paused, you get a still frame. Press **Space** during a seek to cancel automatic playback.

Both tabs preview the first video and audio tracks at 25 frames per second. **Mute** carries across tabs and affects only the preview. Use **Open in player** for full-rate playback or to choose a different audio track.

## Clip editor

Drag the divider to give the video or clip list up to two-thirds of the width. Double-click it to return to equal widths. With the divider focused, use Left and Right to resize or Home to reset. The timeline stays full width.

Click the picture or press **Space** to play the source recording from the playhead. Press **I** and **O** as you watch to mark a range. Press **Space** again to pause. Playback follows the source timeline through any marked ranges. Your clip order and the **Keep until** time on Videos stay unchanged.

1. Select one video and open **Clip editor**, or right-click its name and choose **Open in clip editor**.
2. Drag across the filmstrip to mark a range. For long recordings, zoom with the wheel, pan with the scrollbar or enter a timestamp and click **Go**. You can also seek to two different places and use **Set in** and **Set out**.
3. Click **Add clip**. Repeat for each section you want to keep. Double-click a row to edit it. Use **Up** and **Down** to change playback order.
4. Choose an **Export mode**. For a single MP4, pick a direct cut, two seconds of black or two seconds of TV static between clips. Both inserts are silent. Click **Export MP4** to choose a new filename.
5. For one file per range, choose **Separate MP4s** instead. Click **Export separately** and choose a parent folder. For a video named `Stream.mkv`, the app creates `Stream clips` with `Clip 001.mp4`, `Clip 002.mp4` and so on in list order. Unselected footage and transitions are skipped. If the folder name is taken, the app adds a number. The original is always kept.

The editor keeps clip lists in memory while you switch tabs and recordings. Exports share the background queue with quick trims. The editor re-encodes the first video stream as H.264 and each audio track as stereo AAC. It leaves out subtitles, attachments, additional video streams and chapters. Allow disk space for the intermediate clips and the finished MP4.

### Recover a clip export

Open the original folder in **Videos**, then click **Export log** on either tab. Search by filename or status, such as `Failed`. Pick an attempt to see its paths, clip times, export mode and any error. **Restore clips** loads those selections into the editor after checking the original recording is unchanged. Review them before exporting again.

Logging starts when a clip export begins. Drafts and jobs still waiting in the queue remain in memory. The log is local text with no video or audio. Windows stores it in `%LOCALAPPDATA%\Video Trimmer\exports.log` and keeps one previous log (`exports.log.1`) when the file reaches 1 MiB. These files contain full paths, so check them before sharing.

## First trim

1. Choose a folder. Select **Include subfolders** to scan nested folders.
2. Select a recording and drag the timeline or enter **Keep until**. For example, `01:23:45` keeps the first hour, 23 minutes and 45 seconds.
3. Select **Add to queue**. Repeat for other recordings, then choose **Review trims**.
4. Start with **Save separate copies**. Check the end of the new file in your video player.

**Replacing an original is permanent.** Each trim needs free space for the kept footage, even in replacement mode. The app checks the output duration, track types and codecs before replacing the original. The cutoff can vary by a few frames. Only use finished recordings and back up important originals.

## Working through a folder

- Drag the divider between the file list and the preview on **Videos**. Double-click it to reset the split. With the divider focused, use the arrow keys to resize or Home to reset.
- Sort or search the list. Use Ctrl or Shift to apply one cutoff to several videos.
- Review more cuts while one trim is running. Approved jobs run one at a time with elapsed time, progress and an ETA for each file. The queue lasts until the window closes.
- Right-click a recording to open it, see Windows properties, move it, create a folder or send it to the Recycle Bin. The menu offers up to 19 immediate subfolders and remembers the last three move destinations.
- MKV, MP4, M4V, MOV and WebM can keep their container. Other recognised formats are copy-only and require tracks compatible with MKV.

The app processes recordings locally. Recent move destinations are stored in `%LOCALAPPDATA%\Video Trimmer\recent-folders.json`. See the [full guide](How%20to%20trim.txt) for queue controls and file handling.

## Run from source

Use Python 3.13 x64 with Tk on Windows. From the repository folder, run these commands in PowerShell.

```powershell
py -3.13 build_windows.py --tools-only
py -3.13 ".\Video Trimmer.pyw"
```

The first command downloads and verifies the pinned FFmpeg package. If both `ffmpeg.exe` and `ffprobe.exe` are already on PATH, you can skip it when running the source version.

### MKV command line

Drag a recording onto **Trim MKV.cmd**, or run the CLI directly.

```powershell
py -3.13 trim_mkv.py "D:\Recordings\show.mkv" 01:23:45 --dry-run
py -3.13 trim_mkv.py "D:\Recordings\show.mkv" 01:23:45
```

The second command creates `show.trimmed.mkv` beside the original. Use `--help` for output paths and replacement options.

## Test and build

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install pyinstaller==6.22.3
.\.venv\Scripts\python.exe build_windows.py --tools-only
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe build_windows.py
```

The tests use temporary files. The build writes `dist\Video Trimmer.exe`. To publish another beta, update `RELEASE.md` and bump `BETA_VERSION` in the same push to `main`. The [Windows workflow](.github/workflows/beta.yml) tests the source and publishes a prerelease for that commit.

### Media tools

The Windows build includes unmodified FFmpeg and FFprobe 9.1 executables from [Gyan's Windows builds](https://github.com/GyanD/codexffmpeg/releases/tag/9.1), distributed under GPLv3. See the [matching FFmpeg source](https://github.com/FFmpeg/FFmpeg/tree/74e4393595) and [build details](https://www.gyan.dev/ffmpeg/builds/). The release includes the upstream licence and configuration.

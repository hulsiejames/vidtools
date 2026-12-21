"""Windows file operations used by Video Trimmer."""

import ctypes as ct
from ctypes import wintypes as win
import json
from pathlib import Path
import os
import stat
import tempfile
from uuid import UUID

from trim_mkv import Cancelled, fingerprint


def quick_folders(folder, source):
    """Return immediate destinations, or use the picker if the list is too long."""
    choices = []
    try:
        with os.scandir(folder) as entries:
            for entry in entries:
                if entry.name.startswith(".trim-mkv-") or not entry.is_dir(follow_symlinks=False):
                    continue
                path = Path(entry.path)
                if path == source:
                    continue
                if getattr(entry.stat(follow_symlinks=False), "st_file_attributes", 0) & (
                        stat.FILE_ATTRIBUTE_HIDDEN | stat.FILE_ATTRIBUTE_SYSTEM):
                    continue
                choices.append(path)
                if len(choices) >= 20:
                    return []
    except OSError:
        return []
    return sorted(choices, key=lambda p: p.name.casefold())


class RecentFolders:
    """Remember just the three latest distinct successful move destinations."""
    def __init__(self):
        local = os.environ.get("LOCALAPPDATA")
        self.path = Path(local, "Video Trimmer", "recent-folders.json") if local else None
        self.items = []
        if self.path:
            try:
                values = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(values, list):
                    for value in values:
                        if isinstance(value, str) and "\x00" not in value:
                            folder = Path(value)
                            if folder.is_absolute() and folder not in self.items:
                                self.items.append(folder)
                                if len(self.items) == 3:
                                    break
            except (OSError, ValueError):
                pass

    def remember(self, folder):
        self.items = [folder] + [p for p in self.items if p != folder][:2]
        if not self.path:
            return
        temp = None
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.path.parent,
                                             delete=False) as out:
                temp = Path(out.name)
                json.dump([str(p) for p in self.items], out, ensure_ascii=False)
            os.replace(temp, self.path)
        except (OSError, ValueError):
            # File operations must still work if local settings cannot be saved.
            if temp is not None:
                try:
                    temp.unlink(missing_ok=True)
                except OSError:
                    pass

    def available(self, source):
        result = []
        for folder in self.items:
            try:
                if folder != source and folder.is_dir():
                    result.append(folder)
            except OSError:
                continue
        return result


def missing_entries(snapshot):
    """Only report missing names in directories that can actually be read."""
    by_folder = {}
    for video, path in snapshot:
        by_folder.setdefault(path.parent, []).append((video, path))
    gone = []
    for folder, items in by_folder.items():
        try:
            with os.scandir(folder) as entries:
                names = {entry.name.casefold() for entry in entries if not entry.is_dir(follow_symlinks=False)}
        except FileNotFoundError:
            # A subfolder may have been deleted. Leave disconnected drives alone.
            if not Path(folder.anchor).is_dir():
                continue
            names = set()
        except OSError:
            continue
        gone.extend((v, path) for v, path in items if path.name.casefold() not in names)
    return gone


def check_source(video):
    info = video.path.lstat()
    if not stat.S_ISREG(info.st_mode) or video.path.is_symlink():
        raise ValueError("Select a regular video file. Links cannot be moved or deleted here.")
    if fingerprint(info) != fingerprint(video.before):
        raise ValueError("The file changed since it was listed. Refresh before moving or deleting it.")


def show_properties(path, owner):
    properties = ct.windll.shell32.SHObjectProperties
    properties.argtypes = [win.HWND, win.DWORD, win.LPCWSTR, win.LPCWSTR]
    properties.restype = win.BOOL
    if not properties(owner, 2, str(path), None):  # SHOP_FILEPATH
        raise OSError("Windows could not open this file's properties.")


def child_folder(parent, name):
    name = name.strip()
    if (not name or name in {".", ".."} or name.endswith(".")
            or any(c in '<>:"/\\|?*' or ord(c) < 32 for c in name)
            or getattr(os.path, "isreserved", lambda s: Path(s).is_reserved())(name)):
        raise ValueError("Enter a single valid folder name, without a drive or path separators.")
    return parent / name


def move_video(video, folder, create, stop, report):
    """Rename on the same volume or let Windows copy across volumes without overwriting."""
    check_source(video)
    source = video.path
    destination = folder / source.name
    if create:
        folder.mkdir(exist_ok=False)
    if not folder.is_dir():
        raise NotADirectoryError(str(folder))
    if os.path.lexists(destination):
        raise FileExistsError(f"{destination} already exists. Choose another folder.")
    if stop.is_set():
        raise Cancelled()
    # Progress routine for MoveFileWithProgressW. PROGRESS_CANCEL rolls back
    # an unfinished cross-volume copy. MOVEFILE_REPLACE_EXISTING is never set.
    callback = ct.WINFUNCTYPE(win.DWORD, *([ct.c_int64] * 4), win.DWORD, win.DWORD,
                              win.HANDLE, win.HANDLE, ct.c_void_p)

    @callback
    def progress(total, done, *_):
        if stop.is_set():
            return 1
        if total:
            report(min(1.0, done / total))
        return 0

    move = ct.WinDLL("kernel32", use_last_error=True).MoveFileWithProgressW
    move.argtypes = [win.LPCWSTR, win.LPCWSTR, callback, ct.c_void_p, win.DWORD]
    move.restype = win.BOOL
    check_source(video)
    if not move(str(source), str(destination), progress, None, 0x2 | 0x8):
        if stop.is_set():
            raise Cancelled()
        raise ct.WinError(ct.get_last_error())
    if os.path.lexists(source):
        raise OSError("Windows created the copy but could not remove the source. Both files remain.")
    return destination, destination.stat()


def _iid(value):
    return (ct.c_ubyte * 16).from_buffer_copy(UUID(value).bytes_le)


def _check(hr):
    if hr < 0:
        raise ct.WinError(hr)


def _call(interface, index, *args):
    """Call a COM method by its slot in the Windows SDK interface."""
    table = ct.cast(interface, ct.POINTER(ct.POINTER(ct.c_void_p))).contents
    method = ct.WINFUNCTYPE(ct.c_long, ct.c_void_p, *[type(arg) for arg in args])(table[index])
    return method(interface, *args)


def _recycle_guard(video):
    """IFileOperationProgressSink vetoes a permanent-delete fallback."""
    ptr, word, result = ct.c_void_p, win.DWORD, ct.c_long
    supported = {UUID("00000000-0000-0000-c000-000000000046").bytes_le,
                 UUID("04b0f1a7-9490-44bc-96e1-4296a31252e2").bytes_le}

    def query(this, iid, output):
        if ct.string_at(iid, 16) not in supported:
            output[0] = None
            return -2147467262  # E_NOINTERFACE
        output[0] = this
        return 0

    def pre_delete(this, flags, item):
        try:
            if flags & 0x80:  # TSF_DELETE_RECYCLE_IF_POSSIBLE
                check_source(video)
                return 0
        except (OSError, ValueError):
            pass
        return -2147467260  # E_ABORT

    # This sink lives through PerformOperations and the release of the operation.
    # Only PreDeleteItem has work to do. The other event methods return S_OK.
    callbacks = [ct.WINFUNCTYPE(result, ptr, ptr, ct.POINTER(ptr))(query),
                 ct.WINFUNCTYPE(word, ptr)(lambda this: 2),
                 ct.WINFUNCTYPE(word, ptr)(lambda this: 1)]
    signatures = [
        (), (result,), (word, ptr, ptr), (word, ptr, ptr, result, ptr),
        (word, ptr, ptr, ptr), (word, ptr, ptr, ptr, result, ptr),
        (word, ptr, ptr, ptr), (word, ptr, ptr, ptr, result, ptr),
        (word, ptr), (word, ptr, result, ptr),
        (word, ptr, ptr), (word, ptr, ptr, ptr, word, result, ptr),
        (word, word), (), (), (),
    ]
    for index, signature in enumerate(signatures, 3):
        handler = pre_delete if index == 11 else (lambda *_: 0)
        callbacks.append(ct.WINFUNCTYPE(result, ptr, *signature)(handler))
    table = (ptr * len(callbacks))(*(ct.cast(fn, ptr) for fn in callbacks))
    sink = ct.cast(ct.pointer(ct.pointer(table)), ptr)
    sink.callbacks = callbacks
    return sink


def recycle_video(video):
    """Request Windows recycling only, with no permanent delete retry."""
    check_source(video)
    path = video.path
    ole, shell = ct.windll.ole32, ct.windll.shell32
    op, item = ct.c_void_p(), ct.c_void_p()
    guard = _recycle_guard(video)
    _check(ole.CoInitializeEx(None, 2))
    try:
        _check(ole.CoCreateInstance(_iid("3ad05575-8857-4850-9277-11b85bdb8e09"), None, 1,
                                    _iid("947aab5f-0a5c-4c13-b4d6-4bf7836fc9f8"), ct.byref(op)))
        _check(shell.SHCreateItemFromParsingName(str(path), None,
                                                 _iid("43826d1e-e718-42ee-bc55-a1e261c37bfe"),
                                                 ct.byref(item)))
        # FOFX_RECYCLEONDELETE, FOFX_EARLYFAILURE, FOF_ALLOWUNDO, FOF_NO_UI.
        _check(_call(op, 5, win.DWORD(0x00080000 | 0x00100000 | 0x0040 | 0x0614)))
        _check(_call(op, 18, item, guard))  # DeleteItem
        _check(_call(op, 21))  # PerformOperations
        aborted = win.BOOL()
        _check(_call(op, 22, ct.pointer(aborted)))
        if aborted.value or os.path.lexists(path):
            raise OSError("Windows could not recycle this file. No permanent deletion was requested.")
    finally:
        if item:
            _call(item, 2)
        if op:
            _call(op, 2)
        ole.CoUninitialize()

"""Finished round videos on disk, so nobody waits for the same one twice.

They live in ``DATA_DIR/replay_videos/<code>/<match id>/<round>-<cast>.mp4``.
``<code>`` is a fingerprint of the files that draw and mix a video, so a change
to the picture or the sound starts over by itself. ``<cast>`` stands for whose
side the round is told from and the names shown, which differ between servers, and
for whether the match's own replay file is here (``stage_recording``).

The library never holds more than ``REPLAY_VIDEOS_GB``. A match counts as used
when somebody last watched it, or when it was played, and makes room only for
one used later. Filling up with old matches therefore never costs a newer one.
Blocking: call it from a thread.
"""

import ast
import hashlib
import json
import logging
import os
import re
import shutil
import tempfile
import threading
import time
from functools import lru_cache
from pathlib import Path
from typing import Dict, Iterable, NamedTuple, Optional

import config
import stage_video
from round_replay import REPLAY_VERSION, Cast
from stage_recording import recordings

FREE_BYTES = 10 * 1024 ** 3     # left alone on the disk, which others use too
ROUGH_SECONDS = 7 * 86_400      # before a video that lacks a sound or icon is made again
WORK = ".work"                  # what is being made right now
_MATCH = re.compile(r"[\w-]{1,48}")


@lru_cache(maxsize=1)
def fingerprint() -> str:
    """Changes with any file that takes part in making a round's video: everything of
    ours that is imported for it, however indirectly, and the page that draws in 3D.
    ``config`` is settings. Also with whether this computer can do that at all."""
    here = Path(__file__).resolve().parent
    found, left = {}, ["replay_worker", "stage_video"]
    while left:
        name = left.pop()
        path = here / f"{name}.py"
        if name in found or name == "config" or not path.is_file():
            continue
        found[name] = path.read_bytes()
        for node in ast.walk(ast.parse(found[name])):
            if isinstance(node, ast.Import):
                left += [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                left.append(node.module)
    for path in (here / "stage").rglob("*"):
        if path.is_file():
            found[path.relative_to(here).as_posix()] = path.read_bytes()
    digest = hashlib.sha256(b"3D" if stage_video.possible() else b"map")
    for name in sorted(found):
        digest.update(name.encode() + b"\0" + found[name] + b"\0")
    return digest.hexdigest()[:12]


def title(match_id: str, number: int, cast: Cast) -> str:
    """What a round's video is filed under within its match."""
    told = json.dumps([REPLAY_VERSION, cast.us, sorted(cast.names.items()), sorted(cast.linked),
                       recordings.has(match_id)])
    return f"{number}-{hashlib.sha256(told.encode()).hexdigest()[:16]}"


def whole(file) -> bool:
    """Whether an open file is an MP4 from start to end: parts whose lengths add
    up to the file's, with the index and the pictures among them."""
    size, at, kinds = file.seek(0, os.SEEK_END), 0, set()
    while at < size:
        file.seek(at)
        head = file.read(8)
        length = int.from_bytes(head[:4], "big")
        if len(head) < 8 or length < 8:
            return False
        kinds.add(head[4:])
        at += length
    return at == size and {b"ftyp", b"moov", b"mdat"} <= kinds


class Shelf(NamedTuple):
    """One match's videos."""
    path: str
    used: float
    size: int


class Library:
    def __init__(self, folder=None, cap: Optional[int] = None, free: int = FREE_BYTES) -> None:
        self._folder = folder
        self._cap = cap
        self._free = free
        self._lock = threading.RLock()
        self._opened = False

    @property
    def cap(self) -> int:
        return int(config.REPLAY_VIDEOS_GB * 1024 ** 3) if self._cap is None else self._cap

    @property
    def root(self) -> Path:
        return Path(self._folder or Path(config.DATA_DIR) / "replay_videos")

    def _open(self) -> Path:
        """Where this version's videos are. The first time, clear out what other
        versions made and what an earlier run of the bot left half done."""
        current = self.root / fingerprint()
        with self._lock:
            if not self._opened:
                for path in self.root.glob("*") if self.root.is_dir() else ():
                    if path != current:
                        shutil.rmtree(path, ignore_errors=True)
                self._opened = True
                self._make_room(0, time.time())         # the cap may have been lowered
        return current

    def _path(self, match_id: str, name: str) -> Optional[Path]:
        return self._open() / match_id / name if _MATCH.fullmatch(match_id) else None

    # --- reading ----------------------------------------------------------

    def _find(self, match_id: str, name: str) -> Optional[Path]:
        """The file for a video, if it is there and good. A damaged one goes."""
        base = self._path(match_id, name)
        if base is None:
            return None
        for path in (base.with_name(f"{name}.mp4"), base.with_name(f"{name}.rough.mp4")):
            try:
                with open(path, "rb") as file:
                    good = whole(file)
                    old = time.time() - os.fstat(file.fileno()).st_mtime
                if good and (path.suffixes == [".mp4"] or old < ROUGH_SECONDS):
                    return path
                self._drop(path)
                if not good:
                    logging.warning("Dropped a damaged round video, it will be made again")
            except OSError:
                pass
        return None

    @staticmethod
    def _drop(path: Path) -> None:
        """Delete one video without the match counting as used by that."""
        used = path.parent.stat().st_mtime
        path.unlink()
        os.utime(path.parent, (used, used))

    def has(self, match_id: str, name: str) -> bool:
        return self._find(match_id, name) is not None

    def get(self, match_id: str, name: str) -> Optional[bytes]:
        path = self._find(match_id, name)
        try:
            data = path and path.read_bytes()
            if data:
                os.utime(path.parent)
            return data
        except OSError:
            return None

    # --- writing ----------------------------------------------------------

    def workspace(self) -> str:
        """A new folder to make videos in. Whoever asked for it removes it."""
        self._open()
        work = self.root / WORK
        work.mkdir(parents=True, exist_ok=True)
        return tempfile.mkdtemp(dir=work)

    def _shelves(self) -> Dict[str, Shelf]:
        """Every match kept, read afresh so the numbers can't drift."""
        found = {}
        try:
            for match in os.scandir(self.root / fingerprint()):
                try:
                    found[match.name] = Shelf(match.path, match.stat().st_mtime, sum(
                        f.stat().st_size for f in os.scandir(match.path)))
                except OSError:         # gone in the meantime
                    pass
        except OSError:
            pass
        return found

    def _make_room(self, size: int, used: float, match_id: str = "", really=True) -> bool:
        """Whether ``size`` more bytes fit once matches used before ``used`` have
        gone, longest unused first. Nothing goes unless that is enough."""
        shelves = self._shelves()
        over = sum(s.size for s in shelves.values()) + size - self.cap
        going = []
        for name, shelf in sorted(shelves.items(), key=lambda item: item[1].used):
            if over <= 0:
                break
            if name != match_id and shelf.used < used:
                going.append(shelf)
                over -= shelf.size
        if over > 0:
            return False
        for shelf in going if really else ():
            shutil.rmtree(shelf.path, ignore_errors=True)
        return True

    def _disk_has(self, size: int) -> bool:
        try:
            self.root.mkdir(parents=True, exist_ok=True)
            return shutil.disk_usage(self.root).free - size >= self._free
        except OSError:
            return False

    def fits(self, size: int, used: float) -> bool:
        """Whether a match last used at ``used`` may take ``size`` more bytes."""
        with self._lock:
            self._open()
            return self._disk_has(size) and self._make_room(size, used, really=False)

    def add(self, match_id: str, name: str, source: str, used: Optional[float] = None,
            rough: bool = False) -> bool:
        """Move a finished video in, unless it may not be kept. ``used`` is when
        the match counts as last used, now if left out. ``rough`` ones lack a
        sound or a picture that couldn't be fetched, and are kept for a while."""
        used = time.time() if used is None else used
        path = self._path(match_id, name)
        if path is None:
            return False
        try:
            size = os.path.getsize(source)
            with self._lock:
                if not (self._disk_has(size) and self._make_room(size, used, match_id)):
                    return False
                new = not path.parent.is_dir()
                path.parent.mkdir(parents=True, exist_ok=True)
                before = 0 if new else path.parent.stat().st_mtime
                lesser = path.with_name(f"{name}.rough.mp4")
                if lesser.exists():
                    lesser.unlink()
                os.replace(source, lesser if rough else path.with_name(f"{name}.mp4"))
                os.utime(path.parent, (max(used, before),) * 2)
            return True
        except OSError as e:
            logging.warning("Could not keep a round video: %s", e)
            return False

    def keep_only(self, match_id: str, names: Iterable[str]) -> None:
        """Drop a match's videos made for names nobody goes by any more."""
        path, names = self._path(match_id, "."), set(names)
        with self._lock:
            try:
                for file in list(path.iterdir()) if path else ():
                    if file.name.split(".")[0] not in names:
                        self._drop(file)
            except OSError:
                pass


library = Library()

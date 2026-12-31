"""What the 3D replays are drawn from: maps with their light, agents and how they move,
guns, and the hands that hold them.

They are the game's own, as openVaim prepared them for a browser, and belong to Riot, so
they are never committed. ``stage/files.tsv`` lists which files of one fixed version of
openVaim are used and what is in them, and each is fetched the first time a round needs
it, into ``DATA_DIR/stage``. A map is 40 to 100 MB, everything else together 50 MB.
Blocking: call it from the process that draws.

``python3 stage_assets.py <commit>`` writes that list anew, for another version.
"""

import base64
import fcntl
import hashlib
import json
import logging
import os
import re
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from pathlib import Path
from typing import Dict, List, NamedTuple
from urllib.request import Request, urlopen

import config
from stage_maps import MAPS

LISTING = Path(__file__).resolve().parent / "stage" / "files.tsv"
REPOSITORY = "unkwsr/open-aim"
RETRY_SECONDS = 900             # after something could not be fetched
TIMEOUT = 30
MOTION = "motion.json"          # made here from two of the files: see motion()
HOLDS = {"viewmodel": "vandal"}         # what openVaim calls the hands with that gun

# Where a file of openVaim's goes. The first place that has one wins.
_TREES = ("app/site/", "base/")
_KEPT = (
    (re.compile(r"aim-maps/((?:NAMES)\.(?:glb|collision\.json|lightmaps\.json"
                r"|lightmap\.\w+\.(?:irr|sh)\.(?:png|avif)))".replace("NAMES", "|".join(
                    m.file for m in MAPS.values()))), "maps/{}"),
    (re.compile(r"aim-agents/(\w+\.\w+\.(?:bin|albedo\.jpg))"), "agents/{}"),
    (re.compile(r"aim-weapons/(\w+\.(?:bin|json))"), "guns/{}"),
    (re.compile(r"aim-viewmodel/((?:arms|gun|\w+\.(?:gun|silencer|scope|bullets))\.png)"), "guns/{}"),
    (re.compile(r"aim-viewmodel/((?:GUNS)\.(?:bin|json))".replace("GUNS", "|".join(
        "classic shorty ghost bandit sheriff stinger spectre bucky judge bulldog guardian phantom "
        "marshal outlaw operator ares odin knife viewmodel".split()))), "hands/{}"),
    (re.compile(r"next/js/(CnrSARj_\.(?:js|models\.bin))"), "code/{}"),
)


class Source(NamedTuple):
    path: str                   # in openVaim's repository
    size: int
    blob: str                   # git's hash of what is in it


@lru_cache(maxsize=1)
def listing() -> Dict[str, object]:
    """The version, and every file of it that is used, by where it goes here."""
    lines = LISTING.read_text(encoding="utf-8").split("\n")
    rows = (line.split("\t") for line in lines[1:] if line)
    return {"commit": lines[0], "files": {name: Source(path, int(size), blob)
                                          for name, path, size, blob in rows}}


def _get(url: str, limit: int) -> bytes:
    with urlopen(Request(url, headers={"User-Agent": "Mozilla/5.0"}), timeout=TIMEOUT) as response:
        return response.read(limit + 1)


class StageAssets:
    def __init__(self, folder=None, get=_get) -> None:
        self._folder = folder
        self._get = get
        self._failed = 0.0

    @property
    def folder(self) -> Path:
        return Path(self._folder or Path(config.DATA_DIR) / "stage")

    # --- what a round needs -------------------------------------------------

    def ready(self, map_file: str) -> bool:
        """Whether everything to draw a map with is here, after fetching what isn't."""
        files = listing()["files"]
        names = [n for n in files if not n.startswith("maps/") or n.startswith(f"maps/{map_file}.")]
        if f"maps/{map_file}.glb" not in files:
            return False
        self.folder.mkdir(parents=True, exist_ok=True)
        with open(self.folder / ".lock", "w") as lock:      # or every worker would fetch them
            fcntl.flock(lock, fcntl.LOCK_EX)
            missing = [n for n in names if not self._here(n, files[n])]
            return (not missing or self._fetch(missing)) and self._prepared()

    def _here(self, name: str, source: Source) -> bool:
        try:
            return os.path.getsize(self.folder / name) == source.size
        except OSError:
            return False

    def _fetch(self, names: List[str]) -> bool:
        if time.time() - self._failed < RETRY_SECONDS:
            return False
        files, commit = listing()["files"], listing()["commit"]
        logging.warning("Fetching %d files for 3D replays, %d MB",
                        len(names), sum(files[n].size for n in names) // 1_000_000)

        def fetch(name: str) -> None:
            source = files[name]
            data = self._get(f"https://raw.githubusercontent.com/{REPOSITORY}/{commit}/{source.path}",
                             source.size)
            if blob(data) != source.blob:
                raise ValueError(f"{name} is not what it should be")
            self._write(name, data)
        try:
            with ThreadPoolExecutor(8) as pool:
                list(pool.map(fetch, names))
            return True
        except Exception as e:
            logging.warning("Could not fetch what 3D replays are drawn from: %s", e)
            self._failed = time.time()
            return False

    def _prepared(self) -> bool:
        """Make the one file that isn't fetched as it is used."""
        try:
            code, data = (self.folder / f"code/CnrSARj_.{kind}" for kind in ("js", "models.bin"))
            made = self.folder / MOTION
            if not made.exists() or made.stat().st_mtime < Path(__file__).stat().st_mtime:
                self._write(MOTION, json.dumps(motion(code.read_text(encoding="utf-8"), data.read_bytes()),
                                               separators=(",", ":")).encode())
            return True
        except Exception:
            logging.exception("Could not read how agents move")
            return False

    def _write(self, name: str, data: bytes) -> None:
        """Whole or not at all: other workers read these files."""
        path = self.folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        handle, partial = tempfile.mkstemp(dir=path.parent, prefix=".part-")
        try:
            with os.fdopen(handle, "wb") as f:
                f.write(data)
            os.replace(partial, path)
        except OSError:
            if os.path.exists(partial):
                os.unlink(partial)
            raise


def blob(data: bytes) -> str:
    """git's own hash of a file."""
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


# ---------------------------------------------------------------------------
# How agents move
# ---------------------------------------------------------------------------

_END = json.JSONDecoder()


def _literal(code: str, name: str):
    """An object or a list that openVaim's script assigns to ``name``. Its keys may lack
    quotes, and its numbers may be a part of the file that comes with it."""
    start = re.search(r"[,; ]" + re.escape(name) + r"=(?=[{\[])", code).end()
    depth = quoted = 0
    for end in range(start, len(code)):
        letter = code[end]
        if letter == '"':
            quoted ^= 1
        elif not quoted:
            depth += (letter in "{[") - (letter in "}]")
            if not depth:
                break
    text = re.sub(r"__aimB\((\d+),(\d+)\)", r'"@\1,\2"', code[start:end + 1])
    text = re.sub(r"([{,])([A-Za-z_]\w*):", r'\1"\2":', text)
    return _END.decode(re.sub(r"(?<=[:,\[])(-?)\.(\d)", r"\g<1>0.\2", text))


def motion(code: str, data: bytes) -> dict:
    """The skeleton every agent shares, its poses, how it moves, and which files belong
    to which agent, from openVaim's script and the numbers that come with it."""
    def numbers(value):
        if isinstance(value, dict):
            return {k: numbers(v) for k, v in value.items()}
        found = isinstance(value, str) and re.fullmatch(r"@(\d+),(\d+)", value)
        if not found:
            return value
        at, size = map(int, found.groups())
        return base64.b64encode(data[at:at + size]).decode()

    bones, bind = _literal(code, "Zw"), _literal(code, "vw")
    gun = _literal(code, "Uo")["vandal"]
    return {
        "bones": bones, "parents": bind["parents"], "bind": {"t": bind["t"], "q": bind["q"]},
        "posed": _literal(code, "PD"),
        "poses": numbers(_literal(code, "MC")), "tracks": numbers(_literal(code, "go")),
        "clips": {k: {f: v[f] for f in ("frames", "duration", "ground", "track", "base") if f in v}
                  for k, v in _literal(code, "TQ").items()},
        "agents": {k: {f: v[f] for f in ("code", "verts", "tris", "bin", "albedo", "layout")}
                   for k, v in _literal(code, "fD").items()},
        "vandal": numbers(gun),
    }


# ---------------------------------------------------------------------------
# The list
# ---------------------------------------------------------------------------

def chosen(tree: List[dict]) -> Dict[str, Source]:
    """Which files of openVaim's to use, out of GitHub's listing of all of them."""
    found: Dict[str, Source] = {}
    for top in _TREES:
        for entry in tree:
            if entry["type"] != "blob" or not entry["path"].startswith(top):
                continue
            for pattern, place in _KEPT:
                match = pattern.fullmatch(entry["path"][len(top):])
                if match:
                    stem, dot, rest = match[1].partition(".")
                    if place.startswith("hands"):
                        stem = HOLDS.get(stem, stem)
                    found.setdefault(place.format(stem + dot + rest),
                                     Source(entry["path"], entry["size"], entry["sha"]))
    return found


def main(commit: str) -> None:
    tree = json.loads(_get(f"https://api.github.com/repos/{REPOSITORY}/git/trees/{commit}?recursive=1", 1 << 26))
    files = chosen(tree["tree"])
    LISTING.write_text("".join([f"{tree['sha'] if not commit else commit}\n", *(
        f"{name}\t{s.path}\t{s.size}\t{s.blob}\n" for name, s in sorted(files.items()))]), encoding="utf-8")
    print(f"{len(files)} files, {sum(s.size for s in files.values()) // 1_000_000} MB")


assets = StageAssets()

if __name__ == "__main__":
    main(sys.argv[1])

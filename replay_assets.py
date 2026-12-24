"""Minimap art, icons and sounds for replays, and what role an agent plays.

Pictures come from valorant-api.com, and ``replay_sound`` says where each sound
does. Everything is cached under ``DATA_DIR/replay_assets`` and read from there,
so a replay needs the network only the first time something appears.
Blocking: call it from the thread or process that draws.
"""

import json
import logging
import os
import re
import subprocess
import tempfile
import threading
import time
from io import BytesIO
from pathlib import Path
from typing import NamedTuple, Optional
from urllib.parse import urlparse
from urllib.request import Request, urlopen

import certifi

import config
from replay_sound import RATE, RECORDINGS, Recording

API = "https://valorant-api.com/v1/"
IMAGE_HOST = "media.valorant-api.com"
PREVIEW_HOST = "valorant.dyn.riotcdn.net"
RETRY_SECONDS = 3_600           # between index refreshes, including failed ones
IMAGE_RETRY_SECONDS = 300       # after an image fails, so an outage can't stall every draw
MAX_INDEX_BYTES = 16_000_000    # the weapon list carries every skin
MAX_IMAGE_BYTES = 8_000_000     # the largest map painting is 7 MB
MAX_SOUND_BYTES = 1_000_000
SOUND_SECONDS = 30              # to fetch and cut one
ICON_PIXELS = 128
MAP_PIXELS = 1024
SPLASH_PIXELS = (1080, 608)     # a map's painting, as wide as a match card
PORTRAIT_PIXELS = (900, 900)    # an agent's full portrait fits in this
LARGE = ("map", "splash", "portrait")   # read from the folder every time, not kept in memory
INDEX_VERSION = 4               # what parse_index keeps
SOUND_VERSION = 1               # bump when a recording's source or cut changes
_UUID = re.compile(r"[0-9a-f-]{36}")
_TRANSFORM = ("xMultiplier", "yMultiplier", "xScalarToAdd", "yScalarToAdd")


class MapArt(NamedTuple):
    image: object               # RGBA PIL image, MAP_PIXELS square
    transform: dict             # valorant-api.com's world to image numbers
    spawns: dict = {}           # "attack" and "defense" to world (x, y)


def _get(url: str, limit: int) -> bytes:
    with urlopen(Request(url, headers={"User-Agent": "Mozilla/5.0"}), timeout=5) as response:
        data = response.read(limit + 1)
    if len(data) > limit:
        raise ValueError(f"{url} is larger than {limit} bytes")
    return data


def _cut(recording: Recording, get) -> bytes:
    """The part of a recording to keep, as 16-bit mono."""
    if _UUID.fullmatch(recording.source):       # only the part needed is downloaded
        level = json.loads(get(f"{API}weapons/skinlevels/{recording.source}", MAX_IMAGE_BYTES))
        video, data = level["data"]["streamedVideo"], None
        url = urlparse(video)
        if url.scheme != "https" or url.hostname != PREVIEW_HOST:
            raise ValueError(f"unexpected video host {url.hostname}")
        source = ["-protocol_whitelist", "https,tls,tcp", "-rw_timeout", "10000000",
                  "-tls_verify", "1", "-ca_file", certifi.where(), "-f", "mp4", "-i", video]
    else:
        data = get(recording.source, MAX_SOUND_BYTES)
        source = ["-f", "mp3", "-i", "pipe:0"]
    cut = subprocess.run(
        ["nice", "-n", "10", "ffmpeg", "-hide_banner", "-loglevel", "error",
         "-ss", str(recording.start), "-t", str(recording.length), *source,
         "-vn", "-ac", "1", "-ar", str(RATE), "-f", "s16le", "pipe:1"],
        input=data, stdin=subprocess.DEVNULL if data is None else None,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=SOUND_SECONDS)
    if cut.returncode or not cut.stdout:
        raise RuntimeError(cut.stderr.decode(errors="replace").strip()[:500] or "no sound in it")
    return cut.stdout


def _key(name) -> str:
    return str(name or "").strip().lower()


def _spawns(callouts) -> dict:
    found = {}
    for c in callouts or []:
        side = {"Attacker Side": "attack", "Defender Side": "defense"}.get(c.get("superRegionName"))
        at = c.get("location") or {}
        if (side and c.get("regionName") == "Spawn"
                and all(isinstance(at.get(k), (int, float)) for k in "xy")):
            found[side] = [at["x"], at["y"]]
    return found


def parse_index(maps, agents, weapons, gear) -> dict:
    index = {"version": INDEX_VERSION, "maps": {}, "agents": {}, "weapons": {}, "armour": {}}
    for m in maps.get("data") or []:
        if (_UUID.fullmatch(str(m.get("uuid"))) and m.get("displayIcon")
                and all(isinstance(m.get(k), (int, float)) and m[k] for k in _TRANSFORM[:2])):
            index["maps"][_key(m.get("displayName"))] = dict(
                {k: m.get(k) or 0 for k in _TRANSFORM}, uuid=m["uuid"], url=m["displayIcon"],
                splash=m.get("splash"), spawns=_spawns(m.get("callouts")))
    for kind, source, icon in (("agents", agents, "displayIconSmall"),
                               ("weapons", weapons, "killStreamIcon"),
                               ("armour", gear, "displayIcon")):
        for item in source.get("data") or []:
            if _UUID.fullmatch(str(item.get("uuid"))) and item.get(icon):
                entry = {"uuid": item["uuid"], "url": item[icon]}
                if kind == "agents":
                    entry["role"] = _key((item.get("role") or {}).get("displayName")) or None
                    entry["portrait"] = item.get("fullPortrait")
                index[kind][_key(item.get("displayName"))] = entry
    if not index["maps"] or not index["agents"]:
        raise ValueError("no usable maps or agents")
    return index


class Assets:
    def __init__(self, folder=None, get=_get) -> None:
        self._folder = folder
        self._get = get
        self._index = None
        self._looking = threading.Lock()    # several pictures are loaded at the same time
        self._tried = 0.0
        self._images = {}
        self._failed = {}
        self.missed = False     # something could not be fetched since this was last cleared

    @property
    def folder(self) -> Path:
        return Path(self._folder or Path(config.DATA_DIR) / "replay_assets")

    def map_art(self, name) -> Optional[MapArt]:
        entry = self._find("maps", name)
        image = entry and self._image("map", entry, MAP_PIXELS)
        return MapArt(image, {k: entry[k] for k in _TRANSFORM},
                      entry.get("spawns") or {}) if image else None

    def map_splash(self, name):
        """The painting of a map, for behind a title."""
        return self._picture("maps", "splash", name, SPLASH_PIXELS)

    def agent_portrait(self, name):
        """An agent from head to toe, with nothing behind them."""
        return self._picture("agents", "portrait", name, PORTRAIT_PIXELS)

    def _picture(self, index, kind, name, pixels):
        entry = self._find(index, name)
        if not entry or not entry.get(kind):
            return None
        return self._image(kind, {"uuid": entry["uuid"], "url": entry[kind]}, pixels)

    def agent_icon(self, name):
        entry = self._find("agents", name)
        return entry and self._image("agent", entry, ICON_PIXELS)

    def agent_role(self, name) -> Optional[str]:
        """Lower case, such as "duelist". None for an agent nobody has listed yet."""
        entry = self._find("agents", name)
        return entry.get("role") if entry else None

    def agent_id(self, name) -> Optional[str]:
        """The game's id for an agent, in lower case."""
        entry = self._find("agents", name)
        return entry and entry["uuid"]

    def weapon_icon(self, name):
        entry = self._find("weapons", name)
        return entry and self._image("weapon", entry, None)

    def armour_icon(self, name):
        entry = self._find("armour", name)
        return entry and self._image("armour", entry, None)

    def sound(self, name) -> Optional[bytes]:
        """A recording as 16-bit mono at ``replay_sound.RATE``."""
        recording = RECORDINGS[name]
        file = f"sound{SOUND_VERSION}-{name.replace(' ', '-')}.s16"
        try:
            return (self.folder / file).read_bytes()
        except OSError:
            pass
        # One that can't be reached holds up the video once, not for every sound.
        source = ("previews" if _UUID.fullmatch(recording.source)
                  else urlparse(recording.source).hostname)
        if time.time() - self._failed.get(source, 0) < IMAGE_RETRY_SECONDS:
            self.missed = True
            return None
        try:
            data = _cut(recording, self._get)
        except Exception as e:
            logging.warning("Could not fetch the sound %r: %s", name, e)
            self._failed[source] = time.time()
            self.missed = True
            return None
        self._write(file, data)
        return data

    def _find(self, kind, name):
        """Look a name up, refreshing the index once when it is new to us."""
        with self._looking:
            return self._entry(kind, name)

    def _entry(self, kind, name):
        if self._index is None:
            try:
                self._index = json.loads((self.folder / "index.json").read_text())
                if self._index.get("version") != INDEX_VERSION:
                    raise ValueError("saved by another version")
            except (OSError, ValueError, AttributeError):
                self._index = {}
        found = self._index.get(kind, {}).get(_key(name))
        if found is None and name and time.time() - self._tried >= RETRY_SECONDS:
            self._tried = time.time()
            try:
                self._index = parse_index(*(
                    json.loads(self._get(API + path, MAX_INDEX_BYTES))
                    for path in ("maps", "agents?isPlayableCharacter=true", "weapons", "gear")))
                self._write("index.json", json.dumps(self._index).encode())
            except Exception as e:
                logging.warning("Could not refresh the replay art index: %s", e)
                self.missed = True
            found = self._index.get(kind, {}).get(_key(name))
        return found

    def _image(self, kind, entry, pixels):
        """The cached picture: ``pixels`` square, without its empty edges and
        shrunk to fit when ``pixels`` is a (width, height), or only without them
        when it is None."""
        from PIL import Image
        name = f"{kind}-{entry['uuid']}.png"
        if name in self._images:
            return self._images[name]
        try:
            image = Image.open(self.folder / name).convert("RGBA")
        except (OSError, ValueError):
            if time.time() - self._failed.get(name, 0) < IMAGE_RETRY_SECONDS:
                self.missed = True
                return None
            try:
                url = urlparse(entry["url"])
                if url.scheme != "https" or url.hostname != IMAGE_HOST:
                    raise ValueError(f"unexpected image host {url.hostname}")
                image = Image.open(BytesIO(self._get(entry["url"], MAX_IMAGE_BYTES)))
                image = image.convert("RGBA")
                if isinstance(pixels, int):
                    image = image.resize((pixels, pixels), Image.LANCZOS)
                else:
                    image = image.crop(image.getbbox())
                    if pixels:
                        image.thumbnail(pixels, Image.LANCZOS)
                buffer = BytesIO()
                image.save(buffer, "PNG")
                self._write(name, buffer.getvalue())
            except Exception as e:
                logging.warning("Could not fetch %s: %s", name, e)
                self._failed[name] = time.time()
                self.missed = True
                return None
        if kind not in LARGE:   # the ground keeps its own copy of a map
            self._images[name] = image
        return image

    def _write(self, name: str, data: bytes) -> None:
        """Replace a cached file whole, so a crash never leaves half of one."""
        self.folder.mkdir(parents=True, exist_ok=True)
        handle, partial = tempfile.mkstemp(dir=self.folder, prefix=".part-")
        try:
            with os.fdopen(handle, "wb") as f:
                f.write(data)
            os.replace(partial, self.folder / name)
        except OSError as e:
            logging.warning("Could not save %s: %s", name, e)
            if os.path.exists(partial):
                os.unlink(partial)


assets = Assets()

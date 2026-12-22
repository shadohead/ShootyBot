"""Minimap art and agent icons for replays, from valorant-api.com.

Everything is cached under ``DATA_DIR/replay_assets`` and read from there, so
a picture needs the network only the first time a map or agent appears.
Blocking: call it from the replay worker thread.
"""

import json
import logging
import os
import re
import tempfile
import time
from io import BytesIO
from pathlib import Path
from typing import NamedTuple, Optional
from urllib.parse import urlparse
from urllib.request import Request, urlopen

import config

API = "https://valorant-api.com/v1/"
IMAGE_HOST = "media.valorant-api.com"
RETRY_SECONDS = 3_600           # between index refreshes, including failed ones
IMAGE_RETRY_SECONDS = 300       # after an image fails, so an outage can't stall every draw
MAX_INDEX_BYTES = 8_000_000
MAX_IMAGE_BYTES = 4_000_000
ICON_PIXELS = 128
MAP_PIXELS = 1024
_UUID = re.compile(r"[0-9a-f-]{36}")
_TRANSFORM = ("xMultiplier", "yMultiplier", "xScalarToAdd", "yScalarToAdd")


class MapArt(NamedTuple):
    image: object               # RGBA PIL image, MAP_PIXELS square
    transform: dict             # valorant-api.com's world to image numbers


def _get(url: str, limit: int) -> bytes:
    with urlopen(Request(url, headers={"User-Agent": "Mozilla/5.0"}), timeout=5) as response:
        data = response.read(limit + 1)
    if len(data) > limit:
        raise ValueError(f"{url} is larger than {limit} bytes")
    return data


def _key(name) -> str:
    return str(name or "").strip().lower()


def parse_index(maps, agents) -> dict:
    index = {"maps": {}, "agents": {}}
    for m in maps.get("data") or []:
        if (_UUID.fullmatch(str(m.get("uuid"))) and m.get("displayIcon")
                and all(isinstance(m.get(k), (int, float)) and m[k] for k in _TRANSFORM[:2])):
            index["maps"][_key(m.get("displayName"))] = dict(
                {k: m.get(k) or 0 for k in _TRANSFORM}, uuid=m["uuid"], url=m["displayIcon"])
    for a in agents.get("data") or []:
        if _UUID.fullmatch(str(a.get("uuid"))) and a.get("displayIconSmall"):
            index["agents"][_key(a.get("displayName"))] = {
                "uuid": a["uuid"], "url": a["displayIconSmall"]}
    if not index["maps"] or not index["agents"]:
        raise ValueError("no usable maps or agents")
    return index


class Assets:
    def __init__(self, folder=None, get=_get) -> None:
        self._folder = folder
        self._get = get
        self._index = None
        self._tried = 0.0
        self._images = {}
        self._failed = {}

    @property
    def folder(self) -> Path:
        return Path(self._folder or Path(config.DATA_DIR) / "replay_assets")

    def map_art(self, name) -> Optional[MapArt]:
        entry = self._find("maps", name)
        image = entry and self._image("map", entry, MAP_PIXELS)
        return MapArt(image, {k: entry[k] for k in _TRANSFORM}) if image else None

    def agent_icon(self, name):
        entry = self._find("agents", name)
        return entry and self._image("agent", entry, ICON_PIXELS)

    def _find(self, kind, name):
        """Look a name up, refreshing the index once when it is new to us."""
        if self._index is None:
            try:
                self._index = json.loads((self.folder / "index.json").read_text())
            except (OSError, ValueError):
                self._index = {"maps": {}, "agents": {}}
        found = self._index.get(kind, {}).get(_key(name))
        if found is None and name and time.time() - self._tried >= RETRY_SECONDS:
            self._tried = time.time()
            try:
                self._index = parse_index(
                    json.loads(self._get(API + "maps", MAX_INDEX_BYTES)),
                    json.loads(self._get(API + "agents?isPlayableCharacter=true",
                                         MAX_INDEX_BYTES)))
                self._write("index.json", json.dumps(self._index).encode())
            except Exception as e:
                logging.warning("Could not refresh the replay art index: %s", e)
            found = self._index.get(kind, {}).get(_key(name))
        return found

    def _image(self, kind, entry, pixels):
        from PIL import Image
        name = f"{kind}-{entry['uuid']}.png"
        if name in self._images:
            return self._images[name]
        try:
            image = Image.open(self.folder / name).convert("RGBA")
        except (OSError, ValueError):
            if time.time() - self._failed.get(name, 0) < IMAGE_RETRY_SECONDS:
                return None
            try:
                url = urlparse(entry["url"])
                if url.scheme != "https" or url.hostname != IMAGE_HOST:
                    raise ValueError(f"unexpected image host {url.hostname}")
                image = Image.open(BytesIO(self._get(entry["url"], MAX_IMAGE_BYTES)))
                image = image.convert("RGBA").resize((pixels, pixels), Image.LANCZOS)
                buffer = BytesIO()
                image.save(buffer, "PNG")
                self._write(name, buffer.getvalue())
            except Exception as e:
                logging.warning("Could not fetch %s: %s", name, e)
                self._failed[name] = time.time()
                return None
        if kind == "agent":     # maps are large, and the chart keeps its own copy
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

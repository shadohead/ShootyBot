"""Small atomic last-good callout cache. Refreshes never block card builds."""

import asyncio
import hashlib
import json
import logging
import os
import tempfile
import threading
import time
from pathlib import Path
from urllib.request import urlopen

from config import DATA_DIR
from positions import xy

MAPS_URL = "https://valorant-api.com/v1/maps"
REFRESH_SECONDS = 86400
CACHE_VERSION = 1


def parse_maps(payload):
    maps = []
    for m in payload.get("data") or []:
        if not m.get("uuid") or not m.get("displayName"):
            continue
        callouts = [
            dict(
                regionName=c.get("regionName", ""),
                superRegionName=c["superRegionName"],
                location=xy(c["location"]),
            )
            for c in m.get("callouts") or []
            if c.get("superRegionName") and xy(c.get("location"))
        ]
        if callouts:
            maps.append(
                dict(
                    uuid=m["uuid"],
                    displayName=m["displayName"],
                    mapUrl=m.get("mapUrl"),
                    callouts=callouts,
                )
            )
    if not maps:
        raise ValueError("No valid map callouts")
    maps.sort(key=lambda m: m["uuid"])
    return maps


def geometry_hash(maps):
    return hashlib.sha256(
        json.dumps(maps, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()[:16]


def _fetch():
    with urlopen(MAPS_URL, timeout=10) as response:
        # Bound downloaded JSON even if the provider changes the endpoint.
        data = response.read(1_000_001)
        if len(data) > 1_000_000:
            raise ValueError("Map response too large")
        return json.loads(data)


class GeometryCache:
    def __init__(self, path=None):
        self.path = Path(path or Path(DATA_DIR) / "formation_maps.json")
        self._lock = threading.Lock()
        self._task = None
        self._value = {
            "version": CACHE_VERSION,
            "maps": [],
            "hash": geometry_hash([]),
            "attempted_at": 0,
        }
        try:
            value = json.loads(self.path.read_text())
            if (
                value["version"] == CACHE_VERSION
                and geometry_hash(value["maps"]) == value["hash"]
            ):
                self._value = value
        except (OSError, ValueError, KeyError, TypeError):
            pass

    def snapshot(self):
        """Read-only by convention; refresh replaces the object atomically."""
        return self._value

    def refresh(self, fetch=_fetch, now=None):
        """Worker-only I/O, with attempts (including failures) limited to daily."""
        with self._lock:
            now = time.time() if now is None else now
            if now - self._value["attempted_at"] < REFRESH_SECONDS:
                return self._value
            value = dict(self._value, attempted_at=now)
            try:
                maps = parse_maps(fetch())
                value.update(maps=maps, hash=geometry_hash(maps))
            except Exception:
                logging.warning(
                    "Formation map refresh failed; keeping last-good callouts"
                )
            self._value = value
            tmp = None
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                with tempfile.NamedTemporaryFile(
                    mode="w", dir=self.path.parent, prefix=".formation-", delete=False
                ) as f:
                    tmp = f.name
                    json.dump(value, f, separators=(",", ":"))
                    f.flush()
                    os.fsync(f.fileno())
                os.replace(tmp, self.path)
            except OSError:
                logging.warning("Could not persist formation callouts")
            finally:
                if tmp and os.path.exists(tmp):
                    os.unlink(tmp)
            return value

    def schedule_refresh(self):
        if time.time() - self._value["attempted_at"] < REFRESH_SECONDS:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        if self._task is None or self._task.done():
            self._task = loop.create_task(asyncio.to_thread(self.refresh))


geometry_cache = GeometryCache()

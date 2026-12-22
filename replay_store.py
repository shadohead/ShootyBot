"""Compact round replays, kept after the raw match payload is evicted.

A replay is about 10 KB compressed, so the newest ``MAX_REPLAYS`` stay small
next to the 50 MiB raw match cache they are built from.
"""

import json
import zlib
from datetime import datetime, timezone

from round_replay import REPLAY_VERSION, build

MAX_REPLAYS = 2_000


def init_schema(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS match_replays (
        match_id TEXT PRIMARY KEY, version INTEGER NOT NULL,
        started_at TEXT NOT NULL, data BLOB NOT NULL)""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_match_replays_started "
                 "ON match_replays(started_at)")


def _started_at(match):
    metadata = match.get("metadata") or {}
    start = metadata.get("game_start")
    if isinstance(start, (int, float)) and not isinstance(start, bool) and start > 0:
        return datetime.fromtimestamp(start, timezone.utc).isoformat()
    return str(metadata.get("started_at") or "")


def record(db, match_id, match, side_resolver=None):
    """Save this match's replay once per version. Returns the replay, or None
    for a match without rounds."""
    replay = build(match, side_resolver)
    if replay is None:
        return None
    blob = zlib.compress(json.dumps(replay, separators=(",", ":")).encode(), 9)
    with db._lock:
        conn = db._get_connection()
        try:
            with conn:
                conn.execute("INSERT OR REPLACE INTO match_replays VALUES (?,?,?,?)",
                             (match_id, REPLAY_VERSION, _started_at(match), blob))
                conn.execute(
                    "DELETE FROM match_replays WHERE match_id IN (SELECT match_id "
                    "FROM match_replays ORDER BY started_at DESC LIMIT -1 OFFSET ?)",
                    (MAX_REPLAYS,))
        finally:
            conn.close()
    return replay


def is_current(db, match_id):
    with db._lock:
        conn = db._get_connection()
        try:
            row = conn.execute("SELECT version FROM match_replays WHERE match_id=?",
                               (match_id,)).fetchone()
            return bool(row) and row["version"] == REPLAY_VERSION
        finally:
            conn.close()


def load(db, match_id):
    """The saved replay, or None when there is none for the current version."""
    with db._lock:
        conn = db._get_connection()
        try:
            row = conn.execute("SELECT version, data FROM match_replays WHERE match_id=?",
                               (match_id,)).fetchone()
        finally:
            conn.close()
    if not row or row["version"] != REPLAY_VERSION:
        return None
    return json.loads(zlib.decompress(row["data"]))

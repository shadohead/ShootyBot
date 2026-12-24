"""The matches the bot noticed at their start, and its message about each.

A match is written down before anything is posted about it, so nothing is posted
twice, whatever happens in between. One without a message had nothing to say, or
its message is gone again.
"""

import json
import time
from typing import FrozenSet, Iterable, List, NamedTuple, Optional, Tuple

EVENING = 12 * 3600         # seconds; what is older is forgotten once its message is gone
POOL_MATCHES = 60           # enough for every map in the pool to have come up


class Live(NamedTuple):
    id: int
    guild_id: int
    channel_id: int
    map_name: Optional[str]     # None while nobody knows
    players: FrozenSet[int]     # those of it that the bot knows
    began: float                # when it was noticed
    message_id: Optional[int]


def init_schema(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS live_matches (
        id INTEGER PRIMARY KEY AUTOINCREMENT, guild_id INTEGER NOT NULL,
        channel_id INTEGER NOT NULL, map_name TEXT, players TEXT NOT NULL,
        began REAL NOT NULL, message_id INTEGER)""")


def _run(db, sql, args=()):
    """The rows of a query, or the id of a new row."""
    with db._lock:
        conn = db._get_connection()
        try:
            with conn:
                cursor = conn.execute(sql, args)
                return cursor.fetchall() if cursor.description else cursor.lastrowid
        finally:
            conn.close()


def _matches(db, guild_id: int, where: str, *args) -> List[Live]:
    rows = _run(db, f"SELECT * FROM live_matches WHERE guild_id = ? AND {where} ORDER BY id DESC",
                (guild_id, *args))
    return [Live(**{**dict(row), 'players': frozenset(json.loads(row['players']))}) for row in rows]


def tonight(db, guild_id: int) -> List[Live]:
    """A server's matches of this evening, the newest first."""
    return _matches(db, guild_id, "began > ?", time.time() - EVENING)


def posted(db, guild_id: int) -> List[Live]:
    """A server's matches that still have a message, however old they are."""
    return _matches(db, guild_id, "message_id IS NOT NULL")


def add(db, guild_id: int, channel_id: int, map_name: Optional[str],
        players: Iterable[int]) -> Live:
    now, players = time.time(), frozenset(players)
    _run(db, "DELETE FROM live_matches WHERE began <= ? AND message_id IS NULL", (now - EVENING,))
    row = _run(db, "INSERT INTO live_matches (guild_id, channel_id, map_name, players, began) "
                   "VALUES (?, ?, ?, ?, ?)",
               (guild_id, channel_id, map_name, json.dumps(sorted(players)), now))
    return Live(row, guild_id, channel_id, map_name, players, now, None)


def save(db, live: Live) -> None:
    """Keep what is known by now about a match, and where its message is."""
    _run(db, "UPDATE live_matches SET map_name = ?, message_id = ? WHERE id = ?",
         (live.map_name, live.message_id, live.id))


def maps(db) -> Tuple[List[str], List[str]]:
    """Every map anybody played, and those that are in the pool now."""
    known = _run(db, "SELECT DISTINCT map FROM player_match_light WHERE map <> '' AND mode IN "
                     "('competitive', 'premier', 'unrated', 'swiftplay') ORDER BY map")
    pool = _run(db, "SELECT DISTINCT map FROM (SELECT DISTINCT match_id, map, started_at "
                    "FROM player_match_light WHERE mode = 'competitive' AND map <> '' "
                    "ORDER BY started_at DESC LIMIT ?) ORDER BY map", (POOL_MATCHES,))
    return [row['map'] for row in known], [row['map'] for row in pool]

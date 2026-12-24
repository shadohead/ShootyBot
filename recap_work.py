"""What still follows a recap that was posted, so that a restart doesn't cut it off.

The rounds to watch take minutes to make, and Henrik often publishes the last of
the ranks minutes later. A recap that waits for either has a row here until both
are there.
"""

import json
import time
from typing import FrozenSet, Iterable, List, NamedTuple, Optional, Tuple, Union

LATE = 3600         # seconds; by then a recap is old, and nobody waits for the rest of it


class Owed(NamedTuple):
    match_id: str
    guild_id: int
    messages: Tuple[Tuple[int, int], ...]           # the channel and the id of each recap
    promoted: Optional[FrozenSet[Union[int, str]]]  # whose rank-ups it has, None when all are known
    rounds: bool                                    # the rounds to watch aren't there yet


def init_schema(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS recap_work (
        match_id TEXT NOT NULL, guild_id INTEGER NOT NULL, messages TEXT NOT NULL,
        promoted TEXT, rounds INTEGER NOT NULL, posted_at REAL NOT NULL,
        PRIMARY KEY (match_id, guild_id)) WITHOUT ROWID""")


def add(db, match_id: str, guild_id: int, messages: Iterable[Tuple[int, int]],
        promoted: Optional[Iterable[Union[int, str]]], rounds: bool) -> None:
    db.run("INSERT OR REPLACE INTO recap_work VALUES (?, ?, ?, ?, ?, ?)", (
        match_id, guild_id, json.dumps(list(messages)),
        None if promoted is None else json.dumps(list(promoted)), rounds, time.time()))


def left(db) -> List[Owed]:
    """All that is still worth doing. What is older is forgotten."""
    db.run("DELETE FROM recap_work WHERE posted_at < ?", (time.time() - LATE,))
    return [Owed(row['match_id'], row['guild_id'], tuple(map(tuple, json.loads(row['messages']))),
                 None if row['promoted'] is None else frozenset(json.loads(row['promoted'])),
                 bool(row['rounds']))
            for row in db.run("SELECT * FROM recap_work ORDER BY posted_at")]


def _done(db, what: str, match_id: str, guild_id: int) -> None:
    db.run(f"UPDATE recap_work SET {what} WHERE match_id = ? AND guild_id = ?", (match_id, guild_id))
    db.run("DELETE FROM recap_work WHERE promoted IS NULL AND NOT rounds")


def ranks_done(db, match_id: str, guild_id: int) -> None:
    _done(db, "promoted = NULL", match_id, guild_id)


def rounds_done(db, match_id: str, guild_id: int) -> None:
    _done(db, "rounds = 0", match_id, guild_id)

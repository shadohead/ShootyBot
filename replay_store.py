"""Compact round replays, kept after the raw match payload is evicted, where each
match's rounds were posted, and which matches a replay file came for since.

A replay is about 15 KB compressed, so the newest ``MAX_REPLAYS`` stay small
next to the 50 MiB raw match cache they are built from.
"""

import json
import time
import zlib
from datetime import datetime, timezone
from typing import NamedTuple

from round_replay import REPLAY_VERSION, build
from trends import parse_started_at

MAX_REPLAYS = 2_000


class Card(NamedTuple):
    """The message under a recap with the rounds to watch."""
    channel_id: int
    message_id: int


class Thread(NamedTuple):
    """The thread in a server that has a match's rounds."""
    match_id: str
    guild_id: int
    thread_id: int
    posted: int                 # up to this round, as they go in playing order
    done: bool


def init_schema(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS match_replays (
        match_id TEXT PRIMARY KEY, version INTEGER NOT NULL,
        started_at TEXT NOT NULL, data BLOB NOT NULL)""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_match_replays_started "
                 "ON match_replays(started_at)")
    conn.execute("""CREATE TABLE IF NOT EXISTS round_threads (
        match_id TEXT NOT NULL, guild_id INTEGER NOT NULL, thread_id INTEGER NOT NULL,
        posted INTEGER NOT NULL, done INTEGER NOT NULL,
        PRIMARY KEY (match_id, guild_id)) WITHOUT ROWID""")
    conn.execute("""CREATE TABLE IF NOT EXISTS round_cards (
        match_id TEXT NOT NULL, guild_id INTEGER NOT NULL, channel_id INTEGER NOT NULL,
        message_id INTEGER NOT NULL,
        PRIMARY KEY (match_id, guild_id, message_id)) WITHOUT ROWID""")
    conn.execute("""CREATE TABLE IF NOT EXISTS late_recordings (
        match_id TEXT PRIMARY KEY, received_at REAL NOT NULL) WITHOUT ROWID""")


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


def newest(db):
    """(match id, start) of every match whose replay needs no request, newest
    first: the saved replays and the full matches still cached."""
    with db._lock:
        conn = db._get_connection()
        try:
            rows = conn.execute("""
                SELECT match_id, started_at FROM match_replays WHERE version = ?
                UNION ALL
                SELECT match_id, COALESCE((SELECT MAX(started_at) FROM player_match_stats s
                                           WHERE s.match_id = m.match_id), stored_at)
                FROM henrik_matches m""", (REPLAY_VERSION,)).fetchall()
        finally:
            conn.close()
    found = {}
    for match_id, started in rows:
        start = parse_started_at(started)
        if start and match_id not in found:
            found[match_id] = start.timestamp()
    return sorted(found.items(), key=lambda item: -item[1])


def saved(db, match_id, side_resolver=None):
    """The replay without asking Henrik: the saved one, or one built from the
    full match if that is still cached. Being looked at here doesn't make the
    cached match count as used."""
    replay = load(db, match_id)
    if replay is None:
        with db._lock:
            conn = db._get_connection()
            try:
                row = conn.execute("SELECT match_data FROM henrik_matches WHERE match_id=?",
                                   (match_id,)).fetchone()
            finally:
                conn.close()
        if row:
            replay = record(db, match_id, json.loads(row["match_data"]), side_resolver)
    return replay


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


def saved_ids(db):
    """The ids of all matches ``load`` has a replay for."""
    with db._lock:
        conn = db._get_connection()
        try:
            return {row["match_id"] for row in conn.execute(
                "SELECT match_id FROM match_replays WHERE version=?", (REPLAY_VERSION,))}
        finally:
            conn.close()


def played(db, puuids, least=1):
    """(match id, map) of the saved ranked matches that at least this many of the
    accounts played as one team, newest first."""
    with db._lock:
        conn = db._get_connection()
        try:
            return [tuple(row) for row in conn.execute(f"""
                SELECT match_id, map FROM (
                    SELECT l.match_id, l.map, MAX(l.started_at) AS started
                    FROM player_match_light l
                    JOIN match_replays r ON r.match_id = l.match_id AND r.version = ?
                    WHERE l.puuid IN ({','.join('?' * len(puuids))}) AND l.mode = 'competitive'
                        AND l.map IS NOT NULL
                    GROUP BY l.match_id, l.team HAVING COUNT(*) >= ?)
                GROUP BY match_id ORDER BY MAX(started) DESC, match_id""",
                (REPLAY_VERSION, *puuids, least))]
        finally:
            conn.close()


def ranked_on(db, name):
    """The ids of the ranked matches on a map whose replay is saved, oldest first."""
    with db._lock:
        conn = db._get_connection()
        try:
            return [row[0] for row in conn.execute("""
                SELECT match_id FROM match_replays r WHERE version = ? AND EXISTS (
                    SELECT 1 FROM player_match_light l WHERE l.match_id = r.match_id
                        AND l.map = ? AND l.mode = 'competitive')
                ORDER BY started_at""", (REPLAY_VERSION, name))]
        finally:
            conn.close()


def maps_of(db, puuids):
    """How many of those matches these accounts played on each map, most first."""
    with db._lock:
        conn = db._get_connection()
        try:
            return dict(conn.execute(f"""
                SELECT l.map, COUNT(DISTINCT l.match_id) FROM player_match_light l
                JOIN match_replays r ON r.match_id = l.match_id AND r.version = ?
                WHERE l.puuid IN ({','.join('?' * len(puuids))}) AND l.mode = 'competitive'
                    AND l.map IS NOT NULL
                GROUP BY l.map ORDER BY 2 DESC, l.map""", (REPLAY_VERSION, *puuids)).fetchall())
        finally:
            conn.close()


def newest_act(db):
    """The game's id for the act of the newest match that is still cached."""
    with db._lock:
        conn = db._get_connection()
        try:
            row = conn.execute("""
                SELECT json_extract(m.match_data, '$.metadata.season_id') FROM henrik_matches m
                JOIN player_match_light l ON l.match_id = m.match_id
                ORDER BY l.started_at DESC LIMIT 1""").fetchone()
        finally:
            conn.close()
    return row and row[0]


# --- threads ----------------------------------------------------------------

_THREADS = "SELECT match_id, guild_id, thread_id, posted, done FROM round_threads "


def _query(db, sql, values=()):
    with db._lock:
        conn = db._get_connection()
        try:
            with conn:
                return [Thread(*row[:4], bool(row[4])) for row in conn.execute(sql, values)]
        finally:
            conn.close()


def save_thread(db, thread):
    _query(db, "INSERT OR REPLACE INTO round_threads VALUES (?,?,?,?,?)", thread)


def forget_thread(db, thread):
    _query(db, "DELETE FROM round_threads WHERE match_id = ? AND guild_id = ?", thread[:2])


def thread_of(db, match_id, guild_id):
    found = _query(db, _THREADS + "WHERE match_id = ? AND guild_id = ?", (match_id, guild_id))
    return found[0] if found else None


def thread_by_id(db, thread_id):
    found = _query(db, _THREADS + "WHERE thread_id = ?", (thread_id,))
    return found[0] if found else None


def unfinished_threads(db):
    return _query(db, _THREADS + "WHERE NOT done")


def save_card(db, match_id, guild_id, card):
    db.run("INSERT OR REPLACE INTO round_cards VALUES (?, ?, ?, ?)", (match_id, guild_id, *card))


def cards_of(db, match_id, guild_id):
    return [Card(*row) for row in db.run("""
        SELECT channel_id, message_id FROM round_cards WHERE match_id = ? AND guild_id = ?""",
        (match_id, guild_id))]


def guilds_with(db, match_id):
    """The servers that have a match's rounds."""
    return {row[0] for row in db.run("""
        SELECT guild_id FROM round_threads WHERE match_id = ?
        UNION SELECT guild_id FROM round_cards WHERE match_id = ?""", (match_id, match_id))}


def add_recording(db, match_id):
    """A match's replay file came, and what was posted of it doesn't show that yet."""
    db.run("INSERT OR REPLACE INTO late_recordings VALUES (?, ?)", (match_id, time.time()))


def late_recordings(db):
    """(match id, when its file came), the newest first."""
    return [tuple(row) for row in db.run(
        "SELECT match_id, received_at FROM late_recordings ORDER BY received_at DESC")]


def recording_shown(db, match_id):
    db.run("DELETE FROM late_recordings WHERE match_id = ?", (match_id,))

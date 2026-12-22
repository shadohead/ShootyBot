"""Players' goals, and the match rows and company the coach compares.

A goal keeps the usual it started from, frozen, so later games, re-analysis
and newly linked accounts never move its target. Its progress is not stored:
it is worked out from the rows whenever someone looks (``coach.progress``).
Only a final verdict is, once.
"""

from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, NamedTuple, Optional

import stack_insights
from coach import EXTENDED_GAMES, Goal, Usual

ACTIVE, DROPPED = "active", "dropped"


class SavedGoal(NamedTuple):
    id: int
    goal: Goal
    status: str                 # active, a verdict of ``coach.verdict``, or dropped
    result: Optional[float]     # the block's value behind a verdict
    saved: Optional[float]      # ``coach.Progress.saved`` behind it
    closed_at: Optional[datetime]


def init_schema(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS player_goals (
        id INTEGER PRIMARY KEY AUTOINCREMENT, discord_id INTEGER NOT NULL,
        stat TEXT NOT NULL, started_at TEXT NOT NULL, baseline_value REAL NOT NULL,
        baseline_spread REAL NOT NULL, baseline_bottom REAL NOT NULL,
        baseline_games INTEGER NOT NULL, block_games INTEGER NOT NULL,
        status TEXT NOT NULL, result REAL, saved REAL, closed_at TEXT)""")
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_player_goals_active "
                 "ON player_goals(discord_id) WHERE status = 'active'")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_player_goals_player "
                 "ON player_goals(discord_id, id)")


def _query(db, sql, args=()):
    with db._lock:
        conn = db._get_connection()
        try:
            with conn:
                cursor = conn.execute(sql, args)
                return cursor.fetchall() if cursor.description else cursor.rowcount
        finally:
            conn.close()


def _read(row) -> SavedGoal:
    base = Usual(row["baseline_value"], row["baseline_spread"], row["baseline_bottom"],
                 row["baseline_games"])
    goal = Goal(row["stat"], datetime.fromisoformat(row["started_at"]), base, row["block_games"])
    closed = row["closed_at"]
    return SavedGoal(row["id"], goal, row["status"], row["result"], row["saved"],
                     datetime.fromisoformat(closed) if closed else None)


def latest(db, discord_id: int) -> Optional[SavedGoal]:
    """The active goal, or else the one that ended last. Dropped ones are forgotten."""
    rows = _query(db, "SELECT * FROM player_goals WHERE discord_id=? AND status<>? "
                      "ORDER BY status=? DESC, id DESC LIMIT 1", (discord_id, DROPPED, ACTIVE))
    return _read(rows[0]) if rows else None


def finished(db, discord_id: int, limit: int) -> List[SavedGoal]:
    """Goals that got a verdict, newest first."""
    return [_read(row) for row in _query(
        db, "SELECT * FROM player_goals WHERE discord_id=? AND status NOT IN (?, ?) "
            "ORDER BY id DESC LIMIT ?", (discord_id, ACTIVE, DROPPED, limit))]


def start(db, discord_id: int, goal: Goal) -> None:
    """Make ``goal`` the player's one active goal, dropping the one before it."""
    now = datetime.now(timezone.utc).isoformat()
    with db._lock:
        conn = db._get_connection()
        try:
            with conn:
                conn.execute("UPDATE player_goals SET status=?, closed_at=? "
                             "WHERE discord_id=? AND status=?",
                             (DROPPED, now, discord_id, ACTIVE))
                conn.execute(
                    "INSERT INTO player_goals (discord_id, stat, started_at, baseline_value, "
                    "baseline_spread, baseline_bottom, baseline_games, block_games, status) "
                    "VALUES (?,?,?,?,?,?,?,?,?)",
                    (discord_id, goal.stat, goal.started_at.isoformat(), *goal.baseline,
                     goal.block_games, ACTIVE))
        finally:
            conn.close()


def close(db, saved: SavedGoal, verdict: str, result: float, better_by: float) -> None:
    """Store a verdict, unless the goal was closed or extended in the meantime."""
    _query(db, "UPDATE player_goals SET status=?, result=?, saved=?, closed_at=? "
               "WHERE id=? AND status=? AND block_games=?",
           (verdict, result, better_by, datetime.now(timezone.utc).isoformat(),
            saved.id, ACTIVE, saved.goal.block_games))


def extend(db, discord_id: int, goal_id: int) -> bool:
    """Give a goal that was not reached twenty more games, once, as long as it
    is still the player's latest."""
    return bool(_query(
        db, "UPDATE player_goals SET status=?, block_games=?, result=NULL, saved=NULL, "
            "closed_at=NULL WHERE id=? AND discord_id=? AND block_games<? "
            "AND status IN ('better', 'flat', 'slipped') AND id=("
            "SELECT MAX(id) FROM player_goals WHERE discord_id=? AND status<>?)",
        (ACTIVE, EXTENDED_GAMES, goal_id, discord_id, EXTENDED_GAMES, discord_id, DROPPED)))


# ---------------------------------------------------------------------------
# Rows
# ---------------------------------------------------------------------------

def with_doubles(db, rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The rows with ``multikills_2k``, for as long as ``get_trend_rows`` leaves
    it out. Delete this once it doesn't."""
    if not rows or 'multikills_2k' in rows[0]:
        return rows
    found = {}
    for puuid in {r['puuid'] for r in rows}:
        found.update({(puuid, r["match_id"]): r["multikills_2k"] for r in _query(
            db, "SELECT match_id, multikills_2k FROM player_match_stats WHERE puuid=?", (puuid,))})
    return [dict(r, multikills_2k=found.get((r['puuid'], r['match_id']))) for r in rows]


def teammates(db, discord_id: int, rows: Iterable[Dict[str, Any]]) -> Dict[str, int]:
    """Match id -> how many other linked players were on the player's team."""
    mine = {r['match_id']: r for r in rows}
    ids, result = sorted(mine), {}
    for at in range(0, len(ids), 300):
        batch = ids[at:at + 300]
        others: Dict[str, set] = {}
        for row in _query(db, "SELECT l.match_id, l.mode, l.team, l.won, a.discord_id "
                              "FROM player_match_light l "
                              "JOIN valorant_accounts a ON a.puuid = l.puuid "
                              "WHERE a.discord_id<>? AND l.match_id IN ({})".format(
                                  ",".join("?" * len(batch))), (discord_id, *batch)):
            if stack_insights.same_team(dict(row), mine[row["match_id"]]):
                others.setdefault(row["match_id"], set()).add(row["discord_id"])
        result.update({m: len(others.get(m, ())) for m in batch})
    return result

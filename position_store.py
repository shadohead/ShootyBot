"""Versioned formation persistence, independent of raw Henrik cache eviction."""

import asyncio
import json
import logging

from position_geometry import geometry_cache
from positions import RULES_VERSION, analyze_positions


def init_schema(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS match_position_analysis (
        match_id TEXT PRIMARY KEY, rules_version TEXT NOT NULL,
        geometry_hash TEXT NOT NULL, fact_count INTEGER NOT NULL)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS match_round_positions (
        match_id TEXT NOT NULL, team TEXT NOT NULL, round_index INTEGER NOT NULL,
        phase TEXT NOT NULL, rules_version TEXT NOT NULL, geometry_hash TEXT NOT NULL,
        fact_json TEXT NOT NULL, PRIMARY KEY (match_id, team, round_index, phase))""")


def status(db, match_id):
    with db._lock:
        conn = db._get_connection()
        try:
            row = conn.execute(
                "SELECT * FROM match_position_analysis WHERE match_id=?", (match_id,)
            ).fetchone()
            return dict(row) if row else None
        finally:
            conn.close()


def unanalysed(db, match_ids, geometry_hash):
    """The match ids with no analysis under the current rules and geometry."""
    ids = sorted(set(match_ids))
    current = set()
    with db._lock:
        conn = db._get_connection()
        try:
            for start in range(0, len(ids), 300):
                batch = ids[start : start + 300]
                current.update(
                    r[0]
                    for r in conn.execute(
                        "SELECT match_id FROM match_position_analysis WHERE match_id IN "
                        "({}) AND rules_version=? AND geometry_hash=?".format(
                            ",".join("?" for _ in batch)
                        ),
                        (*batch, RULES_VERSION, geometry_hash),
                    )
                )
        finally:
            conn.close()
    return set(ids) - current


def record(
    db, match_id, match, geometry=None, rules_version=RULES_VERSION, side_resolver=None
):
    """Analyze once per version. Replace facts and status in one transaction."""
    geometry = geometry_cache.snapshot() if geometry is None else geometry
    version = (rules_version, geometry["hash"])

    def is_current():
        old = status(db, match_id)
        return old and (old["rules_version"], old["geometry_hash"]) == version

    if is_current():
        return False
    # Not under the lock: this takes long enough to hold up the whole bot.
    facts = analyze_positions(match, geometry, rules_version, side_resolver)
    with db._lock:
        if is_current():        # someone else was faster
            return False
        conn = db._get_connection()
        try:
            with conn:
                conn.execute(
                    "DELETE FROM match_round_positions WHERE match_id=?", (match_id,)
                )
                conn.executemany(
                    "INSERT INTO match_round_positions VALUES (?,?,?,?,?,?,?)",
                    [
                        (
                            match_id,
                            f["team"],
                            f["round_index"],
                            f["phase"],
                            *version,
                            json.dumps(
                                dict(
                                    f, match_id=match_id, geometry_hash=geometry["hash"]
                                ),
                                separators=(",", ":"),
                            ),
                        )
                        for f in facts
                    ],
                )
                conn.execute(
                    "INSERT OR REPLACE INTO match_position_analysis VALUES (?,?,?,?)",
                    (match_id, *version, len(facts)),
                )
        finally:
            conn.close()
    return True


def load(db, match_ids):
    """Bound SQL parameters and load only compact facts for selected games."""
    result = []
    ids = sorted(set(match_ids))
    with db._lock:
        conn = db._get_connection()
        try:
            for start in range(0, len(ids), 300):
                batch = ids[start : start + 300]
                query = (
                    "SELECT fact_json FROM match_round_positions WHERE match_id IN ({})"
                )
                result.extend(
                    json.loads(r[0])
                    for r in conn.execute(
                        query.format(",".join("?" for _ in batch)), batch
                    )
                )
        finally:
            conn.close()
    return result


_backfill_task = None
BACKFILL_BATCH = 3


def schedule_cached_backfill(db, match_ids, side_resolver=None):
    """Only retained raw JSON, no Henrik requests, one bounded worker globally."""
    global _backfill_task
    geometry_cache.schedule_refresh()
    if _backfill_task is not None and not _backfill_task.done():
        return

    def work():
        geometry = geometry_cache.snapshot()
        count = 0
        for mid in dict.fromkeys(match_ids):
            old = status(db, mid)
            if old and (old["rules_version"], old["geometry_hash"]) == (
                RULES_VERSION,
                geometry["hash"],
            ):
                continue
            match = db.get_stored_match(mid)
            if match:
                record(db, mid, match, geometry, side_resolver=side_resolver)
                count += 1
                if count >= BACKFILL_BATCH:
                    break

    async def run():
        try:
            await asyncio.to_thread(work)
        except Exception:
            logging.exception("Cached formation analysis failed")

    _backfill_task = asyncio.get_running_loop().create_task(run())

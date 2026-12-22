"""Past matches that could not be analysed, so nobody keeps asking for them.

Henrik no longer has some old matches, and a few come without usable rounds.
Each failure buys ``RETRY_DAYS`` of peace, and after ``MAX_ATTEMPTS`` the match
is left alone for good. Only a real answer about the match belongs here:
an outage or a rate limit says nothing about it (see
``ValorantClient.analyse_match``).
"""

from datetime import datetime, timedelta, timezone

RETRY_DAYS = 7
MAX_ATTEMPTS = 3


def init_schema(conn):
    tables = {row[0] for row in conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table'")}
    if "site_fetch_failures" in tables and "match_failures" not in tables:
        # The stats site kept this list first, under its own name.
        conn.execute("ALTER TABLE site_fetch_failures RENAME TO match_failures")
    conn.execute("""CREATE TABLE IF NOT EXISTS match_failures (
        match_id TEXT PRIMARY KEY, attempts INTEGER NOT NULL,
        last_attempt TEXT NOT NULL)""")


def blocked(db, now=None):
    """Ids of the matches not worth asking for now, or ever again."""
    retry_before = (now or datetime.now(timezone.utc)) - timedelta(days=RETRY_DAYS)
    with db._lock:
        conn = db._get_connection()
        try:
            rows = conn.execute("SELECT * FROM match_failures").fetchall()
        finally:
            conn.close()
    return {row["match_id"] for row in rows
            if row["attempts"] >= MAX_ATTEMPTS
            or datetime.fromisoformat(row["last_attempt"]) > retry_before}


def record(db, match_id, now=None):
    now = now or datetime.now(timezone.utc)
    with db._lock:
        conn = db._get_connection()
        try:
            with conn:
                conn.execute(
                    """INSERT INTO match_failures VALUES (?, 1, ?)
                       ON CONFLICT(match_id) DO UPDATE SET
                           attempts = attempts + 1, last_attempt = excluded.last_attempt""",
                    (match_id, now.isoformat()))
        finally:
            conn.close()

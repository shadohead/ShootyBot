"""The tables of the bot: what a new database gets, and what an old one keeps."""

import sqlite3

import pytest

from database import DatabaseManager


@pytest.fixture
def db(tmp_path):
    return DatabaseManager(str(tmp_path / 'test.db'))


def count(db, table):
    conn = sqlite3.connect(db.db_path)
    try:
        return conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
    finally:
        conn.close()


@pytest.mark.parametrize('table, key, fill', [
    ('henrik_matches', 'match_id', lambda db, i: db.store_match(f'm{i}', {'val': i})),
    ('henrik_accounts', 'account_key', lambda db, i: db.store_account({'puuid': f'p{i}'}))])
def test_a_cache_that_is_too_large_drops_what_was_read_longest_ago(db, table, key, fill):
    for i in range(8):
        fill(db, i)
    conn = db._get_connection()
    db._make_room(conn, table, key, max_size_mb=1)
    assert count(db, table) == 8
    db._make_room(conn, table, key, max_size_mb=0)
    left = {row[0] for row in conn.execute(f"SELECT {key} FROM {table}")}
    conn.close()
    assert left == {f'{key[0].replace("a", "p")}{i}' for i in range(2, 8)}


def test_the_table_of_an_older_version_is_left_alone(tmp_path):
    """Nothing uses it any more, but that version can still be put back."""
    path = str(tmp_path / 'test.db')
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE henrik_player_stats (stats_key TEXT PRIMARY KEY)")
    conn.execute("INSERT INTO henrik_player_stats VALUES ('kept')")
    conn.commit()
    conn.close()
    assert count(DatabaseManager(path), 'henrik_player_stats') == 1

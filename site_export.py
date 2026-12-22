"""Build the data behind the stats site.

Syncs a roster of Riot accounts from Henrik into the same SQLite tables the
bot uses, analyses as many full matches as the time budget allows, and writes
the static JSON the Svelte site in ``site/`` reads. Runs in GitHub Actions on
a schedule (see ``.github/workflows/site.yml``); it never runs on the Pi.

    SHOOTY_ROSTER='[{"name": "Ming", "accounts": ["name#tag"]}]' \\
        python3 site_export.py --out site/static/data

State lives in ``DATA_DIR``. ``--save-state`` / ``--load-state`` move the part
worth keeping between runs (everything but raw match payloads) as one file.
"""

import argparse
import asyncio
import gzip
import json
import logging
import os
import re
import shutil
import sqlite3
import sys
import time
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, NamedTuple, Optional, Sequence, Tuple

SCHEMA_VERSION = 1
# Requests left in Henrik's per-minute window for the bot, which shares the key.
RATE_RESERVE = 25
# A full match that could not be fetched or analysed is retried this often.
RETRY_DAYS = 7
MAX_ATTEMPTS = 3

# Per-match columns of a player file, in order. The first block is the trend
# row every view computes from (see database._trend_row); the second holds the
# extra counters of analysed matches, null wherever has_rich is 0.
ROW_COLUMNS = (
    'puuid', 'match_id', 'mode', 'map', 'agent', 'started_at',
    'kills', 'deaths', 'assists', 'score', 'headshots', 'bodyshots', 'legshots',
    'damage_made', 'damage_received', 'won', 'rounds_played', 'team',
    'has_rich', 'kast_rounds', 'first_bloods', 'first_deaths', 'rounds_survived',
    'multikills_3k', 'multikills_4k', 'multikills_5k',
    'pistol_rounds_won', 'pistol_rounds_played', 'practice_covered',
    'analysis_version', 'analysis_valid', 'observed_rounds', 'has_sides',
    'atk_rounds', 'atk_wins', 'atk_kills', 'atk_deaths',
    'def_rounds', 'def_wins', 'def_kills', 'def_deaths',
)
EXTRA_COLUMNS = (
    'multikills_2k', 'eco_rounds_won', 'eco_rounds_played',
    'clutches_attempted', 'clutches_won', 'weapon_kills',
    'plants', 'defuses', 'ninja_defuses', 'money_spent', 'loadout_value_total',
    'rounds_with_economy', 'most_expensive_death', 'fastest_kill_ms',
    'longest_kill_distance', 'friendly_fire_damage', 'friendly_fire_received',
    'afk_rounds', 'ability_casts',
)
_EXTRA_FROM_ROW = ('multikills_2k', 'eco_rounds_won', 'eco_rounds_played')
_CLUTCH_KEYS = ('1v1', '1v2', '1v3', '1v4', '1v5')
# Formation fact fields the site reads (see position_insights).
FACT_COLUMNS = (
    'match_id', 'team', 'round_index', 'map', 'side', 'won', 'eligible', 'excluded',
    'snapshot_ms', 'within_15s', 'cluster_sizes', 'region_counts', 'isolated_puuid',
    'rules_version', 'geometry_hash',
)
# Tables that hold raw Henrik payloads or bot-only state. They are dropped from
# the saved state: payloads are large and refetchable, the rest is never used,
# and what someone is working on is private.
_STATE_DROP = ('henrik_matches', 'henrik_player_stats', 'match_replays', 'player_goals')


class Member(NamedTuple):
    id: str
    name: str
    riot_ids: Tuple[Tuple[str, str], ...]     # (username, tag)


class Account(NamedTuple):
    key: str            # short public id used in the exported files
    member_id: str
    username: str
    tag: str
    puuid: str


def slug(name: str) -> str:
    """A URL-safe id: accents folded to plain letters, the rest to dashes."""
    plain = unicodedata.normalize('NFKD', name).encode('ascii', 'ignore').decode()
    return re.sub(r'[^a-z0-9]+', '-', plain.lower()).strip('-') or 'player'


def parse_roster(text: str) -> List[Member]:
    """The roster from its JSON form.

    A list whose items are either ``"name#tag"`` or
    ``{"name": "Shown name", "accounts": ["name#tag", "alt#tag"]}``.
    """
    try:
        raw = json.loads(text)
    except ValueError as e:
        raise ValueError(f"The roster is not valid JSON: {e}")
    if not isinstance(raw, list) or not raw:
        raise ValueError("The roster must be a non-empty JSON list")
    members, used_ids, used_accounts = [], set(), set()
    for item in raw:
        if isinstance(item, str):
            item = {'name': item.split('#')[0], 'accounts': [item]}
        if not isinstance(item, dict) or not item.get('accounts'):
            raise ValueError(f"Roster entry needs accounts: {item!r}")
        riot_ids = []
        for riot_id in item['accounts']:
            username, _, tag = str(riot_id).strip().rpartition('#')
            if not username or not tag:
                raise ValueError(f"Riot ID must look like name#tag: {riot_id!r}")
            folded = (username.lower(), tag.lower())
            if folded in used_accounts:
                raise ValueError(f"{riot_id} is listed twice in the roster")
            used_accounts.add(folded)
            riot_ids.append((username, tag))
        name = str(item.get('name') or riot_ids[0][0]).strip()
        base = member_id = slug(name)
        n = 2
        while member_id in used_ids:
            member_id = f"{base}-{n}"
            n += 1
        used_ids.add(member_id)
        members.append(Member(member_id, name, tuple(riot_ids)))
    if len(members) > 40:
        raise ValueError("The roster is limited to 40 members")
    return members


# ---------------------------------------------------------------------------
# Saved state
# ---------------------------------------------------------------------------

def _db_path() -> Path:
    from config import DATA_DIR
    return Path(DATA_DIR) / 'shooty_bot.db'


def load_state(path: Path) -> bool:
    """Restore a saved state file into DATA_DIR. False when there is none.

    A damaged file stops the run instead of starting over: an export built on
    an empty database would publish a site with most of its history missing.
    """
    if not path.exists() or path.stat().st_size == 0:
        return False
    target = _db_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    incoming = target.with_name(target.name + '.incoming')
    try:
        with gzip.open(path, 'rb') as source, open(incoming, 'wb') as out:
            shutil.copyfileobj(source, out)
        conn = sqlite3.connect(incoming)
        try:
            ok = conn.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
        finally:
            conn.close()
    except (OSError, EOFError, sqlite3.DatabaseError):
        ok = False
    if not ok:
        incoming.unlink(missing_ok=True)
        raise RuntimeError(f"Saved state {path} is damaged; refusing to build on it")
    # Only a verified file replaces what DATA_DIR held, write-ahead log included.
    for suffix in ('-wal', '-shm'):
        Path(str(target) + suffix).unlink(missing_ok=True)
    os.replace(incoming, target)
    return True


def save_state(path: Path) -> int:
    """Write DATA_DIR's database, minus raw payloads, as one gzip file."""
    source = _db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    work = path.with_suffix('.tmp.db')
    work.unlink(missing_ok=True)
    conn = sqlite3.connect(source)
    try:
        conn.execute('PRAGMA wal_checkpoint(TRUNCATE)')
        conn.execute('VACUUM INTO ?', (str(work),))
    finally:
        conn.close()
    conn = sqlite3.connect(work)
    try:
        for table in _STATE_DROP:
            conn.execute(f'DELETE FROM {table}')
        conn.commit()
        conn.execute('VACUUM')
    finally:
        conn.close()
    partial = path.with_suffix(path.suffix + '.part')
    with open(work, 'rb') as source_file, gzip.open(partial, 'wb', compresslevel=6) as out:
        shutil.copyfileobj(source_file, out)
    work.unlink()
    os.replace(partial, path)
    return path.stat().st_size


def _init_export_tables(db) -> None:
    with db._lock:
        conn = db._get_connection()
        try:
            conn.execute("""CREATE TABLE IF NOT EXISTS site_fetch_failures (
                match_id TEXT PRIMARY KEY, attempts INTEGER NOT NULL,
                last_attempt TEXT NOT NULL)""")
            conn.commit()
        finally:
            conn.close()


def _blocked_matches(db, now: datetime) -> set:
    """Matches not worth fetching again yet: failed recently or too often."""
    with db._lock:
        conn = db._get_connection()
        try:
            rows = conn.execute(
                'SELECT match_id, attempts, last_attempt FROM site_fetch_failures').fetchall()
        finally:
            conn.close()
    blocked = set()
    for row in rows:
        age = now - datetime.fromisoformat(row['last_attempt'])
        if row['attempts'] >= MAX_ATTEMPTS or age.days < RETRY_DAYS:
            blocked.add(row['match_id'])
    return blocked


def _record_failure(db, match_id: str, now: datetime) -> None:
    with db._lock:
        conn = db._get_connection()
        try:
            conn.execute(
                """INSERT INTO site_fetch_failures VALUES (?, 1, ?)
                   ON CONFLICT(match_id) DO UPDATE SET
                       attempts = attempts + 1, last_attempt = excluded.last_attempt""",
                (match_id, now.isoformat()))
            conn.commit()
        finally:
            conn.close()


# ---------------------------------------------------------------------------
# Sync
# ---------------------------------------------------------------------------

class SyncReport(NamedTuple):
    accounts: List[Account]
    unresolved: List[str]           # Riot IDs Henrik could not find
    sync_failed: List[str]          # Riot IDs whose history sync failed
    ranks: Dict[str, Dict[str, Any]]    # account key -> rank
    analysed: int                   # full matches analysed this run
    failed: int                     # full matches that could not be analysed
    pending: int                    # full matches still waiting for analysis
    requests: int                   # Henrik requests made this run


async def sync_roster(members: Sequence[Member], minutes: float) -> SyncReport:
    """Bring every roster account up to date, then analyse full matches until
    the time budget runs out. Progress is saved match by match, so a later run
    carries on where this one stopped."""
    import trends
    from database import database_manager as db
    from position_geometry import geometry_cache
    from position_store import unanalysed
    from valorant_client import valorant_client as client

    deadline = time.monotonic() + minutes * 60
    client.follow_server_limit = True
    client.rate_reserve = RATE_RESERVE
    requests = 0
    real_request = client._make_request

    async def counted(*args, **kwargs):
        nonlocal requests
        response = await real_request(*args, **kwargs)
        if not response.cached:
            requests += 1
        return response
    client._make_request = counted

    _init_export_tables(db)
    try:
        await asyncio.to_thread(geometry_cache.refresh)
    except Exception as e:      # last-good geometry still serves
        logging.warning(f"Map geometry refresh failed: {e}")

    accounts, unresolved = [], []
    for member in members:
        for index, (username, tag) in enumerate(member.riot_ids):
            info = await client.get_account_info(username, tag)
            puuid = (info or {}).get('puuid')
            if not puuid:
                unresolved.append(f"{username}#{tag}")
                continue
            accounts.append(Account(f"{member.id}.{index}", member.id,
                                    info.get('name') or username,
                                    info.get('tag') or tag, puuid))

    sync_failed, ranks = [], {}
    for account in accounts:
        stored = await client.sync_light_matches(
            {'username': account.username, 'tag': account.tag, 'puuid': account.puuid},
            force=True)
        if stored is None:
            sync_failed.append(f"{account.username}#{account.tag}")
        rank = await client.get_mmr(account.username, account.tag, puuid=account.puuid)
        if rank:
            ranks[account.key] = {k: rank.get(k) for k in ('tier', 'rr', 'peak')}

    puuids = [a.puuid for a in accounts]
    now = datetime.now(timezone.utc)
    queue = _analysis_queue(db, trends, unanalysed, geometry_cache, puuids,
                            _blocked_matches(db, now))
    analysed = failed = 0
    for match_id in queue:
        if time.monotonic() >= deadline:
            break
        ok = False
        try:
            match = await client.get_match_details(match_id)
            if match and client.record_match_stats_for_players(match, puuids):
                ok = True
        except Exception as e:
            logging.warning(f"Analysing {match_id} failed: {e}")
        if ok:
            analysed += 1
        else:
            failed += 1
            _record_failure(db, match_id, now)
    pending = len(_analysis_queue(db, trends, unanalysed, geometry_cache, puuids,
                                  _blocked_matches(db, datetime.now(timezone.utc))))
    return SyncReport(accounts, unresolved, sync_failed, ranks, analysed, failed,
                      pending, requests)


def _analysis_queue(db, trends, unanalysed, geometry_cache, puuids, blocked) -> List[str]:
    """Round-based matches whose round or formation analysis is missing or
    stale, newest first, each match once."""
    newest: Dict[str, str] = {}
    for puuid in puuids:
        for row in db.get_trend_rows([puuid]):
            if row.get('mode') in trends.ROUND_MODES and row.get('rounds_played'):
                started = row.get('started_at') or ''
                if started > newest.get(row['match_id'], ''):
                    newest[row['match_id']] = started
    stale = set()
    for puuid in puuids:
        stale.update(row['match_id'] for row in db.get_trend_rows([puuid])
                     if row['match_id'] in newest and trends.needs_analysis(row))
    stale |= unanalysed(db, newest, geometry_cache.snapshot()['hash'])
    return sorted(stale - blocked, key=lambda m: newest[m], reverse=True)


# ---------------------------------------------------------------------------
# Export
# ---------------------------------------------------------------------------

def _extras(stats_row: Optional[Dict[str, Any]]) -> List[Any]:
    """The extra counters of one analysed match, in EXTRA_COLUMNS order."""
    if not stats_row:
        return [None] * len(EXTRA_COLUMNS)
    extra = stats_row.get('extra') or {}
    values: Dict[str, Any] = {key: stats_row.get(key) for key in _EXTRA_FROM_ROW}
    for field in ('clutches_attempted', 'clutches_won'):
        counts = stats_row.get(field) or {}
        values[field] = [counts.get(key, 0) for key in _CLUTCH_KEYS]
    values['weapon_kills'] = stats_row.get('weapon_kills') or {}
    for key in EXTRA_COLUMNS:
        if key not in values:
            values[key] = extra.get(key)
    return [values[key] for key in EXTRA_COLUMNS]


def export_player(db, member: Member, accounts: Sequence[Account]) -> Dict[str, Any]:
    """One member's matches across their accounts, oldest first, columnar."""
    key_of = {a.puuid: a.key for a in accounts}
    stats: Dict[Tuple[str, str], Dict[str, Any]] = {}
    for account in accounts:
        for row in db.get_player_match_stats(account.puuid, limit=1_000_000):
            stats[(account.puuid, row['match_id'])] = row
    rows = []
    for row in db.get_trend_rows(list(key_of)):
        values = [row.get(column) for column in ROW_COLUMNS]
        values[0] = key_of[row['puuid']]
        values[ROW_COLUMNS.index('analysis_valid')] = int(bool(row.get('analysis_valid')))
        rich = stats.get((row['puuid'], row['match_id'])) if row.get('has_rich') else None
        rows.append(values + _extras(rich))
    return {'id': member.id, 'columns': list(ROW_COLUMNS + EXTRA_COLUMNS), 'rows': rows}


def export_formations(db, accounts: Sequence[Account], rules_version: str,
                      geometry_hash: str) -> Dict[str, Any]:
    """Formation facts for the roster's own team in matches two or more
    members shared. Other players' ids never leave the database."""
    from position_store import load
    key_of = {a.puuid: a.key for a in accounts}
    teams: Dict[Tuple[str, str], set] = {}
    for account in accounts:
        for row in db.get_trend_rows([account.puuid]):
            team = str(row.get('team') or '').lower()
            if team in ('red', 'blue'):
                teams.setdefault((row['match_id'], team), set()).add(account.member_id)
    shared = {key for key, members in teams.items() if len(members) >= 2}
    facts = []
    for fact in load(db, {match_id for match_id, _ in shared}):
        if (fact['match_id'], fact['team']) not in shared:
            continue
        values = [fact.get(column) for column in FACT_COLUMNS]
        isolated = fact.get('isolated_puuid')
        if isolated:
            # A possible lurk by someone outside the roster still shapes the
            # round; it just cannot be attributed to a member.
            values[FACT_COLUMNS.index('isolated_puuid')] = key_of.get(isolated, 'other')
        facts.append(values)
    facts.sort(key=lambda f: (f[0], f[1], f[2]))
    return {'rules_version': rules_version, 'geometry_hash': geometry_hash,
            'columns': list(FACT_COLUMNS), 'facts': facts}


def write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_suffix('.part')
    partial.write_text(json.dumps(payload, separators=(',', ':'), ensure_ascii=False),
                       encoding='utf-8')
    os.replace(partial, path)


def export_site(out: Path, members: Sequence[Member], report: SyncReport,
                now: Optional[datetime] = None) -> Dict[str, Any]:
    """Write every data file and return the meta document."""
    import trends
    from config import TRENDS_TIMEZONE, VALORANT_REGION
    from database import database_manager as db
    from position_geometry import geometry_cache
    from positions import RULES_VERSION

    now = now or datetime.now(timezone.utc)
    geometry_hash = geometry_cache.snapshot()['hash']
    by_member: Dict[str, List[Account]] = {}
    for account in report.accounts:
        by_member.setdefault(account.member_id, []).append(account)

    players_dir = out / 'players'
    if players_dir.exists():
        shutil.rmtree(players_dir)
    listed = []
    for member in members:
        accounts = by_member.get(member.id, [])
        player = export_player(db, member, accounts)
        write_json(players_dir / f"{member.id}.json", player)
        mode_at = player['columns'].index('mode')
        rich_at = player['columns'].index('has_rich')
        rounds_at = player['columns'].index('rounds_played')
        started_at = player['columns'].index('started_at')
        round_rows = [r for r in player['rows']
                      if r[mode_at] in trends.ROUND_MODES and r[rounds_at]]
        listed.append({
            'id': member.id,
            'name': member.name,
            'accounts': [{'key': a.key, 'riot_id': f"{a.username}#{a.tag}",
                          'rank': report.ranks.get(a.key)} for a in accounts],
            'games': len(player['rows']),
            'round_games': len(round_rows),
            'analysed_games': sum(1 for r in round_rows if r[rich_at]),
            'first_game': player['rows'][0][started_at] if player['rows'] else None,
            'last_game': player['rows'][-1][started_at] if player['rows'] else None,
        })
    formations = export_formations(db, report.accounts, RULES_VERSION, geometry_hash)
    write_json(out / 'formations.json', formations)

    meta = {
        'schema': SCHEMA_VERSION,
        'generated_at': now.isoformat(),
        'timezone': TRENDS_TIMEZONE,
        'region': VALORANT_REGION,
        # Where the site's "Add a player" requests go; GitHub Actions sets it.
        'repository': os.getenv('GITHUB_REPOSITORY') or None,
        'members': listed,
        'analysis': {'analysis_version': trends.ANALYSIS_VERSION,
                     'rules_version': RULES_VERSION, 'geometry_hash': geometry_hash},
        'sync': {'unresolved': report.unresolved, 'failed': report.sync_failed,
                 'analysed': report.analysed, 'analysis_failed': report.failed,
                 'pending_analysis': report.pending, 'requests': report.requests,
                 'formation_rounds': len(formations['facts'])},
    }
    write_json(out / 'meta.json', meta)
    return meta


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--out', type=Path, default=Path('site/static/data'))
    parser.add_argument('--roster', type=Path,
                        help='Roster JSON file (default: the SHOOTY_ROSTER variable)')
    parser.add_argument('--minutes', type=float, default=20,
                        help='Time budget for analysing full matches')
    parser.add_argument('--load-state', type=Path)
    parser.add_argument('--save-state', type=Path)
    parser.add_argument('--no-sync', action='store_true',
                        help='Export what DATA_DIR already holds, without calling Henrik')
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format='%(levelname)s %(message)s')

    text = args.roster.read_text() if args.roster else os.getenv('SHOOTY_ROSTER', '')
    if not text.strip():
        print('No roster: set SHOOTY_ROSTER or pass --roster.', file=sys.stderr)
        return 2
    try:
        members = parse_roster(text)
    except ValueError as e:
        print(f"Roster error: {e}", file=sys.stderr)
        return 2

    if args.load_state and load_state(args.load_state):
        logging.info(f"Restored state from {args.load_state}")

    # Imported after the state is in place: the database opens on import.
    from config import HENRIK_API_KEY
    from valorant_client import close_valorant_client

    async def run() -> SyncReport:
        try:
            if args.no_sync:
                return await _offline_report(members)
            if not HENRIK_API_KEY:
                raise SystemExit('HENRIK_API_KEY is not set.')
            return await sync_roster(members, args.minutes)
        finally:
            await close_valorant_client()

    report = asyncio.run(run())
    meta = export_site(args.out, members, report)
    if args.save_state:
        size = save_state(args.save_state)
        logging.info(f"Saved state to {args.save_state} ({size / 1e6:.1f} MB)")
    sync = meta['sync']
    logging.info(
        f"Exported {len(meta['members'])} members, {sum(m['games'] for m in meta['members'])} "
        f"games, {sync['formation_rounds']} formation rounds. Analysed {sync['analysed']} "
        f"matches ({sync['analysis_failed']} failed, {sync['pending_analysis']} pending) "
        f"with {sync['requests']} Henrik requests.")
    if not report.accounts:
        print('No roster account could be resolved.', file=sys.stderr)
        return 1
    # A partly failed sync still publishes what is known; the site says so.
    return 0


async def _offline_report(members: Sequence[Member]) -> SyncReport:
    """Accounts already known to the database, for --no-sync."""
    from database import database_manager as db
    accounts, unresolved = [], []
    for member in members:
        for index, (username, tag) in enumerate(member.riot_ids):
            info = db.get_stored_account(username=username, tag=tag)
            if info and info.get('puuid'):
                accounts.append(Account(f"{member.id}.{index}", member.id,
                                        info.get('name') or username,
                                        info.get('tag') or tag, info['puuid']))
            else:
                unresolved.append(f"{username}#{tag}")
    return SyncReport(accounts, unresolved, [], {}, 0, 0, 0, 0)


if __name__ == '__main__':
    sys.exit(main())

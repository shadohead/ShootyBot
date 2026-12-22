"""A made-up evening: who plays, what they usually do, and matches together."""

import random
from datetime import datetime, timedelta, timezone
from typing import NamedTuple

import coach
from round_replay import build
from tests import seasons
from tests.matches import game

NOW = datetime.now(timezone.utc).replace(microsecond=0)


class Person(NamedTuple):
    id: int
    name: str
    puuid: str                  # a name tag of the made-up matches' red team


NOVA, MIKA, JUNO, KAI = (Person(700000000000000100 + i, name, f'red{i}')
                         for i, name in enumerate(('Nova', 'Mika', 'Juno', 'Kai')))


def session(db, people, start, end=None, channel=50, name='evening', by=None):
    """A session as the database keeps it, with ``people`` queued."""
    db.create_session(name, channel, (by or people[0]).id)
    for person in people:
        db.add_session_participant(name, person.id)
    with db._get_connection() as conn:
        conn.execute("UPDATE sessions SET start_time = ?, end_time = ? WHERE session_id = ?",
                     (start.isoformat(), end and end.isoformat(), name))
    return name


def history(db, person, games=60, seed=1, days_ago=60, **player):
    rows = seasons.season(games, seed, start=NOW - timedelta(days=days_ago), puuid=person.puuid,
                          **player)
    for r in rows:              # nobody met anybody before tonight
        r['match_id'] = f"{person.puuid}-{r['match_id']}"
    seasons.store(db, person.id, rows, person.puuid, person.name)
    return rows


def match(db, people, at, result=(13, 7), map_name='Ascent', seed=1, name=None, rank='Gold 1',
          strangers=(), **player):
    """``people`` in one match on the red team, with what they did in it stored.
    Returns its replay, in which red's others are called what ``strangers`` says."""
    ours, theirs = result
    name = name or f'match-{at:%d%H%M}'
    for k, person in enumerate(people):
        row = seasons.game(random.Random(100 * seed + k), at, puuid=person.puuid, **player)
        share = sum(result) / row['rounds_played']
        row.update({f: round(v * share) for f, v in row.items()
                    if isinstance(v, int) and f not in ('won', 'has_rich', 'analysis_version')
                    and not isinstance(v, bool)})
        row.update(match_id=name, map=map_name, rounds_played=ours + theirs,
                   won=None if ours == theirs else int(ours > theirs))
        seasons.store(db, person.id, [row], person.puuid, person.name)
    order = ['r'] * ours + ['b'] * theirs
    random.Random(seed).shuffle(order)
    raw = game(''.join(order), match_id=name)
    raw['metadata']['map'] = map_name
    for p in raw['players']['all_players']:
        p['name'] = dict(zip((q for q in ('red4', 'red3', 'red2') if q not in
                              {person.puuid for person in people}), strangers)).get(
                                  p['puuid'], p['name'])
        p['currenttier_patched'] = rank
    return build(raw)


def usual(db, person):
    return coach.ranked_games(db.get_trend_rows([person.puuid]))

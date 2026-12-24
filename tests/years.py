"""A made-up year: matches together, with their replays."""

import random
from datetime import datetime, timedelta, timezone

import replay_store
from tests import seasons
from tests.matches import game

WON, LOST = 'rb' * 7 + 'r' * 6, 'br' * 7 + 'b' * 6          # 13-7 and 7-13, close until 7-7
MAPS = ('Ascent', 'Bind', 'Haven')


class Made:
    """Fill it with ``match``. Players are called by their Discord ids."""

    def __init__(self, puuids):
        self.puuids = puuids                    # whose name tag in a match, by Discord id
        self.rows = {user: [] for user in puuids}
        self.raw = {}

    def match(self, at, results=WON, squad=None, map_name='Ascent', raw=None, puuids=None, **row):
        """One of the red team, all of ``squad`` in it. ``row`` changes what is saved of each."""
        name, puuids = f'match-{len(self.raw)}', {**self.puuids, **(puuids or {})}
        ours, theirs = results.count('r'), results.count('b')
        for user in squad or self.puuids:
            rnd = random.Random(1000 * len(self.raw) + user)
            made = seasons.game(rnd, at, puuid=puuids[user], agent=row.get('agent', 'Jett'))
            share = len(results) / made['rounds_played']
            made.update({key: round(value * share) for key, value in made.items()
                         if type(value) is int and key not in ('won', 'has_rich', 'analysis_version')})
            made.update({'match_id': name, 'map': map_name, 'rounds_played': len(results),
                         'won': None if ours == theirs else int(ours > theirs), **row})
            self.rows[user].append(made)
        raw = raw or game(results, match_id=name)
        raw['metadata'].update(map=map_name, matchid=name, game_start=at.timestamp())
        self.raw[name] = raw
        return name

    def evenings(self, number, matches=24, **options):
        """Three matches every other week, of which two are won."""
        start = datetime(number, 1, 10, 20, tzinfo=timezone.utc)
        for k in range(matches):
            self.match(start + timedelta(days=14 * (k // 3), minutes=45 * (k % 3)),
                       LOST if k % 3 == 1 else WON, map_name=MAPS[k % 3], **options)
        return self

    def replay(self, match):
        return replay_store.build(self.raw[match]) if match in self.raw else None

    def store(self, db, names):
        for user, rows in self.rows.items():
            for puuid in {row['puuid'] for row in rows}:
                seasons.store(db, user, [row for row in rows if row['puuid'] == puuid], puuid, names[user])
        for match, raw in self.raw.items():
            replay_store.record(db, match, raw)
        return self

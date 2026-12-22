"""Golden parity fixtures for the stats site.

The site's TypeScript maths (site/src/lib/stats) is a port of the bot's pure
Python statistics modules: trends, insights, stack_insights and
position_insights. This script builds deterministic fixture data, runs every
ported Python function over it and writes the answers as golden JSON to
site/src/lib/stats/golden. Two tests hold the ports together:

* site/src/lib/stats/parity.test.ts runs the TypeScript on the same inputs
  and asserts it returns the same numbers.
* tests/unit/test_site_parity.py regenerates the golden output in memory and
  asserts it still matches the committed files, so a change to the Python
  maths that is not mirrored into the golden files (and so the TypeScript)
  fails pytest.

Run from the repository root after changing the Python maths, then fix the
TypeScript until its parity test passes again:

    python3 site/parity/generate.py

Everything here is deterministic: the fixtures come from seeded
``random.Random`` generators and "now" is a fixed instant, never the clock.

One thing is pinned so the output is the same on every interpreter: float
sums. The bot runs Python 3.9, whose ``sum()`` adds left to right. Python 3.12
made ``sum()`` compensate for rounding error, which moves the last digits of
insights' means and variances and, for a stat that is the same in every game,
flips its ``spread == 0`` and ``w_mean == l_mean`` checks. ``build()`` runs
insights with the 3.9 behaviour (see ``plain_sum``), which is also what the
TypeScript does, so the golden files describe the numbers the bot shows.
"""

import json
import math
import os
import random
import sys
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from itertools import product

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import pytz  # noqa: E402

import insights  # noqa: E402
import position_insights  # noqa: E402
import stack_insights  # noqa: E402
import trends  # noqa: E402

GOLDEN_DIR = os.path.join(ROOT, 'site', 'src', 'lib', 'stats', 'golden')

UTC = timezone.utc
# The fixed "now" every range is measured from.
NOW = datetime(2026, 11, 20, 3, 30, tzinfo=UTC)
# US/Pacific changes its clocks on 2026-03-08 and 2026-11-01, both inside the
# fixture timeline.
PACIFIC = 'US/Pacific'
ZONES = (PACIFIC, 'UTC', 'Asia/Kolkata', 'Australia/Sydney', 'Europe/London')
MODE_ORDER = tuple(trends.MODES)
STAT_KEYS = tuple(trends.STATS)

ROW_FIELDS = (
    'puuid', 'match_id', 'mode', 'map', 'agent', 'started_at',
    'kills', 'deaths', 'assists', 'score', 'headshots', 'bodyshots', 'legshots',
    'damage_made', 'damage_received', 'won', 'rounds_played', 'team',
    'practice_covered', 'analysis_version', 'analysis_valid', 'observed_rounds',
    'has_rich', 'has_sides',
    # The round-analysis columns come last: they are NULL without analysis,
    # and data.json leaves a row's trailing nulls out.
    'kast_rounds', 'first_bloods', 'first_deaths', 'rounds_survived',
    'multikills_2k', 'multikills_3k', 'multikills_4k', 'multikills_5k',
    'pistol_rounds_won', 'pistol_rounds_played',
    'atk_rounds', 'atk_wins', 'atk_kills', 'atk_deaths',
    'def_rounds', 'def_wins', 'def_kills', 'def_deaths',
)
FACT_FIELDS = (
    'match_id', 'team', 'round_index', 'side', 'map', 'won', 'snapshot_ms',
    'within_15s', 'region_counts', 'cluster_sizes', 'isolated_puuid', 'eligible',
    'excluded', 'rules_version', 'geometry_hash',
)
# Every key trends.accumulate can produce, in a fixed order. The TypeScript
# Totals carries all of them, zero where Python has no key.
TOTAL_KEYS = (
    'games', 'kills', 'deaths', 'assists', 'score', 'headshots', 'bodyshots',
    'legshots', 'damage_made', 'damage_received', 'rounds', 'round_games',
    'round_score', 'round_kills', 'round_assists', 'round_damage_made',
    'round_damage_received',
    'decided', 'wins', 'rich_games', 'rich_rounds', 'kast_rounds', 'first_bloods',
    'first_deaths', 'rounds_survived', 'multikills_2k', 'multikills_3k',
    'multikills_4k', 'multikills_5k', 'pistol_rounds_won', 'pistol_rounds_played', 'atk_rounds',
    'atk_wins', 'atk_kills', 'atk_deaths', 'def_rounds', 'def_wins', 'def_kills',
    'def_deaths',
)

MAPS = ('Ascent', 'Bind', 'Haven', 'Lotus', 'Split', 'Sunset', 'Abyss')
AGENTS = ('Jett', 'Omen', 'Sova', 'Killjoy', 'Raze', 'Cypher', 'Sage', 'Clove')
ROUND_MODES = ('competitive', 'unrated', 'swiftplay', 'spikerush')

MEMBERS = ('ming', 'sam', 'kai', 'zoe', 'lee')
MAIN = {'ming': 'p-ming', 'sam': 'p-sam', 'kai': 'p-kai', 'zoe': 'p-zoe', 'lee': 'p-lee'}
SKILL = {'p-ming': 0.84, 'p-sam': 0.7, 'p-kai': 0.96, 'p-kai-alt': 0.6,
         'p-zoe': 0.76, 'p-lee': 0.66, 'p-shared': 0.72}
# How often an account plays alone on a day its member is not in a party.
SOLO_CHANCE = {'p-kai-alt': 0.04, 'p-shared': 0.05}
START_DAY = date(2026, 2, 16)
END_DAY = date(2026, 11, 19)
# Older rows carry no team, so "together" falls back to the shared result.
TEAM_SINCE = datetime(2026, 5, 10, tzinfo=UTC)
RICH_SINCE = datetime(2026, 4, 1, tzinfo=UTC)
# Position facts exist for the last 90 days only, so the all-time range
# falls under the coverage gate while the 90 day range passes it.
FACTS_SINCE = NOW - timedelta(days=90)
# Practice history is only known from here on, with a sync gap in August.
COVERED_SINCE = {'p-ming': datetime(2026, 6, 1, tzinfo=UTC),
                 'p-sam': datetime(2026, 7, 4, tzinfo=UTC),
                 'p-kai': datetime(2026, 5, 20, tzinfo=UTC),
                 'p-kai-alt': datetime(2026, 9, 1, tzinfo=UTC),
                 'p-lee': datetime(2026, 6, 15, tzinfo=UTC),
                 'p-shared': datetime(2026, 6, 1, tzinfo=UTC)}  # p-zoe: never
COVERAGE_GAP = (datetime(2026, 8, 10, tzinfo=UTC), datetime(2026, 8, 24, tzinfo=UTC))
# Sessions forced onto the hours around both clock changes, local midnight
# and the Sunday-to-Monday boundary in US/Pacific (UTC hour, minute).
FORCED_SESSIONS = {
    date(2026, 3, 2): (7, 20),      # Sunday night into Monday, PST
    date(2026, 3, 8): (7, 10),      # local midnight, then the spring change
    date(2026, 10, 26): (6, 25),    # Sunday night into Monday, PDT
    date(2026, 11, 1): (6, 15),     # local midnight, then the autumn change
}
CURRENT_GEOMETRY = 'geo-a'


# ---------------------------------------------------------------------------
# Fixture world
# ---------------------------------------------------------------------------

class World:
    """Every fixture row and fact, plus the named subsets cases refer to."""

    def __init__(self):
        self.rows = []          # row['_rid'] is its index here
        self.datasets = {}      # name -> [rid]
        self.facts = []         # fact['_fid'] is its index here
        self.fact_sets = {}     # name -> [fid]
        self.stacks = {}        # name -> [(member id, [dataset name])]
        self.entries = {}       # name -> [(member id, rid)] for one match

    def add_row(self, dataset, row):
        missing = set(ROW_FIELDS) - set(row)
        assert not missing, missing
        row['_rid'] = len(self.rows)
        self.rows.append(row)
        self.datasets.setdefault(dataset, []).append(row['_rid'])
        return row

    def add_fact(self, fact_set, fact):
        assert set(fact) == set(FACT_FIELDS), set(fact) ^ set(FACT_FIELDS)
        fact['_fid'] = len(self.facts)
        self.facts.append(fact)
        self.fact_sets.setdefault(fact_set, []).append(fact['_fid'])
        return fact

    def dataset(self, name):
        return [self.rows[rid] for rid in self.datasets[name]]

    def fact_set(self, name):
        return [self.facts[fid] for fid in self.fact_sets[name]]


def plain_sum(values, start=0):
    """``sum()`` as Python 3.9 computes it: left to right, no compensation."""
    total = start
    for value in values:
        total += value
    return total


@contextmanager
def production_float_sums():
    """Run insights with the bot's (Python 3.9) ``sum()`` on any interpreter."""
    insights.sum = plain_sum
    try:
        yield
    finally:
        del insights.sum


def pick(rng, weighted):
    """A weighted choice from ``[(value, weight), ...]``."""
    total = plain_sum(weight for _, weight in weighted)
    roll = rng.random() * total
    for value, weight in weighted:
        roll -= weight
        if roll < 0:
            return value
    return weighted[-1][0]


def stamp(dt, style='ms'):
    """A stored start time in one of the spellings the bot has saved."""
    if style == 'z':
        return dt.strftime('%Y-%m-%dT%H:%M:%S') + 'Z'
    if style == 'offset':
        return dt.strftime('%Y-%m-%dT%H:%M:%S') + '+00:00'
    return dt.strftime('%Y-%m-%dT%H:%M:%S') + '.%03dZ' % (dt.microsecond // 1000)


def scoreboard(rng, skill, mode, rounds):
    """The scoreboard line every mode has."""
    if mode == 'deathmatch':
        # Free-for-all: no rounds, and Riot publishes no hit or damage data.
        kills = rng.randint(6, 40)
        line = dict(kills=kills, deaths=rng.randint(4, 34), assists=rng.randint(0, 5),
                    score=kills * 150 + rng.randint(0, 900),
                    headshots=0, bodyshots=0, legshots=0,
                    damage_made=0, damage_received=0)
    elif mode == 'teamdeathmatch':
        kills = rng.randint(5, 36)
        hits = int(kills * rng.uniform(3.0, 4.6))
        head = int(hits * rng.uniform(0.08, 0.38))
        leg = int(hits * rng.uniform(0.02, 0.12))
        line = dict(kills=kills, deaths=rng.randint(3, 30), assists=rng.randint(0, 14),
                    score=kills * 140 + rng.randint(0, 1500),
                    headshots=head, bodyshots=hits - head - leg, legshots=leg,
                    damage_made=kills * rng.randint(120, 170),
                    damage_received=rng.randint(1500, 5200))
        if rng.random() < 0.25:
            # Some stored team deathmatches carry no shot data either.
            line.update(headshots=0, bodyshots=0, legshots=0)
    else:
        kills = int(rounds * skill * rng.uniform(0.45, 1.35))
        hits = int(kills * rng.uniform(3.2, 4.8)) + rng.randint(0, 6)
        head = int(hits * rng.uniform(0.06, 0.36))
        leg = int(hits * rng.uniform(0.02, 0.1))
        line = dict(kills=kills, deaths=int(rounds * rng.uniform(0.45, 0.95)),
                    assists=rng.randint(0, 12),
                    score=int(rounds * skill * rng.uniform(150, 340)),
                    headshots=head, bodyshots=hits - head - leg, legshots=leg,
                    damage_made=int(rounds * skill * rng.uniform(95, 215)),
                    damage_received=int(rounds * rng.uniform(90, 170)))
        if rng.random() < 0.03:
            line.update(headshots=0, bodyshots=0, legshots=0)   # a zero-shot game
    if mode != 'deathmatch' and rng.random() < 0.04:
        line['deaths'] = 0                                       # a deathless game
    return line


RICH_FIELDS = ('kast_rounds', 'first_bloods', 'first_deaths', 'rounds_survived',
               'multikills_2k', 'multikills_3k', 'multikills_4k', 'multikills_5k',
               'pistol_rounds_won', 'pistol_rounds_played')
SIDE_FIELDS = ('atk_rounds', 'atk_wins', 'atk_kills', 'atk_deaths',
               'def_rounds', 'def_wins', 'def_kills', 'def_deaths')


def analysis(rng, mode, rounds, line, rich):
    """The round-analysis columns as ``DatabaseManager._trend_row`` shapes them.

    Without current, valid analysis every rich column is NULL (never 0), and
    the side split is NULL unless sides were inferred.
    """
    out = dict.fromkeys(RICH_FIELDS + SIDE_FIELDS)
    out.update(has_rich=0, has_sides=0, observed_rounds=0)
    if not rich:
        # Never analysed, analysed under old rules, or analysed but invalid.
        version, valid = pick(rng, [((0, False), 50), ((1, True), 25), ((2, False), 25)])
        out.update(analysis_version=version, analysis_valid=valid)
        return out
    out.update(analysis_version=trends.ANALYSIS_VERSION, analysis_valid=True, has_rich=1, observed_rounds=rounds,
               kast_rounds=int(rounds * rng.uniform(0.5, 0.92)),
               first_bloods=rng.randint(0, 5), first_deaths=rng.randint(0, 5),
               rounds_survived=int(rounds * rng.uniform(0.15, 0.6)),
               multikills_2k=line['kills'] // 6,
               multikills_3k=pick(rng, [(0, 55), (1, 30), (2, 12), (3, 3)]),
               multikills_4k=pick(rng, [(0, 88), (1, 12)]),
               multikills_5k=pick(rng, [(0, 97), (1, 3)]))
    if mode in ('competitive', 'unrated', 'swiftplay'):
        # Other modes have no pistol measurement.
        out.update(pistol_rounds_played=2, pistol_rounds_won=rng.randint(0, 2))
    if rng.random() < 0.82:
        attack = rounds // 2 if rounds <= 24 else 12 + rng.randint(0, (rounds - 24) // 2)
        defense = rounds - attack if rounds <= 24 else 12 + rng.randint(0, (rounds - 24) // 2)
        attack_kills = int(line['kills'] * rng.uniform(0.3, 0.7))
        attack_deaths = int(line['deaths'] * rng.uniform(0.3, 0.7))
        out.update(has_sides=1, atk_rounds=attack, atk_wins=rng.randint(0, attack),
                   atk_kills=attack_kills, atk_deaths=attack_deaths,
                   def_rounds=defense, def_wins=rng.randint(0, defense),
                   def_kills=line['kills'] - attack_kills,
                   def_deaths=line['deaths'] - attack_deaths)
    return out


def covered(puuid, start):
    since = COVERED_SINCE.get(puuid)
    if since is None or start < since + timedelta(hours=2):
        return 0
    return 0 if COVERAGE_GAP[0] <= start < COVERAGE_GAP[1] else 1


def simulate(world, rng):
    """Months of play for five members: parties, solo games and warm-ups.

    Returns the matches that could carry position facts.
    """
    matches = []
    counter = [0]

    def play(start, mode, red, blue):
        counter[0] += 1
        match_id = 'm%04d' % counter[0]
        game_map = rng.choice(MAPS)
        style = pick(rng, [('ms', 70), ('z', 15), ('offset', 15)])
        rounds, winner = None, None
        if mode == 'teamdeathmatch':
            # Team scores there are kill totals, not rounds.
            rounds = pick(rng, [(None, 70), (0, 30)])
            winner = rng.choice(('red', 'blue'))
        elif mode != 'deathmatch':
            if mode == 'swiftplay':
                rounds = 5 + rng.randint(0, 4)
            elif mode == 'spikerush':
                rounds = 4 + rng.randint(0, 3)
            else:
                rounds = 13 + rng.randint(0, 11)
                if rng.random() < 0.1:
                    rounds = rng.choice((26, 28, 30))            # overtime
            edge = plain_sum(SKILL[p] for p in red) / max(1, len(red)) - \
                plain_sum(SKILL[p] for p in blue) / max(1, len(blue))
            if not red or not blue:
                edge = (0.06 if red else -0.06) * (len(red) + len(blue))
            winner = 'red' if rng.random() < 0.5 + edge / 2 else 'blue'
            if mode == 'competitive' and rng.random() < 0.04:
                rounds, winner = 24, None                         # a draw
        teams_known = start >= TEAM_SINCE
        rich_match = mode in ROUND_MODES and start >= RICH_SINCE and rng.random() < 0.72
        seen = 0
        for side, players in (('red', red), ('blue', blue)):
            for puuid in players:
                line = scoreboard(rng, SKILL[puuid], mode, rounds)
                team = None
                if mode != 'deathmatch' and teams_known and rng.random() >= 0.08:
                    team = side.capitalize() if rng.random() < 0.9 else side
                row = dict(puuid=puuid, match_id=match_id, mode=mode, map=game_map,
                           agent=rng.choice(AGENTS),
                           # A later row of a shared match is sometimes stamped a
                           # second late; the stack game keeps the earliest start.
                           started_at=stamp(start + timedelta(
                               seconds=1 if seen and rng.random() < 0.03 else 0), style),
                           won=None if winner is None else int(side == winner),
                           rounds_played=rounds, team=team,
                           practice_covered=covered(puuid, start))
                row.update(line)
                row.update(analysis(rng, mode, rounds, line,
                                    rich_match and rng.random() < 0.9))
                world.add_row(puuid, row)
                seen += 1
        if mode in ROUND_MODES:
            matches.append(dict(match_id=match_id, mode=mode, map=game_map, start=start,
                                rounds=rounds, winner=winner, red=red, blue=blue))

    team_modes = [('competitive', 50), ('unrated', 18), ('swiftplay', 14),
                  ('teamdeathmatch', 12), ('spikerush', 6)]
    solo_modes = [('competitive', 38), ('unrated', 12), ('swiftplay', 12),
                  ('teamdeathmatch', 12), ('deathmatch', 22), ('spikerush', 4)]
    day = START_DAY
    while day <= END_DAY:
        played = set()
        starts = []
        forced = FORCED_SESSIONS.get(day)
        if forced:
            starts.append(forced)
        if rng.random() < 0.26:
            starts.append((pick(rng, [(rng.randint(0, 9), 80), (rng.randint(17, 23), 20)]),
                           rng.randint(0, 59)))
        for hour, minute in starts:
            t = datetime(day.year, day.month, day.day, hour, minute,
                         rng.randint(0, 59), rng.randint(0, 999) * 1000, tzinfo=UTC)
            size = pick(rng, [(1, 22), (2, 26), (3, 20), (4, 14), (5, 18)])
            games = pick(rng, [(1, 10), (2, 20), (3, 28), (4, 22), (5, 12), (6, 8)])
            if (hour, minute) == forced:
                size, games = max(size, 3), max(games, 6)
            order = list(MEMBERS)
            rng.shuffle(order)
            party = [MAIN[m] for m in order[:size]]
            if size < 5 and rng.random() < 0.12:
                party.append('p-shared')
            # Kai sometimes brings a second account into the same match.
            alt_side = None
            if 'p-kai' in party and rng.random() < 0.1:
                alt_side = pick(rng, [('same', 65), ('other', 35)])
            played.update(party)
            for puuid in party:
                if rng.random() < 0.45:
                    for _ in range(pick(rng, [(1, 70), (2, 30)])):
                        # Some warm-ups fall outside the two hour window.
                        before = timedelta(minutes=rng.randint(8, 175),
                                           seconds=rng.randint(0, 59))
                        warm_mode = pick(rng, [('deathmatch', 70), ('teamdeathmatch', 30)])
                        play(t - before, warm_mode, [puuid], [])
            for _ in range(games):
                mode = pick(rng, team_modes)
                ours, theirs = list(party), []
                if len(party) >= 2 and rng.random() < 0.07:
                    # A custom-style game with the party on opposing teams.
                    cut = rng.randint(1, len(party) - 1)
                    ours, theirs = party[:cut], party[cut:]
                if alt_side == 'same':
                    ours.append('p-kai-alt')
                elif alt_side == 'other':
                    theirs.append('p-kai-alt')
                if rng.random() < 0.5:
                    play(t, mode, ours, theirs)
                else:
                    play(t, mode, theirs, ours)
                t += timedelta(minutes=rng.randint(26, 52), seconds=rng.randint(0, 59))
                if rng.random() < 0.06:
                    t += timedelta(minutes=rng.randint(120, 200))   # a long break
        for puuid in SKILL:
            if puuid not in played and rng.random() < SOLO_CHANCE.get(puuid, 0.15):
                t = datetime(day.year, day.month, day.day, rng.randint(0, 23),
                             rng.randint(0, 59), rng.randint(0, 59), tzinfo=UTC)
                for _ in range(rng.randint(1, 3)):
                    mode = pick(rng, solo_modes)
                    play(t, mode, [puuid], [])
                    t += timedelta(minutes=rng.randint(12, 55), seconds=rng.randint(0, 59))
        day += timedelta(days=1)
    return matches


SHAPE_CHOICES = {
    'attack': [((5,), 28), ((4, 1), 38), ((3, 2), 14), ((3, 1, 1), 8), ((2, 2, 1), 5),
               ((2, 1, 1, 1), 4), ((1, 1, 1, 1, 1), 3)],
    'defense': [((5,), 14), ((4, 1), 30), ((3, 2), 22), ((3, 1, 1), 14), ((2, 2, 1), 10),
                ((2, 1, 1, 1), 6), ((1, 1, 1, 1, 1), 4)],
}
REGION_CHOICES = [
    ({'A': 5}, 10), ({'B': 5}, 6), ({'Mid': 5}, 2), ({'A': 4, 'Mid': 1}, 14),
    ({'A': 4, 'B': 1}, 10), ({'B': 4, 'A': 1}, 8), ({'C': 4, 'A': 1}, 3),
    ({'A': 3, 'B': 2}, 10), ({'A': 2, 'Mid': 1, 'B': 2}, 12), ({'A': 3, 'Mid': 2}, 6),
    ({'A': 2, 'B': 2, '?': 1}, 6), ({'A': 3, 'Attacker Side': 2}, 4),
    ({'Defender Side': 1, 'A': 2, 'B': 2}, 4), ({'?': 5}, 2),
    ({'A': 1, 'Mid': 1, 'B': 1, 'Attacker Side': 1, 'Defender Side': 1}, 2), ({}, 1),
]
EXCLUSION_REASONS = ('late', 'phase-postplant', 'phase-at-plant', 'incomplete-five',
                     'no-snapshot', 'simultaneous-kills', 'earlier-death',
                     'side-unknown', 'map-unverified', 'kill-time-unknown')


def position_facts(world, rng, matches):
    """Per-round position facts for the shared matches since FACTS_SINCE."""
    for match in matches:
        if match['start'] < FACTS_SINCE or match['mode'] == 'spikerush':
            continue
        tracked = {'red': match['red'], 'blue': match['blue']}
        if max(len(tracked['red']), len(tracked['blue'])) < 2:
            continue
        if rng.random() < 0.08:
            continue                                     # never analysed
        rules = pick(rng, [(position_insights.RULES_VERSION, 94), ('formations-1', 6)])
        geometry = pick(rng, [(CURRENT_GEOMETRY, 92), ('geo-old', 8)])
        rounds = match['rounds']
        count = rounds + pick(rng, [(0, 86), (1, 5), (-3, 9)])
        # The fact's team spelling decides the join: one match is stored
        # capitalised and so never joins a lowercase group key.
        spelling = str.capitalize if rng.random() < 0.03 else str.lower
        fact_map = match['map'] if rng.random() < 0.95 else match['map'].upper()
        for team in ('red', 'blue'):
            if not tracked[team] and rng.random() >= 0.2:
                continue
            roster = list(tracked[team])
            roster += ['x-%s-%s%d' % (match['match_id'], team[0], i)
                       for i in range(5 - len(roster))]
            for index in range(count):
                first_half = index < 12 or (index >= 24 and index % 2 == 0)
                side = 'attack' if (team == 'red') == first_half else 'defense'
                eligible = rng.random() < 0.88
                reasons = []
                if not eligible:
                    reasons = [rng.choice(EXCLUSION_REASONS)
                               for _ in range(pick(rng, [(1, 70), (2, 25), (0, 5)]))]
                    if 'side-unknown' in reasons:
                        side = 'unknown'
                snapshot = rng.randint(2500, 30000) if eligible else rng.randint(2500, 70000)
                if 'no-snapshot' in reasons or rng.random() < 0.01:
                    snapshot = None
                sizes = pick(rng, SHAPE_CHOICES.get(side, SHAPE_CHOICES['attack']))
                isolated = None
                if side == 'attack' and sizes == (4, 1) and eligible and rng.random() < 0.72:
                    # Ming is the usual possible lurk, so only Ming passes the gates.
                    isolated = rng.choice(roster)
                    if 'p-ming' in roster and rng.random() < 0.8:
                        isolated = 'p-ming'
                won = None
                if match['winner'] is not None and rng.random() >= 0.02:
                    won = (rng.random() < 0.58) == (team == match['winner'])
                fact = dict(
                    match_id=match['match_id'], team=spelling(team), round_index=index,
                    side=side, map=fact_map, won=won, snapshot_ms=snapshot,
                    within_15s=bool(eligible and snapshot is not None and snapshot <= 15000),
                    region_counts=dict(pick(rng, REGION_CHOICES)),
                    cluster_sizes=list(sizes), isolated_puuid=isolated,
                    eligible=eligible, excluded=reasons, rules_version=rules,
                    geometry_hash=geometry)
                world.add_fact('world', fact)
                if rng.random() < 0.01:
                    # A second fact for the same round: only the first stands.
                    again = {field: fact[field] for field in FACT_FIELDS}
                    again.update(won=not won if won is not None else True,
                                 cluster_sizes=[5], isolated_puuid=None)
                    world.add_fact('world', again)


def shape_facts(world):
    """Every combination of side, grouping, regions and possible lurk."""
    sizes_list = ([5], [4, 1], [3, 2], [3, 1, 1], [2, 2, 1], [2, 1, 1, 1],
                  [1, 1, 1, 1, 1], [4], [], None)
    regions_list = [dict(regions) for regions, _ in REGION_CHOICES] + [
        {'A': 4}, {'B': 3, 'C': 2}, {'C': 5}, {'A': 5, '?': 1}, {'Mid': 4, 'B': 1},
        {'A': 0, 'B': 5}, {'C': 4, 'Mid': 1}, None]

    def add(fact_set, side, sizes, regions, isolated):
        world.add_fact(fact_set, dict(
            match_id='shape', team='red', round_index=len(world.facts), side=side,
            map='Ascent', won=True, snapshot_ms=9000, within_15s=True,
            region_counts=regions, cluster_sizes=sizes, isolated_puuid=isolated,
            eligible=True, excluded=[], rules_version=position_insights.RULES_VERSION,
            geometry_hash=CURRENT_GEOMETRY))

    # The shape reads the regions only for a defensive stack.
    for side, sizes, regions, isolated in product(
            ('attack', 'defense', 'unknown'), sizes_list,
            ({'A': 3, 'B': 2}, {'A': 4, 'B': 1}, {'Mid': 4, 'B': 1}, None),
            (None, 'p-ming')):
        add('shapes', side, sizes, regions, isolated)
    add('shapes', 'attack', [4, 1], {'A': 4, 'Mid': 1}, '')
    for regions in regions_list:
        add('regions', 'defense', [3, 2], regions, None)


def simple_row(world, dataset, start, mode='competitive', style='ms', started_at=None, **over):
    """One hand-written row; everything not given gets a plain default."""
    rounds = None if mode in ('deathmatch', 'teamdeathmatch') else 20
    row = dict(puuid='p-' + dataset, match_id='%s-%03d' % (dataset, len(
                   world.datasets.get(dataset, []))),
               mode=mode, map='Ascent', agent='Jett',
               started_at=stamp(start, style) if started_at is None else started_at,
               kills=15, deaths=15, assists=4, score=4000,
               headshots=10, bodyshots=30, legshots=10,
               damage_made=2800, damage_received=2600,
               won=None if mode == 'deathmatch' else 1, rounds_played=rounds, team=None,
               has_rich=0, practice_covered=1, analysis_version=0, analysis_valid=False,
               observed_rounds=0, has_sides=0)
    if mode == 'deathmatch':
        row.update(headshots=0, bodyshots=0, legshots=0, damage_made=0, damage_received=0)
    row.update(dict.fromkeys(RICH_FIELDS + SIDE_FIELDS))
    if over.pop('rich', False):
        row.update(has_rich=1, analysis_version=trends.ANALYSIS_VERSION, analysis_valid=True, observed_rounds=20,
                   kast_rounds=14, first_bloods=2, first_deaths=2, rounds_survived=8,
                   multikills_2k=2, multikills_3k=0, multikills_4k=0, multikills_5k=0,
                   pistol_rounds_won=1, pistol_rounds_played=2,
                   has_sides=1, atk_rounds=10, atk_wins=5, atk_kills=8, atk_deaths=7,
                   def_rounds=10, def_wins=5, def_kills=7, def_deaths=8)
    unknown = set(over) - set(ROW_FIELDS)
    assert not unknown, unknown
    row.update(over)
    return world.add_row(dataset, row)


def at(text):
    return datetime.fromisoformat(text.replace('Z', '+00:00'))


def edge_rows(world, rng):
    """Hand-placed timings: every boundary the time rules have."""
    def game(text, mode='competitive', **over):
        fields = {}
        if mode not in ('deathmatch', 'teamdeathmatch'):
            fields = scoreboard(rng, 0.8, mode, 20)
            fields['won'] = rng.randint(0, 1)
        fields.update(over)
        try:
            start = at(text) if text else NOW
        except ValueError:
            start = NOW
        return simple_row(world, 'edges', start, mode, started_at=text, **fields)

    # Local midnight in US/Pacific, winter (UTC-8) then summer (UTC-7).
    game('2026-01-15T07:59:59.999Z')
    game('2026-01-15T08:00:00Z')
    game('2026-07-10T06:59:59Z', 'unrated')
    game('2026-07-10T07:00:00.000Z', 'unrated')
    # The spring clock change (10:00 UTC) and the autumn one (09:00 UTC).
    game('2026-03-08T09:59:59Z')
    game('2026-03-08T10:00:00Z')
    game('2026-03-08T10:30:00+00:00', 'deathmatch')
    game('2026-11-01T08:30:00Z')
    game('2026-11-01T08:59:59.999Z', 'teamdeathmatch', won=1)
    game('2026-11-01T09:00:00Z')
    game('2026-11-01T09:30:00Z')
    # Sunday night against Monday morning, and a week spanning the autumn change.
    game('2026-06-15T06:59:59Z')
    game('2026-06-15T07:00:00Z')
    game('2026-10-27T03:00:00Z')
    game('2026-10-31T05:00:00Z', 'unrated')
    game('2026-11-01T20:00:00Z')
    game('2026-11-02T07:30:00Z')
    game('2026-11-02T08:00:00Z')
    # Spellings: an offset, no offset (UTC), microseconds, a space separator,
    # no seconds; then values that are no timestamp at all (dropped).
    game('2026-05-05T20:00:00-07:00')
    game('2026-05-06T03:10:00')
    game('2026-05-06T03:20:00.123456+00:00')
    game('2026-05-06T09:00:00+05:30', 'swiftplay')
    game('2026-05-06 03:40:00')
    game('2026-05-06T03:50')
    game('not-a-date')
    game('')
    game(None)
    game('2026-13-01T00:00:00Z')
    game('2026-02-30T00:00:00Z')
    # Exactly on each range cutoff (kept) and a millisecond before (dropped).
    for days in (14, 30, 90):
        cutoff = NOW - timedelta(days=days)
        game(stamp(cutoff - timedelta(milliseconds=1)))
        game(stamp(cutoff, 'z'))
    game('2026-11-20T04:00:00Z')                        # after "now"
    # Warm-ups against the two hour window (start to start).
    game('2026-09-10T01:00:00Z', 'deathmatch')          # exactly 2h before: warm
    game('2026-09-10T03:00:00Z')
    game('2026-09-10T03:30:00Z', 'unrated')             # 2h30 after it: cold
    game('2026-09-11T00:59:59.999Z', 'deathmatch')      # 1 ms outside: cold
    game('2026-09-11T03:00:00Z')
    game('2026-09-12T02:59:59.999Z', 'teamdeathmatch', won=0)
    game('2026-09-12T03:00:00Z')
    game('2026-09-13T03:00:00Z', 'teamdeathmatch', won=1)   # same instant: not before
    game('2026-09-13T03:00:00Z')
    game('2026-09-14T02:50:00Z', 'deathmatch')
    game('2026-09-14T03:00:00Z', practice_covered=0)    # history unknown
    game('2026-09-15T03:00:00Z')                        # practice only after it
    game('2026-09-15T03:10:00Z', 'deathmatch')
    game('2026-09-15T03:40:00Z')
    game('2026-09-16T02:30:00Z', 'deathmatch')
    game('2026-09-16T03:00:00Z', 'teamdeathmatch', won=1)
    game('2026-09-16T03:20:00Z', 'teamdeathmatch', won=0)
    # Sessions: a gap of exactly 3h starts a new one, 1 ms less does not.
    game('2026-08-03T01:00:00Z')
    game('2026-08-03T03:59:59.999Z', 'deathmatch')
    game('2026-08-03T06:59:59.999Z')
    for text in ('07:30', '08:00', '08:30', '09:00', '09:30', '10:00'):
        game('2026-08-03T%s:00Z' % text, 'unrated' if text == '08:30' else 'competitive')
    # A session that begins before the 30 day cutoff (03:30 UTC) and runs past it.
    for text in ('02:50', '03:20', '03:45', '04:15'):
        game('2026-10-21T%s:00Z' % text)
    # Modes outside the UI's list.
    game('2026-10-05T03:00:00Z', 'premier')
    game('2026-10-05T03:40:00Z', 'custom')


def crafted_rows(world):
    """Small hand-written datasets, one rule each."""
    base = datetime(2026, 9, 1, 2, 0, tzinfo=UTC)

    def series(name, specs, mode='competitive'):
        for i, spec in enumerate(specs):
            simple_row(world, name, base + timedelta(hours=7 * i), mode, **spec)

    world.datasets['empty'] = []
    series('tiny', [dict(won=1), dict(won=0, kills=9), dict(won=None, deaths=0)])

    # Tie-safe levels: equal values must share a level, so a cut moves to the
    # nearest boundary between two different values (down on a tie).
    def kills(values, wins):
        return [dict(kills=k, won=w) for k, w in zip(values, wins)]

    pattern = (1, 0, 1, 1, 0, 0, 1, 0, 1, 1, 0, 1)
    series('ties_down', kills((7, 9, 5, 7, 9, 5, 7, 9, 5, 7, 9, 7), pattern))
    series('ties_up', kills((5, 9, 5, 7, 5, 9, 5, 9, 5, 9, 5, 9), pattern))
    series('ties_even', kills((1, 3, 2, 3, 2, 3, 1, 2, 3, 2, 3, 3), pattern))
    series('ties_flat', kills((7,) * 12, pattern))
    series('ties_two', kills((5, 9) * 6, pattern))
    series('ties_eleven', kills(range(1, 12), pattern))
    series('ties_undecided', kills((7, 9, 5, 7, 9, 5, 7, 9, 5, 7, 9, 7), pattern)
           + [dict(kills=30, won=None), dict(kills=1, won=None)])

    # Complete separation: every win shares one value and every loss another.
    # K/D, kills and multikills separate upward and damage delta downward;
    # headshot %, ACS and KAST are the same constant on both sides (left out).
    # Attack K/D is also the same in every game (8 / 7), but that value is not
    # exact in binary: the left-to-right mean of six copies differs from the
    # mean of five in the last digit, so the bot's Python 3.9 reports it as a
    # factor with an effect of -1.22. Kept on purpose, as the bot behaves.
    wins = [dict(won=1, kills=20, deaths=10, assists=a, damage_made=d,
                 damage_received=d + 200, score=5000, rich=True, multikills_3k=1,
                 first_bloods=f)
            for a, d, f in ((2, 3000, 1), (5, 3400, 4), (9, 2600, 0), (0, 3900, 3),
                            (7, 3100, 2), (4, 2800, 5))]
    losses = [dict(won=0, kills=10, deaths=10, assists=a, damage_made=d,
                   damage_received=d - 100, score=5000, rich=True, multikills_3k=0,
                   first_bloods=f)
              for a, d, f in ((3, 2000, 2), (6, 2400, 1), (1, 1800, 0), (8, 2900, 3),
                              (2, 2200, 1))]
    series('separation', [wins[0], losses[0], wins[1], wins[2], losses[1], losses[2],
                          wins[3], losses[3], wins[4], losses[4], wins[5]])

    # Mixed signals: the average win has the higher headshot %, but one huge
    # low-accuracy win drags the pooled wins below the pooled losses.
    series('mixed',
           [dict(won=1, headshots=4, bodyshots=5, legshots=1, kills=12 + i) for i in range(5)]
           + [dict(won=1, headshots=20, bodyshots=300, legshots=80, kills=30)]
           + [dict(won=0, headshots=10, bodyshots=30, legshots=10, kills=8 + i)
              for i in range(6)])

    # A correlation needs insights.MIN_POINTS games: exactly that many, and
    # one fewer.
    spread = [dict(headshots=4 + 3 * i, kills=10 + (5 * i) % 7, won=i % 2) for i in range(6)]
    series('points_six', spread)
    series('points_five', spread[:5])

    # Deathless games have no K/D of their own but still pool.
    series('deathless', [dict(deaths=0, kills=10 + i, won=i % 2) for i in range(12)])
    series('deathless_recent',
           [dict(deaths=12, kills=10 + i, won=i % 2) for i in range(7)]
           + [dict(deaths=0, kills=14 + i, won=1) for i in range(7)])

    # Exact rounding ties: 5 wins of 8 is exactly 62.5%, then 4 of 8 before it
    # makes the change exactly 12.5 points. 4250 score over 20 rounds is an
    # ACS of exactly 212.5, and 1 kill per 8 deaths a K/D of exactly 0.125.
    # Kills per round is 0.05 in every game, again not exact in binary: its
    # spread comes out a hair above zero, so the bot lists it with effect 0.
    halves = [dict(won=w, score=4250, kills=1, deaths=8, headshots=49, bodyshots=300,
                   legshots=51) for w in (1, 0, 1, 0, 1, 0, 1, 0, 1, 1, 0, 1, 1, 0, 1, 0)]
    series('halves', halves)

    # Two members who shared eleven matches; ming's K/D separates completely.
    for i in range(11):
        won = int(i % 2 == 0)
        start = base + timedelta(days=i)
        for dataset, extra in (('sep_a', dict(kills=20 if won else 10, deaths=10)),
                               ('sep_b', dict(kills=12 + i, deaths=9 + (i % 4)))):
            simple_row(world, dataset, start, won=won, team='Red', match_id='sep-%02d' % i,
                       **extra)


def match_entries(world):
    """One match's (member, row) entries for every way teams can be known."""
    start = datetime(2026, 9, 20, 3, 0, tzinfo=UTC)
    counter = [0]

    def case(name, players):
        counter[0] += 1
        entries = []
        for member, puuid, team, won in players:
            row = simple_row(world, 'entries', start, team=team, won=won, puuid=puuid,
                             match_id='entry-%02d' % counter[0])
            entries.append((member, row['_rid']))
        world.entries[name] = entries

    case('empty', [])
    case('one', [('a', 'pa', 'Red', 1)])
    case('same_team', [('a', 'pa', 'Red', 1), ('b', 'pb', 'red', 1), ('c', 'pc', 'RED', 1)])
    case('opponents', [('a', 'pa', 'Red', 1), ('b', 'pb', 'Blue', 0), ('c', 'pc', 'Red', 1)])
    # An unknown row joins the one known team its result is compatible with.
    case('unknown_joins', [('a', 'pa', 'Red', 1), ('b', 'pb', 'Blue', 0), ('c', 'pc', None, 0),
                           ('d', 'pd', None, 1)])
    # In a draw both known teams are undecided: nothing is compatible.
    case('draw', [('a', 'pa', 'Red', None), ('b', 'pb', 'Blue', None), ('c', 'pc', None, None),
                  ('d', 'pd', None, 1)])
    # Both known teams report the same result (bad data): compatible with two.
    case('compatible_with_both', [('a', 'pa', 'Red', 1), ('b', 'pb', 'Blue', 1),
                                  ('c', 'pc', None, 1), ('d', 'pd', None, 1)])
    # One known team: leftovers still group by their shared result.
    case('one_known', [('a', 'pa', 'Red', 1), ('b', 'pb', None, 1), ('c', 'pc', None, 0),
                       ('d', 'pd', None, 0), ('e', 'pe', None, None)])
    case('one_known_mixed', [('a', 'pa', 'Red', 1), ('b', 'pb', 'Red', 0), ('c', 'pc', None, 1),
                             ('d', 'pd', None, 0)])
    case('one_known_undecided', [('a', 'pa', 'Blue', None), ('b', 'pb', None, 1),
                                 ('c', 'pc', None, 1), ('d', 'pd', None, None)])
    # No team anywhere: the legacy equal-result fallback.
    case('legacy', [('a', 'pa', None, 0), ('b', 'pb', None, 1), ('c', 'pc', None, 0),
                    ('d', 'pd', None, None), ('e', 'pe', None, 1), ('f', 'pf', None, None)])
    # One account under two members stands once; rows without a puuid all stand.
    case('same_puuid', [('a', 'pa', 'Red', 1), ('b', 'pa', 'Red', 1), ('c', 'pc', 'Red', 1)])
    case('no_puuid', [('a', None, 'Red', 1), ('b', None, 'Red', 1), ('c', '', None, 1)])
    case('two_accounts', [('a', 'pa', 'Red', 1), ('a', 'pa2', 'Red', 1), ('b', 'pb', 'Blue', 0),
                          ('a', 'pa3', 'Blue', 0)])
    case('blank_team', [('a', 'pa', '', 1), ('b', 'pb', 'Blue', 1), ('c', 'pc', 'blue', 0)])
    case('three_teams', [('a', 'pa', 'Red', 1), ('b', 'pb', 'Blue', 0), ('c', 'pc', 'Green', 0),
                         ('d', 'pd', None, 0), ('e', 'pe', None, 1)])


GATE_STACKS = ('gate_exact', 'gate_coverage_under', 'gate_rounds_under',
               'gate_lurk_under', 'gate_games_under')


def gate_fixtures(world):
    """Two members whose shared games sit exactly on every formation gate.

    ``gate_exact`` is five games of 20 rounds, each with 12 classified rounds:
    6 attack rounds all together (30 decided rounds, the setup minimum), 4
    attack rounds with member ga as the possible lurk (20, the lurk minimum,
    against 30 other attack rounds) and 2 defense rounds. That is 60 of 100
    team-rounds, coverage of exactly 0.6, over exactly five games. Every other
    variant moves one of those numbers a single step under its gate.
    """
    start = NOW - timedelta(days=10)

    def rows(name, rounds):
        for member in 'ab':
            for game, played in enumerate(rounds):
                simple_row(world, '%s_%s' % (name, member), start + timedelta(hours=game),
                           won=game % 2, team='Red', match_id='gate-%d' % game,
                           puuid='p-gate-' + member, rounds_played=played)
        world.stacks[name] = [('ga', [name + '_a']), ('gb', [name + '_b'])]

    def fact(fact_set, game, index, kind, won):
        side, sizes, regions, isolated = {
            'together': ('attack', [5], {'A': 5}, None),
            'lurk': ('attack', [4, 1], {'A': 4, 'B': 1}, 'p-gate-a'),
            'defense': ('defense', [3, 2], {'A': 3, 'B': 2}, None)}[kind]
        return world.add_fact(fact_set, dict(
            match_id='gate-%d' % game, team='red', round_index=index, side=side,
            map='Ascent', won=won, snapshot_ms=8000 + 500 * index,
            within_15s=index % 3 != 0, region_counts=regions, cluster_sizes=sizes,
            isolated_puuid=isolated, eligible=True, excluded=[],
            rules_version=position_insights.RULES_VERSION,
            geometry_hash=CURRENT_GEOMETRY))['_fid']

    kinds = ['together'] * 6 + ['lurk'] * 4 + ['defense'] * 2

    def result(game, index):
        # Three or four wins in a game's six all-together rounds, and two or
        # three in its four possible-lurk rounds, so games differ.
        return (2 * game + index) % 5 > 1

    exact = {(game, index): fact('gate_exact', game, index, kind, result(game, index))
             for game in range(5) for index, kind in enumerate(kinds)}

    def variant(name, rounds, swaps):
        """``gate_exact`` with other round counts and some facts swapped."""
        rows(name, rounds)
        swapped = {key: fact(name, *args) for key, args in swaps.items()}
        world.fact_sets[name] = [swapped.get(key, fid) for key, fid in exact.items()]

    rows('gate_exact', [20] * 5)
    # One more round played: 60 of 101 team-rounds classified.
    variant('gate_coverage_under', [20, 20, 20, 20, 21], {})
    # One all-together round undecided: 29 decided setup rounds, and 29 other
    # attack rounds beside ga's 20 as the possible lurk.
    variant('gate_rounds_under', [20] * 5, {(0, 0): (0, 0, 'together', None)})
    # One possible-lurk round undecided: 19 decided.
    variant('gate_lurk_under', [20] * 5, {(0, 6): (0, 6, 'lurk', None)})
    # The fifth game's attack rounds happen in the fourth instead: the same
    # round counts over four games (60 of 98 team-rounds classified).
    variant('gate_games_under', [19] * 5,
            {(4, index): (3, 12 + index, kinds[index], result(4, index))
             for index in range(10)})
    # Facts join a team's rows by the exact stored team name, which
    # positions.py always writes in lower case: any other spelling, or a team
    # no selected member was on, leaves the round unanalysed.
    world.fact_sets['gate_team_names'] = list(exact.values())
    for index, team in ((0, 'Red'), (6, 'RED'), (10, 'blue')):
        fid = exact[0, index]
        swapped = dict({k: v for k, v in world.facts[fid].items() if k != '_fid'}, team=team)
        world.fact_sets['gate_team_names'][world.fact_sets['gate_team_names'].index(fid)] = \
            world.add_fact('gate_team_names_swaps', swapped)['_fid']
    del world.fact_sets['gate_team_names_swaps']


def build_world():
    world = World()
    matches = simulate(world, random.Random(20261120))
    position_facts(world, random.Random(783001), matches)
    shape_facts(world)
    edge_rows(world, random.Random(4242))
    crafted_rows(world)
    match_entries(world)

    # Members' rows: every linked account's, as the bot loads them.
    for member in MEMBERS:
        world.datasets[member] = list(world.datasets[MAIN[member]])
    world.datasets['kai'] += world.datasets['p-kai-alt']
    # One Riot account linked to two members: each gets its own copy of the
    # account's rows, as two separate loads would.
    for member in ('zoe', 'lee'):
        name = member + '_shared'
        world.datasets[name] = list(world.datasets[member])
        for row in world.dataset('p-shared'):
            world.add_row(name, {k: v for k, v in row.items() if k != '_rid'})

    world.stacks = {
        'five': [(m, [m]) for m in MEMBERS],
        'five_reversed': [(m, [m]) for m in reversed(MEMBERS)],
        'trio': [(m, [m]) for m in ('kai', 'ming', 'zoe')],
        'duo': [(m, [m]) for m in ('ming', 'sam')],
        'overlap': [('ming', ['ming']), ('zoe', ['zoe_shared']), ('lee', ['lee_shared'])],
        'solo': [('ming', ['ming'])],
        'ghost': [('ming', ['ming']), ('nobody', ['empty']), ('sam', ['sam'])],
        'none': [],
        'separated': [('ming', ['sep_a']), ('sam', ['sep_b'])],
    }
    gate_fixtures(world)

    facts = world.fact_set('world')
    by_match = {}
    for fact in facts:
        by_match.setdefault(fact['match_id'], []).append(fact['_fid'])
    games = list(by_match.values())
    world.fact_sets.update({
        'empty': [],
        'attack': [f['_fid'] for f in facts if f['side'] == 'attack'],
        'few': world.fact_sets['world'][:40],
        'four_games': [fid for game in games[:4] for fid in game],
        'five_games': [fid for game in games[3:8] for fid in game],
        'undecided': [f['_fid'] for f in facts if f['won'] is None],
        'one_match': games[0],
    })
    return world


# ---------------------------------------------------------------------------
# Resolving case arguments (mirrored by parity.test.ts)
# ---------------------------------------------------------------------------

def zone(name):
    return pytz.UTC if name == 'UTC' else pytz.timezone(name)


def resolve_rows(world, spec):
    """The rows a case's ``rows`` argument names.

    ``{"rids": [...]}`` and ``{"ds": name, "raw": true}`` are stored rows as
    they are. Anything else goes through ``trends.filter_rows`` first, then
    the same preparation the bot's cards apply (``prep``), then an optional
    cut to one mode.
    """
    if 'rids' in spec:
        return [world.rows[rid] for rid in spec['rids']]
    rows = world.dataset(spec['ds'])
    if spec.get('raw'):
        return rows
    tz = zone(spec.get('tz', PACIFIC))
    range_key = spec.get('range', 'all')
    out = trends.filter_rows(rows, spec.get('modes', MODE_ORDER), range_key, NOW, tz)
    prep = spec.get('prep')
    if prep == 'warmup':
        # insight_view: keep the practice lookback while targets stay in range.
        practice = trends.filter_rows(rows, insights.WARMUP_MODES, range_key,
                                      NOW - insights.WARMUP_WINDOW, tz)
        out = [r for r in out if r.get('mode') not in insights.WARMUP_MODES] + practice
    elif prep == 'session':
        # insight_view: positions come from the full history in every mode.
        full = trends.filter_rows(rows, MODE_ORDER, 'all', NOW, tz)
        insights.annotate_session_positions(full)
        by_key = {(r.get('match_id'), r.get('puuid'), r['_dt']): r['_session_pos']
                  for r in full}
        for r in out:
            position = by_key.get((r.get('match_id'), r.get('puuid'), r['_dt']))
            if position is not None:
                r['_session_pos'] = position
    if spec.get('mode'):
        out = [r for r in out if r.get('mode') == spec['mode']]
    return out


def resolve_members(world, spec):
    """``rows_by_member`` for a stack: each member's filtered rows, in order."""
    tz = zone(spec.get('tz', PACIFIC))
    return {
        member: trends.filter_rows(
            [row for name in names for row in world.dataset(name)],
            MODE_ORDER, spec.get('range', 'all'), NOW, tz)
        for member, names in world.stacks[spec['stack']]}


def resolve_stack(world, spec):
    return stack_insights.build_stack_data(resolve_members(world, spec))


# ---------------------------------------------------------------------------
# Encoding results as plain JSON
# ---------------------------------------------------------------------------

def is_namedtuple(value):
    return isinstance(value, tuple) and hasattr(value, '_fields')


def columns(cls):
    """A NamedTuple's fields followed by its properties."""
    return list(cls._fields) + [name for name, member in vars(cls).items()
                                if isinstance(member, property)]


def iso(dt):
    """An aware datetime as a UTC ISO string with microseconds."""
    return dt.astimezone(UTC).strftime('%Y-%m-%dT%H:%M:%S.%fZ')


def encode(value):
    """A Python result as plain JSON.

    * NamedTuples become objects of their fields plus their properties; a list
      of them becomes ``{"$table": [columns], "rows": [[...]]}``.
    * Aware datetimes become ``{"$dt": ISO}``; the naive midnights of day and
      week buckets become ``YYYY-MM-DD``.
    * Infinities become the strings "Infinity" and "-Infinity".
    * Fixture rows and facts are referenced by id: ``{"$row": rid}`` or
      ``{"$rows": [rid]}`` for a list of them, likewise ``$fact`` / ``$facts``.
    * Totals carry every key, zero where Python has none.
    """
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, float):
        if math.isnan(value):
            return 'NaN'
        if math.isinf(value):
            return 'Infinity' if value > 0 else '-Infinity'
        return value
    if isinstance(value, datetime):
        if value.tzinfo is None:
            assert value.time() == datetime.min.time(), value
            return value.date().isoformat()
        return {'$dt': iso(value)}
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, trends.Totals):
        assert set(value) <= set(TOTAL_KEYS), set(value) - set(TOTAL_KEYS)
        return {key: value[key] for key in TOTAL_KEYS}
    if is_namedtuple(value):
        return {name: encode(getattr(value, name)) for name in columns(type(value))}
    if isinstance(value, dict):
        if '_rid' in value:
            return {'$row': value['_rid']}
        if '_fid' in value:
            return {'$fact': value['_fid']}
        assert all(isinstance(key, str) for key in value), list(value)
        return {key: encode(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        items = list(value)
        if items and all(isinstance(item, dict) and '_rid' in item for item in items):
            return {'$rows': [item['_rid'] for item in items]}
        if items and all(isinstance(item, dict) and '_fid' in item for item in items):
            return {'$facts': [item['_fid'] for item in items]}
        if items and is_namedtuple(items[0]) and all(
                type(item) is type(items[0]) for item in items):
            names = columns(type(items[0]))
            return {'$table': names,
                    'rows': [[encode(getattr(item, name)) for name in names]
                             for item in items]}
        return [encode(item) for item in items]
    if isinstance(value, (set, frozenset)):
        return sorted(encode(item) for item in value)
    raise TypeError('cannot encode %r' % (value,))


def encode_stamped(rows):
    """filter_rows output with the stamps the site derives from ``_dt``."""
    return {'$rows': [r['_rid'] for r in rows],
            '_t': [iso(r['_dt']) for r in rows],
            '_day': [r['_dt'].date().isoformat() for r in rows],
            '_weekday': [r['_dt'].weekday() for r in rows]}


def encode_scope(result, full=True):
    """A formation result; ``groups`` keyed by (match, team) becomes a list.

    Setup and lurk results repeat their scope's groups and facts, which the
    formation_scope case with the same arguments already checks, so those
    cases leave the two keys out (``full=False``).
    """
    out = dict(result)
    if full:
        out['groups'] = [dict(match_id=key[0], team=key[1], members=members)
                         for key, members in result['groups'].items()]
    else:
        del out['groups'], out['facts']
    return encode(out)


def decode_number(value):
    return float(value) if isinstance(value, str) else value


# ---------------------------------------------------------------------------
# Cases
# ---------------------------------------------------------------------------

class Cases:
    def __init__(self):
        self.files = {}

    def add(self, module, fn, args, result, encoder=encode):
        self.files.setdefault(module, []).append(
            {'fn': fn, 'args': args, 'result': encoder(result)})


def sample_rows(world, names, limit=1):
    """A few rows of every distinct kind, so single-row cases cover them all."""
    seen, picked = {}, []
    for name in names:
        for row in world.dataset(name):
            kind = (row['mode'], row['has_rich'], row['has_sides'], row['won'] is None,
                    row['deaths'] == 0,
                    row['headshots'] + row['bodyshots'] + row['legshots'] == 0,
                    bool(row['rounds_played']), row['pistol_rounds_played'] is None)
            if seen.get(kind, 0) < limit:
                seen[kind] = seen.get(kind, 0) + 1
                picked.append(row['_rid'])
    return picked


def helper_cases(world, cases):
    values = [0.0, -0.0, 0.5, 1.5, 2.5, -0.5, -1.5, 62.5, 61.5, 12.5, -12.5, 0.125, 0.375,
              2.675, 1.005, 1.015, 0.045, 0.055, 0.05, -0.05, -0.04, 0.004999, 0.005,
              212.5, 213.5, 12.25, 12.35, 99.95, 99.995, 100.0, 0.1, 0.2, 0.3, 1 / 3, 2 / 3,
              1e-7, 5e-324, 1e21, 123456789.125, 4503599627370496.5, 9007199254740993.0,
              1.7976931348623157e308, 0.30000000000000004, 0.15, 0.25, 0.35, 8.345, 1e-3]
    for decimals in range(0, 5):
        cases.add('helpers', 'py_round', {'values': values, 'decimals': decimals},
                  [round(v, decimals) for v in values])
        for sign in (False, True):
            cases.add('helpers', 'py_format',
                      {'values': values + ['Infinity', '-Infinity', 'NaN'],
                       'decimals': decimals, 'sign': sign},
                      [format(v, ('+' if sign else '') + '.%df' % decimals)
                       for v in values + [math.inf, -math.inf, math.nan]])

    # CPython's Mersenne Twister, as random.Random(seed).choice draws from it.
    for seed in (783, 0, 2 ** 31, 2 ** 32 + 5, 123456789012345, -783):
        for n in (1, 2, 3, 5, 7, 17, 32, 33, 300, 2 ** 20 + 3, 2 ** 32 - 1):
            rng = random.Random(seed)
            cases.add('helpers', 'randbelow', {'seed': seed, 'n': n, 'count': 20},
                      [rng.choice(range(n)) for _ in range(20)])
        for k in (1, 7, 31, 32):
            rng = random.Random(seed)
            cases.add('helpers', 'getrandbits', {'seed': seed, 'k': k, 'count': 20},
                      [rng.getrandbits(k) for _ in range(20)])
    # Past one full state refill (624 words), with the bound changing each draw.
    rng = random.Random(783)
    bounds = [(i * 37) % 97 + 1 for i in range(1500)]
    cases.add('helpers', 'randbelow_each', {'seed': 783, 'bounds': bounds},
              [rng.choice(range(n)) for n in bounds])

    # Only shapes every supported Python reads the same way: 3.9 takes a
    # fraction of exactly 3 or 6 digits, later versions are more lenient.
    texts = ['2026-03-08T09:59:59Z', '2026-03-08T09:59:59.500Z',
             '2026-03-08T09:59:59+00:00', '2026-03-08T02:59:59-07:00',
             '2026-03-08T15:29:59+05:30', '2026-03-08T09:59:59', '2026-03-08 09:59:59',
             '2026-03-08T09:59', '2026-03-08', '2026-03-08T09:59:59.123456Z',
             '2026-03-08T09:59:59.123456+00:00', '2024-02-29T23:59:59Z',
             '1999-12-31T23:59:59.999Z', '2026-03-08T09:59:59+00:00:30',
             '', None, 'yesterday', '2026-02-30T00:00:00Z', '2025-02-29T00:00:00Z',
             '2026-13-01T00:00:00Z', '2026-00-10T00:00:00Z', '2026-03-08T24:00:00Z',
             '2026-03-08T09:60:00Z', '2026-03-08T09:59:60Z', '2026-3-8T09:59:59Z',
             '2026-03-08T09:59:59 UTC', 'T09:59:59Z', '2026-03-08T09:59:59+25:00']
    cases.add('helpers', 'parse_started_at', {'values': texts},
              [trends.parse_started_at(text) for text in texts])

    # The local calendar day, weekday and Monday of instants around every
    # clock change, year end and leap day, in several zones.
    instants = []
    for text in ('2026-03-08T10:00:00Z', '2026-11-01T09:00:00Z', '2026-03-29T01:00:00Z',
                 '2026-10-25T01:00:00Z', '2026-04-04T16:00:00Z', '2026-10-03T16:00:00Z',
                 '2024-02-29T12:00:00Z', '2027-01-01T00:00:00Z'):
        center = at(text)
        instants += [center + timedelta(hours=h, milliseconds=ms)
                     for h in (-25, -8, -7, -1, 0, 1, 7, 8, 25)
                     for ms in (-1, 0)]
    local = [[instant.astimezone(zone(name)) for instant in instants] for name in ZONES]
    cases.add('helpers', 'local_calendar',
              {'zones': list(ZONES), 'instants': [iso(instant) for instant in instants]},
              [[[dt.date().isoformat(), dt.weekday(),
                 trends._bucket_start(dt, 'week').date().isoformat()] for dt in zone_local]
               for zone_local in local])


def constant_cases(cases):
    def stat_meta(stat):
        return [stat.key, stat.label, stat.description, stat.unit, stat.decimals,
                stat.higher_is_better, stat.signed]

    cases.add('trends', 'constants', {'module': 'trends'}, {
        'MODES': list(trends.MODES.items()),
        'ROUND_MODES': trends.ROUND_MODES,
        'NO_ROUND_PRACTICE_MODES': trends.NO_ROUND_PRACTICE_MODES,
        'DEFAULT_MODES': trends.DEFAULT_MODES,
        'STATS': [stat_meta(stat) for stat in trends.STATS.values()],
        'DEFAULT_STAT': trends.DEFAULT_STAT,
        'RICH_STATS': trends.RICH_STATS,
        'SIDE_STATS': trends.SIDE_STATS,
        'ANALYSIS_VERSION': trends.ANALYSIS_VERSION,
        'GRANULARITIES': list(trends.GRANULARITIES.items()),
        'DEFAULT_GRANULARITY': trends.DEFAULT_GRANULARITY,
        'RANGES': [[key, label, days] for key, (label, days) in trends.RANGES.items()],
        'DEFAULT_RANGE': trends.DEFAULT_RANGE,
        'ROLLING_WINDOW': trends.ROLLING_WINDOW,
        'COMPARE_WINDOW': trends.COMPARE_WINDOW,
        'MIN_COMPARE_GAMES': trends.MIN_COMPARE_GAMES,
    })
    cases.add('insights', 'constants', {'module': 'insights'}, {
        'FACTOR_STATS': insights.FACTOR_STATS,
        'MIN_GROUP_GAMES': insights.MIN_GROUP_GAMES,
        'MIN_LEVEL_GAMES': insights.MIN_LEVEL_GAMES,
        'MIN_PER_LEVEL_GAMES': insights.MIN_PER_LEVEL_GAMES,
        'MIN_POINTS': insights.MIN_POINTS,
        'MIN_WARMUP_GAMES': insights.MIN_WARMUP_GAMES,
        'WARMUP_WINDOW_MS': int(insights.WARMUP_WINDOW.total_seconds() * 1000),
        'WARMUP_MODES': insights.WARMUP_MODES,
        'SESSION_GAP_MS': int(insights.SESSION_GAP.total_seconds() * 1000),
        'WARMUP_STATS': insights.WARMUP_STATS,
        'DIMENSIONS': list(insights.DIMENSIONS.items()),
    })
    cases.add('stack', 'constants', {'module': 'stack'}, {
        'MIN_GROUP_GAMES': stack_insights.MIN_GROUP_GAMES,
        'MIN_MAP_GAMES': stack_insights.MIN_MAP_GAMES,
    })
    cases.add('formations', 'constants', {'module': 'formations'}, {
        'RULES_VERSION': position_insights.RULES_VERSION,
        'MIN_SETUP_ROUNDS': position_insights.MIN_SETUP_ROUNDS,
        'MIN_GAMES': position_insights.MIN_GAMES,
        'MIN_COVERAGE': position_insights.MIN_COVERAGE,
        'MIN_LURK_ROUNDS': position_insights.MIN_LURK_ROUNDS,
        'MIN_OTHER_ROUNDS': position_insights.MIN_OTHER_ROUNDS,
        'BOOTSTRAP_SAMPLES': position_insights.BOOTSTRAP_SAMPLES,
        'SITES': position_insights.SITES,
        'STACKED': position_insights.STACKED,
        'TOGETHER': position_insights.TOGETHER,
        'LURK': position_insights.LURK,
        'APART': position_insights.APART,
        'SPLITS': position_insights.SPLITS,
        'SPREAD': position_insights.SPREAD,
        'SHAPES': [[side, shapes] for side, shapes in position_insights.SHAPES.items()],
    })


CRAFTED = ('tiny', 'empty', 'separation', 'mixed', 'deathless', 'deathless_recent', 'halves')
DISPLAY_VALUES = [None, 0.0, -0.0, 0.04, -0.04, 0.05, -0.05, 0.5, -0.5, 1.5, 2.5, 62.5, 61.5,
                  12.5, -12.5, 0.125, -0.125, 0.005, 0.004, -0.005, 0.015, 1.005, 2.675,
                  212.5, -212.5, 99.95, 100.0, 1234.5678, -1234.5678, 1e-9, -1e-9,
                  'Infinity', '-Infinity']


def series_display(series, stat_key):
    """What the trend card prints for a series, without the markdown."""
    stat = trends.STATS[stat_key]
    return [[trends.format_value(stat, s.overall), trends.format_value(stat, s.recent),
             trends.format_value(stat, s.previous),
             trends.format_value(stat, s.delta, delta=True),
             trends.trend_arrow(stat, s.delta), trends.is_improvement(stat, s.delta)]
            for s in series]


def trend_cases(world, cases):
    add = lambda fn, args, result, **kw: cases.add('trends', fn, args, result, **kw)  # noqa: E731

    modes = ['Competitive', 'competitive', 'Team Deathmatch', 'hurm', 'TDM', 'Standard',
             'ggteam', 'onefa', 'snowball', 'Spike Rush', 'New Map', 'Swift-Play!',
             ' deathmatch ', 'Écarté 2', '!!!', '', None, 5, True, ['competitive'], '٣v٣']
    add('normalize_mode', {'values': modes}, [trends.normalize_mode(m) for m in modes])
    labels = list(trends.MODES) + ['premier', 'newmap', 'custom_game', 'team deathmatch',
                                   '3v3 mode', 'ALLCAPS', "o'neil", '']
    add('mode_label', {'values': labels}, [trends.mode_label(m) for m in labels])

    whole = [{'ds': name, 'raw': True} for name in MEMBERS + CRAFTED + ('edges',)]
    by_mode = [{'ds': 'ming', 'mode': mode} for mode in MODE_ORDER]
    singles = sample_rows(world, ('ming', 'edges', 'tiny'))
    for spec in whole + by_mode + [{'rids': [rid]} for rid in singles]:
        rows = resolve_rows(world, spec)
        totals = trends.accumulate(rows)
        add('accumulate', {'rows': spec}, totals)
        add('stat_values', {'rows': spec},
            {key: stat.compute(totals) for key, stat in trends.STATS.items()})
        add('totals_contribute', {'rows': spec},
            {key: trends.totals_contribute(key, totals) for key in STAT_KEYS})
    add('row_contributes', {'rids': singles},
        [[trends.row_contributes(key, world.rows[rid]) for key in STAT_KEYS]
         for rid in singles])
    for name in ('sam', 'edges', 'tiny'):
        add('needs_analysis', {'rows': {'ds': name, 'raw': True}},
            [trends.needs_analysis(row) for row in world.dataset(name)])

    for key in ('hs', 'kd', 'kills', 'acs', 'dd', 'win', 'fbd'):
        stat = trends.STATS[key]
        values = [decode_number(v) for v in DISPLAY_VALUES]
        for delta in (False, True):
            add('format_value', {'stat': key, 'values': DISPLAY_VALUES, 'delta': delta},
                [trends.format_value(stat, v, delta) for v in values])
        add('trend_arrow', {'stat': key, 'values': DISPLAY_VALUES},
            [trends.trend_arrow(stat, v) for v in values])
        add('is_improvement', {'stat': key, 'values': DISPLAY_VALUES},
            [trends.is_improvement(stat, v) for v in values])

    # filter_rows: the stamps on every edge row in every zone, then which
    # rows each range and mode selection keeps.
    every_mode = list(MODE_ORDER) + ['premier', 'custom']
    for tz in ZONES:
        spec = {'ds': 'edges', 'modes': every_mode, 'range': 'all', 'tz': tz}
        add('filter_rows', {'rows': spec, 'stamps': True}, resolve_rows(world, spec),
            encoder=encode_stamped)
    spec = {'ds': 'ming', 'range': '90d'}
    add('filter_rows', {'rows': spec, 'stamps': True}, resolve_rows(world, spec),
        encoder=encode_stamped)
    selections = [list(trends.DEFAULT_MODES), list(MODE_ORDER), ['competitive'], []]
    for name, range_key, selection in product(
            ('ming', 'edges'), ('14d', '30d', '90d', 'all', 'bogus'), selections):
        spec = {'ds': name, 'modes': selection, 'range': range_key}
        add('filter_rows', {'rows': spec}, resolve_rows(world, spec))
    spec = {'ds': 'edges', 'modes': every_mode, 'range': '30d', 'tz': 'UTC'}
    add('filter_rows', {'rows': spec}, resolve_rows(world, spec))

    def series(spec, stat_key, selection, granularity, display=False):
        rows = resolve_rows(world, spec)
        result = trends.build_series(rows, stat_key, selection, granularity)
        args = {'rows': spec, 'stat': stat_key, 'modes': selection, 'granularity': granularity}
        add('build_series', args, result)
        if display:
            add('series_display', args, series_display(result, stat_key))

    defaults = list(trends.DEFAULT_MODES)
    everything = list(MODE_ORDER)
    for stat_key, granularity in product(STAT_KEYS, ('game', 'day', 'week')):
        series({'ds': 'ming', 'range': '14d'}, stat_key, everything, granularity, True)
    for stat_key in ('hs', 'kd', 'win', 'kast', 'atk', 'pistol'):
        series({'ds': 'ming', 'range': '30d'}, stat_key, everything, 'game')
    for stat_key in ('hs', 'kd', 'win', 'kast', 'atk'):
        series({'ds': 'ming', 'range': 'all'}, stat_key, defaults, 'week')
    series({'ds': 'ming', 'range': '90d'}, 'hs', defaults, 'day')
    for stat_key in ('kd', 'acs', 'pistol'):
        series({'ds': 'kai', 'range': '30d'}, stat_key, defaults, 'game')
    for name, stat_key in product(('sam', 'kai', 'zoe', 'lee'),
                                  ('hs', 'adr', 'win', 'defkd', 'mk')):
        series({'ds': name, 'range': '90d'}, stat_key, defaults, 'week')
        series({'ds': name, 'range': '14d'}, stat_key, everything, 'game')
    # Weeks and days follow the player's calendar, so the zone moves them.
    for tz in ZONES[1:]:
        series({'ds': 'sam', 'range': '90d', 'tz': tz}, 'hs', defaults, 'week')
        series({'ds': 'sam', 'range': '30d', 'tz': tz}, 'kd', defaults, 'day')
    for tz, stat_key, granularity in product(
            (PACIFIC, 'UTC'), ('kd', 'hs', 'win'), ('game', 'day', 'week')):
        if tz == PACIFIC or granularity != 'game':
            series({'ds': 'edges', 'modes': every_mode, 'range': 'all', 'tz': tz},
                   stat_key, every_mode, granularity, tz == PACIFIC)
    for name, stat_key in (('deathless', 'kd'), ('deathless', 'kills'),
                           ('deathless_recent', 'kd'), ('deathless_recent', 'kda'),
                           ('halves', 'win'), ('halves', 'acs'), ('halves', 'hs'),
                           ('halves', 'kd'), ('tiny', 'kd'), ('tiny', 'kast'), ('empty', 'hs'),
                           ('separation', 'mk')):
        for granularity in ('game', 'day', 'week'):
            series({'ds': name}, stat_key, ['competitive'], granularity, True)
    # Mode order is the caller's, unknown modes are skipped, and any
    # granularity other than game or week buckets by day.
    series({'ds': 'ming', 'range': '30d'}, 'kd', ['deathmatch', 'nope', 'competitive'], 'game')
    series({'ds': 'ming', 'range': '30d'}, 'kd', ['unrated'], 'month')
    series({'ds': 'ming', 'range': '30d'}, 'kd', [], 'day')


def insight_cases(world, cases):
    add = lambda fn, args, result: cases.add('insights', fn, args, result)  # noqa: E731

    singles = sample_rows(world, ('sam', 'edges'))
    add('game_value', {'rids': singles},
        [[insights.game_value(trends.STATS[key], world.rows[rid]) for key in STAT_KEYS]
         for rid in singles])
    for spec in ({'ds': 'empty', 'raw': True}, {'ds': 'lee', 'raw': True},
                 {'ds': 'deathless', 'raw': True}):
        add('pooled', {'rows': spec},
            {key: insights.pooled(stat, resolve_rows(world, spec))
             for key, stat in trends.STATS.items()})

    def factors(spec, stat_keys=None):
        rows = resolve_rows(world, spec)
        if stat_keys is None:
            add('win_factors', {'rows': spec}, insights.win_factors(rows))
        else:
            add('win_factors', {'rows': spec, 'stats': stat_keys},
                insights.win_factors(rows, stat_keys))

    for name, mode in product(MEMBERS, ('competitive', 'unrated', 'swiftplay',
                                        'teamdeathmatch')):
        factors({'ds': name, 'mode': mode})
    for name, mode in product(('ming', 'kai'), ('competitive', 'unrated')):
        factors({'ds': name, 'mode': mode, 'range': '90d'})
        factors({'ds': name, 'mode': mode, 'range': '30d'})
    factors({'ds': 'ming', 'mode': 'deathmatch'})
    factors({'ds': 'ming', 'raw': True})
    for name in CRAFTED + ('sep_a',):
        factors({'ds': name, 'raw': True})
    factors({'ds': 'separation', 'raw': True}, ['win', 'kd', 'hs'])
    factors({'ds': 'sam', 'mode': 'competitive'}, ['kd'])
    factors({'ds': 'sam', 'mode': 'competitive'}, [])
    factors({'ds': 'sam', 'mode': 'competitive'}, ['mk', 'hs', 'hs'])

    effects = [0.0, -0.0, 0.3, -0.3, 1e-12, 'Infinity', '-Infinity']
    gaps = [0.0, -0.0, 0.004, 0.005, 0.0051, -0.005, 0.015, 0.05, -0.05, 0.25, 0.49, 0.5,
            -0.5, 0.51, 1.5, -1.5, 12.0, -12.0]
    for key in ('hs', 'kd', 'acs'):
        add('directions_disagree', {'stat': key, 'effects': effects, 'gaps': gaps},
            [[insights.directions_disagree(decode_number(e), g, trends.STATS[key])
              for g in gaps] for e in effects])
    sizes = [0.0, 0.1, 0.19999, 0.2, -0.2, 0.35, 0.4, 0.49, 0.5, -0.5, 0.59, 0.6, 0.79, 0.8,
             -0.8, 1.0, 3.0, -3.0, 'Infinity', '-Infinity']
    add('effect_label', {'values': sizes},
        [insights.effect_label(decode_number(v)) for v in sizes])
    add('correlation_label', {'values': [None] + sizes[:-2]},
        [insights.correlation_label(v) for v in [None] + sizes[:-2]])

    for name, mode, key in product(MEMBERS, ('competitive', 'unrated'),
                                   ('hs', 'kd', 'kills', 'acs', 'kast', 'fdr', 'atk', 'win',
                                    'mk')):
        spec = {'ds': name, 'mode': mode}
        add('win_rate_by_level', {'rows': spec, 'stat': key},
            insights.win_rate_by_level(resolve_rows(world, spec), key))
    for name, key in product(('ties_down', 'ties_up', 'ties_even', 'ties_flat', 'ties_two',
                              'ties_eleven', 'ties_undecided', 'separation', 'halves',
                              'deathless', 'empty'), ('kills', 'kd', 'hs')):
        spec = {'ds': name, 'raw': True}
        add('win_rate_by_level', {'rows': spec, 'stat': key},
            insights.win_rate_by_level(resolve_rows(world, spec), key))

    rng = random.Random(99)
    cloud = [[rng.randint(0, 40) / 4, rng.randint(0, 40) / 8] for _ in range(24)]
    for points in ([], [[1.0, 2.0]], [[1.0, 2.0], [1.0, 3.0]], [[1.0, 2.0], [2.0, 2.0]],
                   [[1.0, 2.0], [2.0, 4.0]], [[float(i), 3.0 - i / 2] for i in range(8)],
                   cloud, cloud[:5], [[x, x * x] for x, _ in cloud]):
        add('pearson', {'points': points}, insights.pearson([tuple(p) for p in points]))

    pairs = [('hs', 'competitive', 'kd', 'competitive'),
             ('adr', 'competitive', 'acs', 'competitive'),
             ('kast', 'unrated', 'fbd', 'unrated'),
             ('hs', 'teamdeathmatch', 'atk', 'competitive'),
             ('kd', 'deathmatch', 'kd', 'competitive'),
             ('win', 'competitive', 'hs', 'competitive'),
             ('hs', 'competitive', 'win', 'competitive'),
             ('win', 'unrated', 'win', 'competitive'),
             ('hs', 'swiftplay', 'hs', 'spikerush'),
             ('kd', 'competitive', 'kd', 'competitive')]

    def link(spec, pair):
        x_stat, x_mode, y_stat, y_mode = pair
        add('relationship',
            {'rows': spec, 'x_stat': x_stat, 'x_mode': x_mode, 'y_stat': y_stat,
             'y_mode': y_mode},
            insights.relationship(resolve_rows(world, spec), *pair))

    for pair in pairs:
        link({'ds': 'ming', 'range': '90d'}, pair)
        link({'ds': 'ming', 'range': '14d'}, pair)
    for name, pair in product(('kai', 'zoe'), pairs[2:8]):
        link({'ds': name}, pair)
    for tz in ZONES[1:]:
        link({'ds': 'ming', 'tz': tz}, pairs[3])
    for name in ('edges', 'empty', 'tiny', 'separation', 'ties_flat', 'points_six',
                 'points_five'):
        link({'ds': name}, pairs[0])
        link({'ds': name}, pairs[5])

    for name, mode, range_key, prep in product(
            MEMBERS, ('competitive', 'unrated'), ('all', '30d'), (None, 'warmup')):
        spec = {'ds': name, 'range': range_key}
        if prep:
            spec['prep'] = prep
        add('warmup_effect', {'rows': spec, 'mode': mode},
            insights.warmup_effect(resolve_rows(world, spec), mode))
    for mode, range_key, prep in product(
            ('competitive', 'unrated', 'teamdeathmatch', 'deathmatch', 'nope'),
            ('all', '90d'), (None, 'warmup')):
        spec = {'ds': 'edges', 'range': range_key}
        if prep:
            spec['prep'] = prep
        add('warmup_effect', {'rows': spec, 'mode': mode},
            insights.warmup_effect(resolve_rows(world, spec), mode))
    add('warmup_effect', {'rows': {'ds': 'empty'}, 'mode': 'competitive'},
        insights.warmup_effect([], 'competitive'))

    for spec in ([{'ds': name} for name in MEMBERS + ('edges', 'empty', 'tiny')]
                 + [{'ds': 'ming', 'modes': ['competitive']},
                    {'ds': 'edges', 'tz': 'UTC', 'range': '30d'}]):
        rows = resolve_rows(world, spec)
        insights.annotate_session_positions(rows)
        add('session_positions', {'rows': spec}, [r['_session_pos'] for r in rows])

    def split(spec, dimension, key):
        add('breakdown', {'rows': spec, 'dimension': dimension, 'stat': key},
            insights.breakdown(resolve_rows(world, spec), dimension, key))

    for name, mode, dimension, key in product(
            MEMBERS, ('competitive', 'unrated'), ('map', 'agent', 'session', 'weekday'),
            ('kd', 'win', 'kast', 'fdr')):
        spec = {'ds': name, 'mode': mode, 'range': '90d'}
        if dimension == 'session':
            spec['prep'] = 'session'
        split(spec, dimension, key)
    for dimension, key in product(('map', 'session'), STAT_KEYS):
        split({'ds': 'ming', 'mode': 'competitive'}, dimension, key)
    for name, range_key, prep in product(('edges', 'sam'), ('30d', '14d'), (None, 'session')):
        # Without stamps the positions are derived from the range's rows alone,
        # which relabels a session that began before the range.
        spec = {'ds': name, 'mode': 'competitive', 'range': range_key}
        if prep:
            spec['prep'] = prep
        split(spec, 'session', 'kd')
    for tz in ZONES:
        split({'ds': 'sam', 'mode': 'competitive', 'tz': tz}, 'weekday', 'hs')
        split({'ds': 'edges', 'modes': list(MODE_ORDER) + ['premier', 'custom'], 'tz': tz},
              'weekday', 'kills')
    for name, dimension in product(('empty', 'tiny', 'deathless'),
                                   ('map', 'agent', 'session', 'weekday')):
        split({'ds': name}, dimension, 'kd')

    mode_pairs = [['competitive', 'competitive'], ['teamdeathmatch', 'competitive'],
                  ['premier', 'deathmatch'], ['newmap', 'newmap']]
    add('describe_modes', {'pairs': mode_pairs},
        [insights.describe_modes(x, y) for x, y in mode_pairs])


def stack_cases(world, cases):
    add = lambda fn, args, result: cases.add('stack', fn, args, result)  # noqa: E731

    sizes = [1, 2, 3, 4, 5, 6, 0]
    add('size_label', {'sizes': sizes}, [stack_insights.size_label(s) for s in sizes])

    grid = [dict(mode=mode, team=team, won=won)
            for mode, team, won in product(('competitive', 'deathmatch'),
                                           (None, 'Red', 'red', 'Blue', ''), (None, 0, 1))]
    add('same_team', {'rows': grid},
        [[stack_insights.same_team(a, b) for b in grid] for a in grid])

    for name, entries in world.entries.items():
        resolved = [(member, world.rows[rid]) for member, rid in entries]
        add('group_match_entries', {'entries': name},
            stack_insights._group_match_entries(resolved))

    full = [('five', '90d'), ('five_reversed', '30d'), ('trio', '30d'), ('duo', '90d'),
            ('overlap', '90d'), ('solo', '30d'), ('ghost', '30d'), ('none', 'all'),
            ('separated', 'all')]
    for name, range_key in full:
        spec = {'stack': name, 'range': range_key}
        members = resolve_members(world, spec)
        add('overlapping_puuids', {'stack': spec}, stack_insights.overlapping_puuids(members))
        add('build_stack_data', {'stack': spec}, stack_insights.build_stack_data(members))
    spec = {'stack': 'five', 'range': '14d', 'tz': 'Australia/Sydney'}
    add('build_stack_data', {'stack': spec}, resolve_stack(world, spec))

    modes = ('competitive', 'unrated', 'swiftplay', 'teamdeathmatch', 'deathmatch',
             'spikerush')
    # The gate stacks exist for the formation thresholds only.
    names = [n for n in world.stacks if n not in GATE_STACKS]
    for name, range_key in [(n, r) for n in names for r in ('all', '30d')]:
        spec = {'stack': name, 'range': range_key}
        data = resolve_stack(world, spec)
        for mode in modes:
            args = {'stack': spec, 'mode': mode}
            add('win_rate_by_size', args, stack_insights.win_rate_by_size(data, mode))
            add('pair_synergy', args, stack_insights.pair_synergy(data, mode))
            add('stack_win_rate_by_map', args,
                stack_insights.stack_win_rate_by_map(data, mode))
            add('own_win_rate', args,
                [[member, stack_insights.own_win_rate(data, member, mode)]
                 for member in data.member_ids])
            if range_key == '30d':
                add('games_in_mode', args,
                    [g.match_id for g in stack_insights.games_in_mode(data, mode)])

    per_stat = [('five', 'all'), ('five', '90d'), ('duo', 'all'), ('trio', '90d'),
                ('overlap', '90d'), ('ghost', '30d'), ('separated', 'all'), ('none', 'all')]
    for (name, range_key), mode, key in product(
            per_stat, ('competitive', 'unrated', 'teamdeathmatch'),
            ('hs', 'kd', 'win', 'kast', 'atk')):
        if (name, range_key) != ('five', 'all') and (mode == 'teamdeathmatch' or key == 'atk'):
            continue
        spec = {'stack': name, 'range': range_key}
        data = resolve_stack(world, spec)
        args = {'stack': spec, 'mode': mode, 'stat': key}
        add('compare_with_without', args,
            stack_insights.compare_with_without(data, mode, key))
        add('impact_samples', args, stack_insights.impact_samples(data, mode, key))
        add('member_impact', args, stack_insights.member_impact(data, mode, key))

    def trend(spec, mode, key):
        add('member_trends', {'stack': spec, 'mode': mode, 'stat': key},
            stack_insights.member_trends(resolve_stack(world, spec), mode, key))

    for key in ('kd', 'kast'):
        trend({'stack': 'five', 'range': 'all'}, 'competitive', key)
    for mode, key in product(('competitive', 'unrated', 'deathmatch'), ('hs', 'atk')):
        trend({'stack': 'five', 'range': '90d'}, mode, key)
    for name in ('duo', 'trio', 'overlap', 'ghost', 'separated', 'none'):
        trend({'stack': name, 'range': '90d'}, 'competitive', 'kd')
    for tz in ZONES[1:]:
        trend({'stack': 'five', 'range': '90d', 'tz': tz}, 'competitive', 'hs')


def formation_cases(world, cases):
    add = lambda fn, args, result, **kw: cases.add('formations', fn, args, result, **kw)  # noqa: E731

    names = ['Ascent', 'ASCENT', 'Ice Box', 'Icebox', "Kay/O's Map 2", '', None, 0, 12,
             'Écarté', 'unknown']
    add('map_key', {'values': names}, [position_insights.map_key(n) for n in names])

    for fact_set in ('shapes', 'regions', 'few'):
        facts = world.fact_set(fact_set)
        add('shape_of', {'facts': fact_set}, [position_insights.shape_of(f) for f in facts])
        add('site_split', {'facts': fact_set},
            [position_insights.site_split(f) for f in facts])

    for fact_set in ('world', 'attack', 'few', 'four_games', 'five_games', 'undecided',
                     'one_match', 'shapes', 'empty'):
        facts = world.fact_set(fact_set)
        add('summary', {'facts': fact_set}, position_insights._summary(facts))
        add('interval', {'facts': fact_set}, position_insights._interval(facts))

    def scope(stack, range_key='90d', mode='competitive', geometry=CURRENT_GEOMETRY,
              all_present=False, map_filter=None, rules=None, facts='world', full=False):
        spec = {'stack': stack, 'range': range_key}
        args = {'stack': spec, 'facts': facts, 'mode': mode, 'geometry_hash': geometry,
                'all_present': all_present, 'map_filter': map_filter}
        if rules:
            args['rules_version'] = rules
        # The cards pass the stack's kept rows: an account linked to two
        # members is already left out.
        members = resolve_stack(world, spec).rows_by_member
        call = (members, world.fact_set(facts), mode, geometry, all_present, map_filter)
        current = position_insights.RULES_VERSION
        position_insights.RULES_VERSION = rules or current
        try:
            # Every case checks the scope's numbers through the setup and lurk
            # results; a few also check its groups and classified facts.
            if full:
                add('formation_scope', args, position_insights.formation_scope(*call),
                    encoder=encode_scope)
            for fn in ('setup_formations', 'lurk_formations'):
                add(fn, args, getattr(position_insights, fn)(*call),
                    encoder=lambda result: encode_scope(result, full=False))
        finally:
            position_insights.RULES_VERSION = current

    scope('five', full=True)
    scope('five', geometry=None, full=True)
    scope('five', geometry='geo-old')
    scope('five', geometry='geo-unseen')
    scope('five', all_present=True, full=True)
    scope('five', all_present=True, geometry=None)
    for map_filter in ('ascent', 'haven', 'nomap', ''):
        scope('five', map_filter=map_filter, full=map_filter == 'ascent')
    scope('five', map_filter='lotus', geometry=None, all_present=True)
    for mode in ('unrated', 'swiftplay', 'teamdeathmatch', 'deathmatch'):
        scope('five', mode=mode, full=mode == 'unrated')
    scope('five', range_key='all')
    scope('five', range_key='30d', full=True)
    scope('five', range_key='14d', geometry=None)
    scope('five', rules='formations-1', full=True)
    scope('five', rules='formations-1', geometry=None)
    for facts in ('empty', 'few', 'one_match', 'attack'):
        scope('five', facts=facts, full=facts == 'few')
    scope('five_reversed', range_key='30d', full=True)
    scope('five_reversed', all_present=True)
    for name in ('trio', 'duo', 'overlap', 'solo', 'ghost', 'none', 'separated'):
        scope(name, full=name in ('overlap', 'ghost', 'none'))
    for name in ('trio', 'ghost', 'none'):
        scope(name, geometry=None, all_present=True)
    scope('trio', mode='unrated', geometry=None)
    scope('duo', map_filter='bind', full=True)
    # Every evidence gate exactly met, then each missed by the smallest step.
    for name in GATE_STACKS:
        scope(name, facts=name, full=name == 'gate_exact')
    scope('gate_exact', facts='gate_team_names')


def trim(values):
    """A row without its trailing nulls (the loader puts them back)."""
    while values and values[-1] is None:
        values.pop()
    return values


def build_data(world):
    """The fixture data the TypeScript test loads: rows and facts in columns."""
    return {
        'now': iso(NOW),
        'row_fields': list(ROW_FIELDS),
        'rows': [trim([row[field] for field in ROW_FIELDS]) for row in world.rows],
        # The per-account lists only fed the members' datasets above.
        'datasets': {name: rids for name, rids in world.datasets.items()
                     if not name.startswith('p-')},
        'fact_fields': list(FACT_FIELDS),
        'facts': [[fact[field] for field in FACT_FIELDS] for fact in world.facts],
        'fact_sets': world.fact_sets,
        'stacks': {name: [[member, names] for member, names in members]
                   for name, members in world.stacks.items()},
        'entries': {name: [[member, rid] for member, rid in entries]
                    for name, entries in world.entries.items()},
    }


def build():
    """Every golden file as ``{file name: JSON-serialisable content}``."""
    world = build_world()
    cases = Cases()
    with production_float_sums():
        helper_cases(world, cases)
        constant_cases(cases)
        trend_cases(world, cases)
        insight_cases(world, cases)
        stack_cases(world, cases)
        formation_cases(world, cases)
    files = {'data.json': build_data(world)}
    for module, items in cases.files.items():
        files[module + '.json'] = {'cases': items}
    return files


def dumps(content):
    """Compact JSON with one row, fact or case per line, so diffs stay readable."""
    def compact(value):
        return json.dumps(value, separators=(',', ':'), ensure_ascii=False, allow_nan=False)

    parts = []
    for key, value in content.items():
        if key in ('cases', 'rows', 'facts'):
            body = '[\n' + ',\n'.join(compact(item) for item in value) + '\n]'
        else:
            body = compact(value)
        parts.append(compact(key) + ':' + body)
    return '{\n' + ',\n'.join(parts) + '\n}\n'


def main():
    files = build()
    os.makedirs(GOLDEN_DIR, exist_ok=True)
    for name in os.listdir(GOLDEN_DIR):
        if name.endswith('.json') and name not in files:
            os.remove(os.path.join(GOLDEN_DIR, name))
    total = 0
    for name, content in sorted(files.items()):
        text = dumps(content)
        with open(os.path.join(GOLDEN_DIR, name), 'w', encoding='utf-8') as handle:
            handle.write(text)
        total += len(text.encode('utf-8'))
        counts = {}
        for case in content.get('cases', ()):
            counts[case['fn']] = counts.get(case['fn'], 0) + 1
        detail = ', '.join('%s %d' % item for item in counts.items())
        print('%-16s %8d bytes  %s' % (name, len(text.encode('utf-8')), detail))
    print('total %d bytes' % total)


if __name__ == '__main__':
    main()

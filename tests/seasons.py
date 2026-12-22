"""A made-up player's competitive games, simulated round by round.

The levels and the game-to-game spread are those of the Gold and Platinum
players measured in ``docs/coaching-design.md``, so rules tested on these meet
about the luck they meet for real.
"""

import random
from datetime import datetime, timedelta, timezone

import trends

START = datetime(2026, 6, 1, 19, tzinfo=timezone.utc)
MAPS = ('Ascent', 'Bind', 'Haven', 'Lotus', 'Split', 'Sunset')
AGENTS = {'Jett': 'duelist', 'Omen': 'controller', 'Sova': 'initiator', 'Sage': 'sentinel'}
# Chance of each number of kills in a round, from none to five.
KILLS = (0.50, 0.32, 0.128, 0.04, 0.010, 0.002)


def role_of(agent):
    return AGENTS.get(agent)


def game(rnd, at=START, number=0, puuid='me', agent=None, headshots=0.19, first_deaths=0.103,
         more_kills=0.0, more_damage=0.0, assists=0.28, analysed=True):
    """One trend row. ``more_kills`` moves that share of rounds from one kill to two."""
    won = rnd.random() < 0.5
    rounds = 13 + min(int(rnd.triangular(2, 12, 8)), 11)
    ours = 13 if won else rounds - 13
    # Everyone has better and worse days, and an easy game is easy for all.
    day = rnd.gauss(0, 0.10) + (ours / rounds - 0.5) * 0.5
    aim = max(0.02, headshots + rnd.gauss(0, 0.045))
    chances = [KILLS[0] - 0.5 * day, KILLS[1] - more_kills, KILLS[2] + more_kills + 0.3 * day,
               *KILLS[3:]]
    row = dict.fromkeys((
        'kills', 'deaths', 'assists', 'headshots', 'bodyshots', 'legshots', 'damage_made',
        'damage_received', 'kast_rounds', 'first_bloods', 'first_deaths', 'rounds_survived',
        'multikills_2k', 'multikills_3k', 'multikills_4k', 'multikills_5k'), 0)
    for i in range(rounds):
        kills = rnd.choices(range(6), chances)[0]
        first = rnd.random() < first_deaths
        dead = first or rnd.random() < 0.69 - 0.6 * day
        helped = sum(rnd.random() < assists / 3 for _ in range(3))
        damage = kills * 130 + rnd.choice((0, 0, 40, 78, 110)) + more_damage
        for _ in range(round(damage / 38)):
            row['headshots' if rnd.random() < aim else
                'legshots' if rnd.random() < 0.08 else 'bodyshots'] += 1
        row['kills'] += kills
        row['deaths'] += dead
        row['assists'] += helped
        row['damage_made'] += damage
        row['damage_received'] += (175 if dead else rnd.choice((0, 30, 90)))
        row['first_deaths'] += first
        row['first_bloods'] += not first and kills > 0 and rnd.random() < 0.2
        row['rounds_survived'] += not dead
        row['kast_rounds'] += bool(kills or helped or not dead or rnd.random() < 0.1)
        if kills >= 2:
            row[f'multikills_{kills}k'] += 1
    row.update(
        puuid=puuid, match_id=f'm{number}', mode='competitive', map=rnd.choice(MAPS),
        agent=agent or rnd.choice(tuple(AGENTS)), started_at=at.isoformat(), _started_at_utc=at,
        rounds_played=rounds, won=int(won), team='red', score=row['kills'] * 210,
        has_rich=int(analysed), analysis_version=trends.ANALYSIS_VERSION if analysed else 0,
        analysis_valid=analysed, has_sides=0, pistol_rounds_won=1, pistol_rounds_played=2)
    if not analysed:
        row.update(dict.fromkeys(('kast_rounds', 'first_bloods', 'first_deaths', 'rounds_survived',
                                  'multikills_2k', 'multikills_3k', 'multikills_4k',
                                  'multikills_5k')))
    return row


def season(games, seed=1, start=START, first=0, **player):
    """``games`` in a row, about three a day, oldest first."""
    rnd = random.Random(seed)
    return [game(rnd, start + timedelta(days=(first + i) // 3, hours=(first + i) % 3),
                 first + i, **player) for i in range(games)]


def store(db, discord_id, rows, puuid='me', name='Me'):
    """Put a season into a real database, for a player linked to ``puuid``."""
    if puuid not in {a['puuid'] for a in db.get_linked_accounts([puuid])}:
        db.link_valorant_account(discord_id, name, 'NA1', puuid)
    db.store_player_match_light_bulk([(puuid, r['match_id'], r) for r in rows])
    rich = [(puuid, r['match_id'], r) for r in rows if r['has_rich']]
    db.store_player_match_stats_bulk([
        (p, m, dict(r, extra={'analysis_version': trends.ANALYSIS_VERSION,
                              'analysis_valid': True})) for p, m, r in rich])

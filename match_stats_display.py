"""The stats behind each player's line when a match recap is in words."""

from typing import Any, Dict, Optional

from valorant_client import valorant_client


def _rounds_played(match: Dict[str, Any]) -> int:
    return (match.get('metadata', {}).get('rounds_played')
            or len(match.get('rounds', []))
            or 0)


def player_display_stats(match: Dict[str, Any], player_data: Dict[str, Any],
                         puuid: Optional[str]) -> Dict[str, Any]:
    """Resolve the stats shown for one player in the recap.

    Uses the tournament-grade row (KAST/FK/FD/MK) when the player is found in
    the match's round data, otherwise falls back to the basic scoreboard so
    untracked teammates and sparse test data still render.
    """
    rounds = _rounds_played(match) or 1
    row = valorant_client.build_match_stats_row(match, puuid) if puuid else None

    if row:
        kills, deaths, assists = row['kills'], row['deaths'], row['assists']
        score, damage = row['score'], row['damage_made']
        shots = row['headshots'] + row['bodyshots'] + row['legshots']
        # No recorded hits means no headshot share, not a 0% one
        hs = round(row['headshots'] / shots * 100) if shots else None
        kast = first_kills = first_deaths = multikills = None
        if (row.get('extra') or {}).get('analysis_valid'):
            kast = round(row['kast_rounds'] / rounds * 100)
            first_kills, first_deaths = row['first_bloods'], row['first_deaths']
            multikills = row['multikills_3k'] + row['multikills_4k'] + row['multikills_5k']
    else:
        stats = player_data.get('stats', {})
        kills = stats.get('kills', 0)
        deaths = stats.get('deaths', 0)
        assists = stats.get('assists', 0)
        score = stats.get('score', 0)
        damage = player_data.get('damage_made', 0)
        shots = stats.get('headshots', 0) + stats.get('bodyshots', 0) + stats.get('legshots', 0)
        hs = round(stats.get('headshots', 0) / shots * 100) if shots else None
        kast = first_kills = first_deaths = multikills = None

    agent = player_data.get('character', '') or ''

    return {
        'kills': kills, 'deaths': deaths, 'assists': assists,
        'acs': round(score / rounds) if rounds else 0,
        'adr': round(damage / rounds) if rounds else 0,
        'kd': kills / deaths if deaths else float(kills),
        'kda': (kills + assists) / deaths if deaths else float(kills + assists),
        'hs': hs, 'kast': kast,
        'fk': first_kills, 'fd': first_deaths, 'mk': multikills,
        'agent': agent,
    }

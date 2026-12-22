"""Tests for the post-match recap rendering helpers."""
import match_stats_display as msd


# --- per-player display stats ----------------------------------------------

def test_player_display_stats_falls_back_to_basic_scoreboard():
    """A player not present in the match's round data still gets ACS/ADR from
    the basic scoreboard (KAST/FK are unavailable)."""
    match = {'metadata': {'rounds_played': 20}, 'rounds': [],
             'players': {'all_players': []}}
    pdata = {'stats': {'kills': 10, 'deaths': 5, 'assists': 3, 'score': 5000},
             'damage_made': 3000}
    s = msd.player_display_stats(match, pdata, puuid=None)
    assert s['kills'] == 10
    assert s['acs'] == 250   # 5000 / 20
    assert s['adr'] == 150   # 3000 / 20
    assert s['kast'] is None and s['fk'] is None
    # No 'character' in the basic player_data → agent comes back empty.
    assert s['agent'] == ''


def test_player_display_stats_includes_agent():
    """The agent (Henrik 'character') is surfaced so the recap can show it."""
    match = {'metadata': {'rounds_played': 20}, 'rounds': [],
             'players': {'all_players': []}}
    pdata = {'character': 'Jett',
             'stats': {'kills': 10, 'deaths': 5, 'assists': 3, 'score': 5000},
             'damage_made': 3000}
    s = msd.player_display_stats(match, pdata, puuid=None)
    assert s['agent'] == 'Jett'


# --- views ------------------------------------------------------------------

def test_recap_view_none_without_match_id():
    assert msd.recap_view(None) is None
    assert msd.recap_view("") is None


def test_recap_view_encodes_match_id_in_button():
    view = msd.recap_view('match-xyz')
    assert view is not None
    assert [button.custom_id for button in view.children] == [
        'shooty:advstats:match-xyz', 'shooty:review:match-xyz', 'shooty:replay:match-xyz']

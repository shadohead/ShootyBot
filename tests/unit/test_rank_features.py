"""Tests for rank/RR integration, head-to-head comparison, and session recap."""

import pytest
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, AsyncMock, patch
import discord

import rank_ups

from valorant_client import ValorantClient, tier_name, rank_emoji, get_player_rank
from api_clients import APIResponse
from match_tracker import MatchTracker


# ---------------------------------------------------------------------------
# Rank helper functions
# ---------------------------------------------------------------------------

def test_tier_name_maps_known_tiers():
    assert tier_name(0) == "Unrated"
    assert tier_name(18) == "Diamond 1"
    assert tier_name(27) == "Radiant"


def test_tier_name_handles_bad_input():
    assert tier_name(None) == "Unrated"
    assert tier_name("not-a-number") == "Unrated"
    assert tier_name(999) == "Unrated"


def test_rank_emoji_by_family():
    assert rank_emoji("Diamond 1") == "💎"
    assert rank_emoji("Radiant") == "✨"
    assert rank_emoji(None) == "❔"


def test_get_player_rank_prefers_patched_string():
    assert get_player_rank({'currenttier_patched': 'Ascendant 2', 'currenttier': 22}) == "Ascendant 2"


def test_get_player_rank_falls_back_to_numeric():
    assert get_player_rank({'currenttier': 21}) == "Ascendant 1"


def test_get_player_rank_returns_none_when_absent():
    assert get_player_rank({'stats': {}}) is None


# ---------------------------------------------------------------------------
# get_mmr
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_get_mmr_parses_response():
    client = ValorantClient()
    mmr_data = {
        'current_data': {
            'currenttier': 18,
            'currenttierpatched': 'Diamond 1',
            'ranking_in_tier': 45,
            'mmr_change_to_last_game': 18,
            'elo': 1845,
        },
        'highest_rank': {'patched_tier': 'Diamond 2'},
    }
    client.get = AsyncMock(return_value=APIResponse(data={'data': mmr_data}, status_code=200))

    result = await client.get_mmr('user', 'tag')

    assert result['tier'] == 'Diamond 1'
    assert result['rr'] == 45
    assert result['rr_change'] == 18
    assert result['elo'] == 1845
    assert result['peak'] == 'Diamond 2'
    assert result['emoji'] == '💎'
    # versioned endpoints share one immutable base URL
    assert client.base_url == "https://api.henrikdev.xyz/valorant"


@pytest.mark.asyncio
async def test_get_mmr_returns_none_on_failure():
    client = ValorantClient()
    client.get = AsyncMock(return_value=APIResponse(data={}, status_code=404))
    assert await client.get_mmr('user', 'tag') is None


@pytest.mark.asyncio
async def test_get_mmr_returns_none_on_exception():
    client = ValorantClient()
    client.get = AsyncMock(side_effect=Exception("boom"))
    assert await client.get_mmr('user', 'tag') is None
    # base URL is never mutated, even when the call blows up
    assert client.base_url == "https://api.henrikdev.xyz/valorant"


# ---------------------------------------------------------------------------
# Rank-up detection (only this match's own mmr-history row is trusted)
#
# Rows as get_recent_competitive_updates returns them, newest first.
# ---------------------------------------------------------------------------

def _row(match_id, tier, rr, change):
    from valorant_client import tier_name as _tier_name
    return {'match_id': match_id, 'started_at': None, 'rr': rr, 'rr_change': change,
            'tier': tier, 'tier_name': _tier_name(tier)}


# Platinum 3 (88 RR) -> Diamond 1 (10 RR) on a +22 win
ONE_HISTORY = [
    _row('m-3', 18, 10, 22),
    _row('m-2', 17, 88, 22),
    _row('m-1', 17, 66, -15),
]
# Promoted from Gold 3 to Platinum 1 with m-1, then a normal +33 win
TWO_HISTORY = [
    _row('m-3', 15, 66, 21),
    _row('m-2', 15, 45, 33),
    _row('m-1', 15, 12, 25),
    _row('m-0', 14, 87, -13),
]


def test_promotion_detected_from_tier_change():
    assert rank_ups.in_history(ONE_HISTORY, 'm-3') == (True, 'Diamond 1')
    assert rank_ups.in_history(TWO_HISTORY, 'm-1') == (True, 'Platinum 1')


def test_ordinary_win_is_not_a_promotion():
    assert rank_ups.in_history(ONE_HISTORY, 'm-2') == (False, 'Platinum 3')
    assert rank_ups.in_history(TWO_HISTORY, 'm-2') == (False, 'Platinum 1')


def test_missing_match_row_is_unknown_not_a_promotion():
    """Regression: a recap went out before Henrik had the player's row for the
    match. Their newest one was the promotion of the match before, which was
    then told a second time."""
    history_before_row_landed = TWO_HISTORY[2:]
    assert rank_ups.in_history(history_before_row_landed, 'm-2') is None


def test_rr_loss_is_never_a_promotion():
    assert rank_ups.is_promotion(_row('m', 18, 5, -16), _row('p', 17, 21, 10)) is False


def test_leaving_placements_is_not_a_promotion():
    assert rank_ups.is_promotion(_row('m', 15, 10, 20), _row('p', 0, 0, 0)) is False


def test_rr_arithmetic_fallback_when_tiers_unknown():
    promoted = {'match_id': 'm', 'rr': 5, 'rr_change': 18}
    not_promoted = {'match_id': 'm', 'rr': 45, 'rr_change': 18}
    assert rank_ups.is_promotion(promoted, None) is True
    assert rank_ups.is_promotion(not_promoted, None) is False


def squad(*puuids):
    """Players by PUUID, with ids 1, 2 and so on."""
    return [{'member': SimpleNamespace(id=n, display_name=f'Player{n}'),
             'account': {'puuid': puuid}, 'player_data': {'currenttier_patched': 'Platinum 3'}}
            for n, puuid in enumerate(puuids, 1)]


@pytest.fixture
def histories(monkeypatch):
    """What Henrik answers, by PUUID: a history, or one after the other."""
    answers = {}
    client = MagicMock()

    async def ask(username, tag, puuid=None, force_refresh=False):
        assert force_refresh        # a saved answer would only be a late one
        answer = answers[puuid]
        if isinstance(answer, Exception):
            raise answer
        return answer.pop(0) if answer and isinstance(answer[0], list) else answer
    client.get_recent_competitive_updates = AsyncMock(side_effect=ask)
    client.get_mmr = AsyncMock()
    monkeypatch.setattr(rank_ups, 'valorant_client', client)
    answers['client'] = client
    return answers


@pytest.mark.asyncio
async def test_check_splits_promoted_and_pending(histories):
    histories.update({'one': ONE_HISTORY, 'two': TWO_HISTORY[2:]})
    ours = squad('one', 'two')
    assert await rank_ups.check(ours, 'm-3') == ({1: 'Diamond 1'}, ours[1:])
    # The current rank can be about an earlier game, so it is never asked for
    histories['client'].get_mmr.assert_not_called()


@pytest.mark.asyncio
async def test_check_skips_whoever_cannot_be_looked_up(histories):
    histories['one'] = ONE_HISTORY
    assert await rank_ups.check(squad(None, 'one'), 'm-3') == ({2: 'Diamond 1'}, [])
    assert await rank_ups.check(squad('one'), None) == ({}, [])


@pytest.mark.asyncio
@pytest.mark.parametrize('answer', [None, [], OSError('down')])
async def test_check_without_an_answer_is_pending(histories, answer):
    histories['one'] = answer
    ours = squad('one')
    assert await rank_ups.check(ours, 'm-3') == ({}, ours)


def test_field_says_from_where_to_where():
    assert rank_ups.field(squad('one', 'two', 'three'), {1: 'Diamond 1', 3: None}) == (
        "**Player1**: Platinum 3 → 💎 **Diamond 1**\n**Player3**")


def posted(*fields):
    embed = discord.Embed()
    for name in fields:
        embed.add_field(name=name, value='untouched', inline=False)
    return MagicMock(embeds=[embed], edit=AsyncMock())


@pytest.mark.asyncio
async def test_follow_up_adds_a_late_rank_up_above_the_rest(histories, monkeypatch):
    monkeypatch.setattr(rank_ups, 'RETRY_SECONDS', 0)
    histories['one'] = [ONE_HISTORY[1:], ONE_HISTORY]       # not there yet, then there
    message, ours = posted('Highlights'), squad('one')
    await rank_ups.follow_up([message], ours, 'm-3', {}, ours)
    message.edit.assert_awaited_once()
    late, rest = message.edit.await_args.kwargs['embed'].fields
    assert late.name == rank_ups.FIELD and '**Diamond 1**' in late.value
    assert rest.value == 'untouched'


@pytest.mark.asyncio
async def test_follow_up_gives_up_without_editing(histories, monkeypatch):
    monkeypatch.setattr(rank_ups, 'RETRY_SECONDS', 0)
    monkeypatch.setattr(rank_ups, 'RETRIES', 3)
    histories['one'] = ONE_HISTORY[1:]
    message, ours = posted(), squad('one')
    await rank_ups.follow_up([message], ours, 'm-3', {}, ours)
    assert histories['client'].get_recent_competitive_updates.await_count == 3
    message.edit.assert_not_awaited()


# ---------------------------------------------------------------------------
# build_session_recap
# ---------------------------------------------------------------------------

def _make_session(start, end, duration):
    session = MagicMock()
    session.start_time = start
    session.end_time = end
    session.duration_minutes = duration
    return session


@pytest.mark.asyncio
async def test_session_recap_with_games(discord_member_factory):
    bot = MagicMock(spec=discord.Client)
    tracker = MatchTracker(bot)

    m1 = discord_member_factory(user_id=1, name='Alice')
    m2 = discord_member_factory(user_id=2, name='Bob')
    m1.bot = False
    m2.bot = False
    guild = MagicMock(spec=discord.Guild)

    match = {
        'metadata': {'matchid': 'm1', 'game_start': '2024-01-01T00:30:00Z'},
        'teams': {'red': {'has_won': True}, 'blue': {'has_won': False}},
        'players': {'all_players': [
            {'puuid': 'pa', 'team': 'Red', 'stats': {'kills': 25, 'deaths': 10, 'assists': 5}},
            {'puuid': 'pb', 'team': 'Red', 'stats': {'kills': 12, 'deaths': 15, 'assists': 8}},
        ]},
    }

    fake_client = MagicMock()
    accounts = {1: [{'username': 'Alice', 'tag': 'NA1', 'puuid': 'pa'}],
                2: [{'username': 'Bob', 'tag': 'NA1', 'puuid': 'pb'}]}
    fake_client.get_all_linked_accounts.side_effect = lambda uid: accounts.get(uid, [])
    fake_client.get_linked_account.side_effect = lambda uid: accounts.get(uid, [None])[0]
    fake_client.get_recent_competitive_updates = AsyncMock(return_value=[
        {'match_id': 'm1',
         'started_at': datetime(2024, 1, 1, 0, 30, tzinfo=timezone.utc),
         'rr_change': 20}
    ])
    fake_client.get_match_details = AsyncMock(return_value=match)
    fake_client.record_match_stats_for_players = MagicMock(return_value=2)
    fake_client.get_mmr = AsyncMock(return_value=None)

    session = _make_session('2024-01-01T00:00:00+00:00', '2024-01-01T02:00:00+00:00', 120)

    with patch('match_tracker.valorant_client', fake_client):
        embed = await tracker.build_session_recap(guild, [m1, m2], session)

    assert embed.title == "📊 Session Recap"
    assert '1 game' in embed.description
    assert '1W-0L' in embed.description
    scoreboard = next(f for f in embed.fields if 'Scoreboard' in f.name)
    # Alice has the better KDA, so she is crowned MVP / listed first
    assert '👑' in scoreboard.value
    assert 'Alice' in scoreboard.value
    assert 'Bob' in scoreboard.value
    mvp = next(f for f in embed.fields if 'MVP' in f.name)
    assert 'Alice' in mvp.value


@pytest.mark.asyncio
async def test_session_recap_includes_unlinked_teammates(discord_member_factory):
    """Players on the stack's team without a linked account still make the
    session scoreboard (by riot name); enemies never do."""
    bot = MagicMock(spec=discord.Client)
    tracker = MatchTracker(bot)

    m1 = discord_member_factory(user_id=1, name='Alice')
    m1.bot = False
    guild = MagicMock(spec=discord.Guild)

    match = {
        'metadata': {'matchid': 'm1', 'game_start': '2024-01-01T00:30:00Z'},
        'teams': {'red': {'has_won': True}, 'blue': {'has_won': False}},
        'players': {'all_players': [
            {'puuid': 'pa', 'name': 'Alice', 'tag': 'NA1', 'team': 'Red',
             'stats': {'kills': 12, 'deaths': 10, 'assists': 5}},
            {'puuid': 'pu', 'name': 'UnlinkedBuddy', 'tag': '007', 'team': 'Red',
             'stats': {'kills': 25, 'deaths': 5, 'assists': 9}},
            {'puuid': 'pe', 'name': 'EnemyGuy', 'tag': 'KR1', 'team': 'Blue',
             'stats': {'kills': 30, 'deaths': 12, 'assists': 2}},
        ]},
    }

    fake_client = MagicMock()
    fake_client.get_all_linked_accounts.side_effect = \
        lambda uid: [{'username': 'Alice', 'tag': 'NA1', 'puuid': 'pa'}] if uid == 1 else []
    fake_client.get_linked_account.side_effect = \
        lambda uid: {'username': 'Alice', 'tag': 'NA1', 'puuid': 'pa'} if uid == 1 else None
    fake_client.get_recent_competitive_updates = AsyncMock(return_value=[
        {'match_id': 'm1',
         'started_at': datetime(2024, 1, 1, 0, 30, tzinfo=timezone.utc),
         'rr_change': 20}
    ])
    fake_client.get_match_details = AsyncMock(return_value=match)
    fake_client.record_match_stats_for_players = MagicMock(return_value=1)
    fake_client.get_mmr = AsyncMock(return_value=None)

    session = _make_session('2024-01-01T00:00:00+00:00', '2024-01-01T02:00:00+00:00', 120)

    with patch('match_tracker.valorant_client', fake_client):
        embed = await tracker.build_session_recap(guild, [m1], session)

    scoreboard = next(f for f in embed.fields if 'Scoreboard' in f.name)
    assert 'Alice' in scoreboard.value
    assert 'UnlinkedBuddy#007' in scoreboard.value
    assert 'EnemyGuy' not in scoreboard.value
    # The unlinked buddy has the best KDA and takes the crown/MVP
    mvp = next(f for f in embed.fields if 'MVP' in f.name)
    assert 'UnlinkedBuddy#007' in mvp.value


@pytest.mark.asyncio
async def test_session_recap_no_games(discord_member_factory):
    bot = MagicMock(spec=discord.Client)
    tracker = MatchTracker(bot)
    m1 = discord_member_factory(user_id=1, name='Alice')
    m1.bot = False
    guild = MagicMock(spec=discord.Guild)

    fake_client = MagicMock()
    fake_client.get_all_linked_accounts.return_value = []
    fake_client.get_linked_account.return_value = None
    fake_client.get_recent_competitive_updates = AsyncMock(return_value=[])
    fake_client.get_match_details = AsyncMock(return_value=None)
    fake_client.get_mmr = AsyncMock(return_value=None)

    session = _make_session('2024-01-01T00:00:00+00:00', '2024-01-01T00:45:00+00:00', 45)

    with patch('match_tracker.valorant_client', fake_client):
        embed = await tracker.build_session_recap(guild, [m1], session)

    assert embed.title == "📊 Session Recap"
    assert any('No tracked games' in f.name for f in embed.fields)


@pytest.mark.asyncio
async def test_session_recap_excludes_out_of_window_matches(discord_member_factory):
    bot = MagicMock(spec=discord.Client)
    tracker = MatchTracker(bot)
    m1 = discord_member_factory(user_id=1, name='Alice')
    m1.bot = False
    guild = MagicMock(spec=discord.Guild)

    # Match played long before the session window
    fake_client = MagicMock()
    fake_client.get_all_linked_accounts.return_value = [{'username': 'Alice', 'tag': 'NA1', 'puuid': 'pa'}]
    fake_client.get_linked_account.return_value = {'username': 'Alice', 'tag': 'NA1', 'puuid': 'pa'}
    fake_client.get_recent_competitive_updates = AsyncMock(return_value=[
        {'match_id': 'old',
         'started_at': datetime(2023, 12, 1, 0, 0, tzinfo=timezone.utc),
         'rr_change': 20}
    ])
    fake_client.get_match_details = AsyncMock()
    fake_client.get_mmr = AsyncMock(return_value=None)

    session = _make_session('2024-01-01T00:00:00+00:00', '2024-01-01T02:00:00+00:00', 120)

    with patch('match_tracker.valorant_client', fake_client):
        embed = await tracker.build_session_recap(guild, [m1], session)

    assert any('No tracked games' in f.name for f in embed.fields)
    # Out-of-window matches must not trigger a (heavy) details fetch
    fake_client.get_match_details.assert_not_called()

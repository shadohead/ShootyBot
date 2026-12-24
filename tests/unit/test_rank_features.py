"""Tests for rank/RR integration."""

import pytest
from types import SimpleNamespace
from unittest.mock import MagicMock, AsyncMock
import discord

import rank_ups

from valorant_client import ValorantClient, tier_name, rank_emoji, get_player_rank
from api_clients import APIResponse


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


def test_a_rank_up_says_from_where_to_where():
    assert rank_ups.told(squad('one', 'two', 'three'), {1: 'Diamond 1', 3: None}) == (
        "**Player1**: Platinum 3 → 💎 **Diamond 1**\n**Player3**")


def test_ranks_are_found_on_the_card_by_puuid():
    """Whoever isn't linked has theirs for an id (``match_squad``)."""
    assert rank_ups.by_puuid(squad('one', 'two', 'three'), {1: 'Diamond 1', 3: None}) == {
        'one': 'Diamond 1', 'three': None}


class Posted:
    """A recap that went out before every rank was known."""
    match_id = 'm-3'

    def __init__(self, monkeypatch, *pending, gone=None, broken=0):
        self.rank_ups, self.pending = {7: 'Gold 1'}, squad(*pending)
        self.drawn, self.shown, self.broken = [], {}, broken
        monkeypatch.setattr(rank_ups, 'RETRY_SECONDS', 0)

        async def change(message, edit):
            if message == gone:
                raise discord.NotFound(MagicMock(status=404), 'Unknown Message')
            self.shown.setdefault(message, []).append(edit())
        monkeypatch.setattr(rank_ups.recap_message, 'change', change)

    async def promoting(self, ranks):
        self.drawn.append(dict(ranks))
        if len(self.drawn) <= self.broken:
            raise ValueError('pen')
        return SimpleNamespace(put_on=lambda ranks=dict(ranks): ranks)


@pytest.mark.asyncio
async def test_follow_up_adds_a_late_rank_up(histories, monkeypatch):
    histories['one'] = [ONE_HISTORY[1:], ONE_HISTORY]       # not there yet, then there
    recap = Posted(monkeypatch, 'one')
    await rank_ups.follow_up(['here', 'there'], recap)
    # Next to those who were known in time, and drawn once for all of them.
    told = [{7: 'Gold 1', 1: 'Diamond 1'}]
    assert recap.shown == {'here': told, 'there': told} and recap.drawn == told
    assert recap.rank_ups == {7: 'Gold 1'}


@pytest.mark.asyncio
async def test_follow_up_gives_up_without_editing(histories, monkeypatch):
    monkeypatch.setattr(rank_ups, 'RETRIES', 3)
    histories['one'] = ONE_HISTORY[1:]
    recap = Posted(monkeypatch, 'one')
    await rank_ups.follow_up(['recap'], recap)
    assert histories['client'].get_recent_competitive_updates.await_count == 3
    assert not recap.shown and not recap.drawn


@pytest.mark.asyncio
async def test_a_deleted_recap_does_not_cost_the_other_one_its_rank_ups(histories, monkeypatch):
    histories['one'] = [ONE_HISTORY]
    recap = Posted(monkeypatch, 'one', gone='gone')
    await rank_ups.follow_up(['gone', 'kept'], recap)
    assert list(recap.shown) == ['kept']


@pytest.mark.asyncio
async def test_a_rank_up_that_could_not_be_drawn_is_drawn_again(histories, monkeypatch):
    """Nobody is asked about a second time for it."""
    histories['one'] = [ONE_HISTORY]
    recap = Posted(monkeypatch, 'one', broken=2)
    await rank_ups.follow_up(['recap'], recap)
    assert len(recap.drawn) == 3 and recap.shown == {'recap': [{7: 'Gold 1', 1: 'Diamond 1'}]}
    assert histories['client'].get_recent_competitive_updates.await_count == 1

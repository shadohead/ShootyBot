"""Match recaps belong in the Valorant channel, never in an unrelated one."""

import pytest
from unittest.mock import AsyncMock, MagicMock, patch

import discord

from match_tracker import MatchTracker


def make_channel(channel_id, name):
    channel = MagicMock()
    channel.id = channel_id
    channel.name = name
    channel.send = AsyncMock(return_value=MagicMock())
    return channel


def make_context(members):
    context = MagicMock()
    context.bot_soloq_user_set = set(members)
    context.bot_fullstack_user_set = set()
    return context


def make_member(user_id):
    member = MagicMock(spec=discord.Member)
    member.id = user_id
    return member


FITNESS = make_channel(1, 'fitness')
SHOOTY = make_channel(2, 'shooty-games')
LFG = make_channel(3, 'lfg')
CLIPS = make_channel(4, 'valorant-clips')
A, B = make_member(10), make_member(11)


@pytest.fixture
def route():
    """Channel names a recap for A and B goes to."""
    def _route(channels, queues=None, games=None):
        by_id = {c.id: c for c in channels}
        guild = MagicMock(spec=discord.Guild)
        guild.name = 'Guild'
        guild.text_channels = channels
        guild.get_channel.side_effect = by_id.get
        contexts = MagicMock()
        contexts.contexts = {c.id: make_context(m) for c, m in (queues or [])}
        database = MagicMock()
        database.get_all_channel_settings.return_value = [
            {'channel_id': c.id, 'game_name': game} for c, game in (games or [])]
        with patch('match_tracker.context_manager', contexts), \
                patch('match_tracker.database_manager', database):
            tracker = MatchTracker(MagicMock(spec=discord.Client))
            found = tracker._recap_channels(guild, [{'member': A}, {'member': B}])
        return [c.name for c in found]
    return _route


def test_one_queued_player_does_not_send_the_recap_to_the_first_channel(route):
    assert route([FITNESS, SHOOTY], [(SHOOTY, [A])]) == ['shooty-games']


def test_queue_in_another_channel_does_not_pull_the_recap_there(route):
    assert route([FITNESS, SHOOTY], [(FITNESS, [A, B])]) == ['shooty-games']


def test_registered_channel_beats_channel_names(route):
    channels = [FITNESS, SHOOTY, LFG]
    assert route(channels, [(SHOOTY, [A, B])], [(LFG, 'VALORANT'), (FITNESS, None)]) == ['lfg']


def test_registration_in_another_guild_is_ignored(route):
    assert route([FITNESS, SHOOTY], games=[(LFG, 'VALORANT')]) == ['shooty-games']


def test_queued_valorant_channel_beats_other_valorant_channels(route):
    channels = [CLIPS, SHOOTY, LFG]
    games = [(LFG, 'VALORANT'), (SHOOTY, 'VALORANT')]
    assert route(channels, [(SHOOTY, [A, B])], games) == ['shooty-games']
    assert route(channels) == ['shooty-games']


@pytest.mark.parametrize('queued', [[A], [A, B]])
def test_without_a_valorant_channel_the_recap_follows_the_queue(route, queued):
    assert route([FITNESS, LFG], [(LFG, queued)]) == ['lfg']


def test_no_valorant_channel_and_no_queue_posts_nowhere(route):
    assert route([FITNESS, LFG]) == []


@pytest.mark.asyncio
async def test_send_match_results_posts_nothing_without_a_channel():
    tracker = MatchTracker(MagicMock(spec=discord.Client))
    guild = MagicMock(spec=discord.Guild)
    guild.name = 'Guild'
    fitness = make_channel(1, 'fitness')
    guild.text_channels = [fitness]
    with patch.object(tracker, '_recap_channels', return_value=[]):
        await tracker._send_match_results(guild, {}, [{'member': A}])
    fitness.send.assert_not_called()

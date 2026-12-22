"""Match recaps belong in the Valorant channel, never in an unrelated one."""

import asyncio
import time

import aiohttp
import pytest
from unittest.mock import AsyncMock, MagicMock, patch

import discord

from coach_recap import Note
from match_tracker import MatchTracker
from tests.matches import FakeArt, game


def make_channel(channel_id, name):
    channel = MagicMock()
    channel.id = channel_id
    channel.name = name
    channel.send = AsyncMock(return_value=MagicMock())
    return channel


def make_context(members, hours_ago=0):
    """A queue holding ``members`` that was last used ``hours_ago``."""
    context = MagicMock()
    context.bot_soloq_user_set = set(members)
    context.bot_fullstack_user_set = set()
    context.current_st_message_id = None
    context.last_active = {m.id: time.time() - hours_ago * 3600 for m in members}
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
        contexts.contexts = {c.id: make_context(*queue) for c, *queue in (queues or [])}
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


def test_without_a_valorant_channel_an_old_queue_gets_nothing(route):
    """Queues stay open until ended, so a forgotten one must not attract recaps."""
    old, recent = (FITNESS, [A, B], 72), (LFG, [A], 5)
    assert route([FITNESS, LFG], [old]) == []
    assert route([FITNESS, LFG], [old, recent]) == ['lfg']


def test_without_a_valorant_channel_only_one_queue_gets_the_recap(route):
    assert route([FITNESS, LFG], [(FITNESS, [A], 0), (LFG, [A, B], 2)]) == ['lfg']
    assert route([FITNESS, LFG], [(FITNESS, [A, B], 6), (LFG, [A, B], 2)]) == ['lfg']


def test_a_channel_set_to_another_game_never_gets_a_recap(route):
    fitness = [(FITNESS, 'Workout')]
    assert route([FITNESS, LFG], [(FITNESS, [A, B])], fitness) == []
    assert route([CLIPS, SHOOTY], games=[(SHOOTY, 'Rocket League')]) == ['valorant-clips']


def test_a_queue_without_activity_times_is_as_old_as_its_post():
    context = make_context([])
    assert MatchTracker._queue_last_used(context) == 0
    now = time.time()
    context.current_st_message_id = discord.utils.time_snowflake(
        discord.utils.utcnow())
    assert abs(MatchTracker._queue_last_used(context) - now) < 5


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


# --- a channel that doesn't take the recap -----------------------------------

def refusal(status=403):
    return discord.Forbidden(MagicMock(status=status), 'Missing Permissions')


@pytest.mark.parametrize('error', [
    refusal(), aiohttp.ServerDisconnectedError(), ConnectionResetError()],
    ids=['not allowed', 'disconnected', 'reset'])
async def test_a_recap_survives_a_channel_that_does_not_take_its_picture(monkeypatch, error):
    async def no_files(**message):
        if 'file' in message:
            raise error
        return MagicMock(spec=discord.Message, **message)
    shut, words, whole = (make_channel(i, f'valorant-{i}') for i in range(3))
    shut.send = AsyncMock(side_effect=error)
    words.send = AsyncMock(side_effect=no_files)
    whole.send = AsyncMock(side_effect=lambda **message: MagicMock(**message))
    match = game('rrrrrrrrrrrrr')
    everyone = match['players']['all_players']
    tracker = MatchTracker(MagicMock(spec=discord.Client))
    tracker._check_rank_ups = AsyncMock(return_value=({}, []))
    tracker._post_rounds = AsyncMock()
    monkeypatch.setattr(tracker, '_recap_channels', lambda *_: [shut, words, whole])
    monkeypatch.setattr('match_view.assets', FakeArt())
    tracker._notes = AsyncMock(return_value={'red0': (Note('up', '38% headshots, usually 24%'),)})
    monkeypatch.setattr('match_tracker.RECAP_ROUNDS', True)
    await tracker._send_match_results(MagicMock(spec=discord.Guild), match, [
        {'member': MagicMock(id=1, display_name='Ming'), 'account': {'puuid': 'red0'},
         'player_data': everyone[0]}])
    said = words.send.await_args.kwargs
    fields = ' '.join(f"{f.name} {f.value}" for f in said['embed'].fields)
    assert 'file' not in said and '13' in fields and '38% headshots, usually 24%' in fields
    assert whole.send.await_args.kwargs['file'].filename == 'match.jpg'
    await asyncio.gather(*tracker._background_tasks)
    (posted, *_), _ = tracker._post_rounds.await_args
    assert len(posted) == 2         # the rounds follow where there is a recap

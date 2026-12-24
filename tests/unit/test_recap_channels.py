"""Match recaps belong in the Valorant channel, never in an unrelated one."""

import asyncio
import time

import aiohttp
import pytest
from unittest.mock import AsyncMock, MagicMock, patch

import discord

import match_recap
import rank_ups
import channel_game
import recap_posts
from coach_recap import Note
from context_manager import ContextManager, ShootyContext
from tests.layouts import shown
from tests.matches import FakeArt, game


def make_channel(channel_id, name):
    channel = MagicMock()
    channel.id = channel_id
    channel.name = name
    channel.send = AsyncMock(return_value=make_message(channel_id))
    return channel


def make_message(channel_id, **sent):
    message = MagicMock(id=channel_id * 100, **sent)
    message.channel.id = channel_id
    return message


def make_context(members, hours_ago=0):
    """A queue holding ``members`` that was last used ``hours_ago``."""
    context = ShootyContext(0)
    context.bot_soloq_user_set = set(members)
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
        contexts = ContextManager()
        contexts.contexts = {c.id: make_context(*queue) for c, *queue in (queues or [])}
        database = MagicMock()
        database.get_all_channel_settings.return_value = [
            {'channel_id': c.id, 'game_name': game} for c, game in (games or [])]
        with patch('channel_game.context_manager', contexts), \
                patch('channel_game.database_manager', database):
            found = recap_posts.channels_for(guild, [{'member': A}, {'member': B}])
        return [c.name for c in found]
    return _route


def test_one_queued_player_does_not_send_the_recap_to_the_first_channel(route):
    assert route([FITNESS, SHOOTY], [(SHOOTY, [A])]) == ['shooty-games']


def test_queue_in_another_channel_does_not_pull_the_recap_there(route):
    assert route([FITNESS, SHOOTY], [(FITNESS, [A, B])]) == ['shooty-games']


def test_a_registered_channel_makes_names_unnecessary(route):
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
def test_a_queue_nobody_knows_to_be_for_valorant_gets_no_recap(route, queued):
    """It used to, for the first day, which is how one ended up in #fitness."""
    assert route([FITNESS, LFG], [(FITNESS, queued)]) == []


def test_a_channel_where_queues_lead_to_matches_gets_the_recap(route, monkeypatch):
    """Whatever it is called, and however long ago its queue was opened."""
    monkeypatch.setattr(channel_game.channel_games, 'records',
                        {LFG.id: channel_game.Record(159, 92), FITNESS.id: channel_game.Record(40, 38)})
    gym = (FITNESS, [A, B], 0)
    assert route([FITNESS, LFG], [gym, (LFG, [A], 72)]) == ['lfg']
    assert route([FITNESS, LFG], [gym]) == ['lfg']
    assert route([FITNESS, LFG], [gym, (LFG, [A, B])], [(LFG, 'Rocket League')]) == []


def test_a_channel_set_to_another_game_never_gets_a_recap(route):
    fitness = [(FITNESS, 'Workout')]
    assert route([FITNESS, LFG], [(FITNESS, [A, B])], fitness) == []
    assert route([CLIPS, SHOOTY], games=[(SHOOTY, 'Rocket League')]) == ['valorant-clips']


def test_a_queue_without_activity_times_is_as_old_as_its_post():
    context = make_context([])
    assert context.last_used() == 0
    now = time.time()
    context.current_st_message_id = discord.utils.time_snowflake(
        discord.utils.utcnow())
    assert abs(context.last_used() - now) < 5


def test_no_valorant_channel_and_no_queue_posts_nowhere(route):
    assert route([FITNESS, LFG]) == []


# --- posting it, and what follows ---------------------------------------------

@pytest.fixture
def post(monkeypatch):
    """Post a match in these channels, with someone's rank not known yet."""
    monkeypatch.setattr(rank_ups, 'check', AsyncMock(
        side_effect=lambda squad, match_id: ({}, squad[:1])))
    monkeypatch.setattr(rank_ups, 'follow_up', AsyncMock())
    monkeypatch.setattr(recap_posts.replay_posts, 'follow', AsyncMock())
    monkeypatch.setattr(recap_posts, 'RECAP_ROUNDS', True)
    monkeypatch.setattr('match_view.assets', FakeArt())
    monkeypatch.setattr('match_recap.coach_recap.notes', AsyncMock(
        return_value={'red0': (Note('up', '38% headshots, usually 24%'),)}))
    monkeypatch.setattr(match_recap, 'build', AsyncMock(side_effect=match_recap.build))

    async def _post(*channels):
        match = game('r' * 13)
        monkeypatch.setattr(recap_posts, 'channels_for', lambda guild, members: list(channels))
        posts = recap_posts.RecapPosts('the bot')
        done = await posts.post(MagicMock(spec=discord.Guild, id=9), match, [
            {'member': MagicMock(id=1, display_name='Ming'), 'account': {'puuid': 'red0'},
             'player_data': match['players']['all_players'][0]}])
        await asyncio.gather(*posts._background_tasks)
        return done
    return _post


async def test_nothing_is_made_without_a_channel_for_it(post):
    assert await post()
    match_recap.build.assert_not_awaited()
    recap_posts.replay_posts.follow.assert_not_awaited()


async def test_what_follows_a_recap_knows_every_message_of_it(post):
    one, two = make_channel(1, 'one'), make_channel(2, 'two')
    await post(one, two)
    messages = [one.send.return_value, two.send.return_value]
    told, recap, untold = rank_ups.follow_up.await_args.args
    assert (told, recap.match_id, recap.rank_ups, untold) == (messages, 'm1', {}, False)
    assert recap.pending == recap.squad[:1] and len(recap.squad) == 5
    args = recap_posts.replay_posts.follow.await_args.args
    assert args[:2] == (messages, 'm1') and args[3] == 'the bot'


async def test_only_what_is_still_to_come_follows(post, monkeypatch):
    monkeypatch.setattr(recap_posts, 'RECAP_ROUNDS', False)
    rank_ups.check.side_effect = lambda squad, match_id: ({}, [])
    await post(make_channel(1, 'one'))
    rank_ups.follow_up.assert_not_awaited()
    recap_posts.replay_posts.follow.assert_not_awaited()


# --- a channel that doesn't take the recap -----------------------------------

def refusal(status=403):
    return discord.Forbidden(MagicMock(status=status), 'Missing Permissions')


@pytest.mark.parametrize('error', [
    refusal(), aiohttp.ServerDisconnectedError(), ConnectionResetError()],
    ids=['not allowed', 'disconnected', 'reset'])
async def test_a_recap_survives_a_channel_that_does_not_take_its_picture(post, error):
    async def no_files(**message):
        if 'files' in message:
            raise error
        return make_message(1, **message)
    shut, words, whole = (make_channel(i, f'valorant-{i}') for i in range(3))
    shut.send = AsyncMock(side_effect=error)
    words.send = AsyncMock(side_effect=no_files)
    await post(shut, words, whole)
    said = words.send.await_args.kwargs
    assert 'files' not in said
    text = shown(said['view'])
    assert text.startswith("🏆 **Victory 13-0** on Testmap\n**👥 Squad**\n")
    assert '**📈 Against their usual**\n**Ming** ▲ 38% headshots, usually 24%\n' in text
    assert '**riot-red1**' in text and text.count(' · ') > 10 and 'Tracker.gg' in str(
        said['view'].to_components())
    whole = whole.send.await_args.kwargs
    assert whole['files'][0].filename == 'match-1.jpg' and len(whole['files']) > 1
    assert shown(whole['view']) == "🏆 **Victory 13-0** on Testmap"
    (posted, *_), _ = recap_posts.replay_posts.follow.await_args
    assert len(posted) == 2         # the rounds follow where there is a recap


@pytest.mark.parametrize('error, settled', [
    (refusal(), True), (aiohttp.ServerDisconnectedError(), False),
    (discord.DiscordServerError(MagicMock(status=503), 'down'), False)],
    ids=['not allowed', 'disconnected', 'Discord is down'])
async def test_a_recap_nobody_can_see_is_followed_by_nothing(post, error, settled):
    """Asking again only helps when the channel would take it."""
    channel = make_channel(1, 'one')
    channel.send.side_effect = error
    assert await post(channel) is settled
    rank_ups.follow_up.assert_not_awaited()
    recap_posts.replay_posts.follow.assert_not_awaited()


async def test_a_recap_that_cannot_be_made_is_worth_another_try(post):
    match_recap.build.side_effect = RuntimeError('no')
    assert await post(make_channel(1, 'one')) is False

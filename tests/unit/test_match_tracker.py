"""How finished matches are noticed: who is asked about, how often, and what a
new match sets off."""

import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest
from freezegun import freeze_time

import channel_game
import match_tracker
from context_manager import ContextManager
from match_tracker import MatchTracker

NOW = datetime(2026, 3, 1, 20, tzinfo=timezone.utc)


def member(user_id):
    it = MagicMock(spec=discord.Member, id=user_id, bot=False, activities=[])
    it.display_name = f'Player{user_id}'
    return it


@pytest.fixture
def world(monkeypatch):
    """One server with channels 1 to 3, and members 1 to 3 with an account each.
    ``history`` is what Henrik says about each account, newest match first."""
    it = SimpleNamespace(members={i: member(i) for i in (1, 2, 3)}, history={}, playing=set(),
                         games=dict.fromkeys((1, 2, 3), 'VALORANT'))
    it.contexts = ContextManager()
    it.db = MagicMock()
    it.db.get_all_stack_states.return_value = {}
    it.client = MagicMock()
    account = {i: {'username': f'riot{i}', 'tag': 'X', 'puuid': f'p{i}'} for i in it.members}
    it.client.get_all_linked_accounts.side_effect = lambda i: [account[i]] if i in account else []
    it.client.get_linked_account.side_effect = account.get
    it.client.is_playing_valorant.side_effect = lambda user: user.id in it.playing

    async def ask(username, tag, puuid=None, force_refresh=False):
        assert force_refresh        # a saved answer would only be a late one
        answer = it.history.get(int(puuid[1:]), [])
        if isinstance(answer, Exception):
            raise answer
        return answer
    it.asked = it.client.get_recent_competitive_updates = AsyncMock(side_effect=ask)
    it.client.get_match_details = AsyncMock(
        side_effect=lambda match_id: {'metadata': {'matchid': match_id, 'game_length': 2400}})
    it.played = [1, 2]
    monkeypatch.setattr(match_tracker, 'valorant_client', it.client)
    monkeypatch.setattr(match_tracker, 'context_manager', it.contexts)
    monkeypatch.setattr(channel_game, 'context_manager', it.contexts)
    monkeypatch.setattr(channel_game, 'database_manager', SimpleNamespace(
        get_all_channel_settings=lambda: [{'channel_id': i, 'game_name': game}
                                          for i, game in it.games.items()]))
    monkeypatch.setattr(match_tracker, 'database_manager', it.db)
    monkeypatch.setattr(match_tracker, 'members_in', lambda guild, match: [
        {'member': it.members[i], 'account': account[i], 'player_data': {}} for i in it.played])
    it.guild = MagicMock(spec=discord.Guild, id=9)
    it.guild.name = 'Guild'
    it.guild.text_channels = [SimpleNamespace(id=i, name='chat') for i in (1, 2, 3)]
    it.guild.get_channel.side_effect = {c.id: c for c in it.guild.text_channels}.get
    it.guild.get_member.side_effect = it.members.get
    it.tracker = MatchTracker(MagicMock(guilds=[it.guild], **{
        'get_guild.side_effect': {9: it.guild}.get}))
    it.tracker.posts.post = AsyncMock(return_value=True)

    def queue(channel_id, *ids, hours_ago=0):
        context = it.contexts.get_context(channel_id)
        context.bot_soloq_user_set = {it.members[i] for i in ids}
        context.last_active = {i: time.time() - hours_ago * 3600 for i in ids}
        return context
    it.queue = queue
    return it


def finished(match_id, minutes_ago=40):
    return {'match_id': match_id, 'rr_change': 10,
            'started_at': datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)}


def asked(world):
    """Whom Henrik was asked about since the last time."""
    ids = sorted(int(call.kwargs['puuid'][1:]) for call in world.asked.await_args_list)
    world.asked.reset_mock()
    return ids


# --- who is asked about -------------------------------------------------------

async def test_only_queued_members_with_an_account_are_asked_about_once(world):
    world.members[4] = member(4)                    # never linked one
    world.queue(1, 1, 4)
    world.queue(2, 1, 2)
    world.queue(77, 3)                              # in another server
    await world.tracker._check_all_servers()
    assert asked(world) == [1, 2]
    assert set(world.contexts.contexts) == {1, 2, 77}       # and no queue was made up


async def test_a_queue_for_something_else_is_left_alone(world):
    """Nobody at the gym is asked about, and it is never "in progress", even when
    they have the game open or its people just played a match."""
    world.games = {1: 'VALORANT', 2: 'GYM'}
    world.queue(1, 1)
    world.queue(2, 1, 2, 3)
    world.queue(3, 3)                               # nobody said what this one is for
    world.playing.update((2, 3))
    world.history = {1: [finished('m1')]}
    await world.tracker._check_all_servers()
    assert asked(world) == [1] and world.tracker._current_check_interval() == 60
    # The match is news all the same, and so is who was in it.
    (_, _, squad), _ = world.tracker.posts.post.await_args
    assert [dm['member'].id for dm in squad] == [1, 2]
    assert not world.tracker.stack_has_played       # one of the two isn't in queue 1
    world.queue(1, 1, 2)
    world.history = {1: [finished('m2')]}
    await world.tracker._check_all_servers()
    assert world.tracker.stack_has_played == {1: True}


async def test_a_match_is_news_in_every_server_that_queued_for_it(world):
    other = MagicMock(spec=discord.Guild, id=8, text_channels=[SimpleNamespace(id=4, name='valorant')])
    other.name = 'Other'
    other.get_channel.side_effect = {4: other.text_channels[0]}.get
    other.get_member.side_effect = world.members.get
    world.tracker.bot.guilds.append(other)
    world.queue(1, 1, 2)
    world.queue(4, 1, 2)
    world.history = {1: [finished('m1')], 2: [finished('m1')]}
    for _ in range(2):
        await world.tracker._check_all_servers()
    assert [call.args[0].id for call in world.tracker.posts.post.await_args_list] == [9, 8]


async def test_the_game_is_seen_whatever_the_queue_holds(world):
    """A reaction comes with a copy of the member that never changes again."""
    context = world.queue(1, 1)
    context.bot_soloq_user_set = {member(1)}
    world.client.is_playing_valorant.side_effect = lambda user: user is world.members[1]
    assert world.tracker.is_stack_in_progress(1, context.users)
    await world.tracker._check_all_servers()
    assert world.tracker._current_check_interval() == 30


async def test_someone_playing_doubles_the_pace(world):
    world.queue(1, 1)
    await world.tracker._check_all_servers()
    assert world.tracker._current_check_interval() == 60
    world.playing.add(1)
    await world.tracker._check_all_servers()
    assert world.tracker._current_check_interval() == 30
    world.playing.clear()
    await world.tracker._check_all_servers()
    assert world.tracker._current_check_interval() == 60


async def check_for(world, clock, minutes):
    """How often each queued player is asked about over this long."""
    counts = {1: 0, 2: 0, 3: 0}
    for _ in range(minutes):
        await world.tracker._check_all_servers()
        for i in asked(world):
            counts[i] += 1
        clock.tick(timedelta(minutes=1))
    return counts


async def test_a_queue_left_open_is_asked_about_less(world):
    with freeze_time(NOW) as clock:
        world.queue(1, 1, hours_ago=1)
        world.queue(2, 2, hours_ago=5)
        assert await check_for(world, clock, 60) == {1: 60, 2: 12, 3: 0}
        # By now nobody has touched the first one for two hours either.
        clock.tick(timedelta(minutes=5))
        assert await check_for(world, clock, 60) == {1: 12, 2: 12, 3: 0}


@pytest.mark.parametrize('sign', ['a click', 'the game', 'a match'])
async def test_any_sign_of_life_wakes_a_queue_up(world, sign):
    with freeze_time(NOW) as clock:
        context = world.queue(1, 1, 2, hours_ago=30)
        assert (await check_for(world, clock, 11))[1] == 3
        if sign == 'a click':
            context.touch(world.members[2])
        elif sign == 'the game':        # then closed again, before the match shows up
            world.playing.add(2)
            await world.tracker._check_all_servers()
            world.playing.clear()
        else:                           # with presence hidden, a match is the first sign
            world.history[1] = [finished('m1')]
            while not world.tracker.posts.post.await_count:
                await world.tracker._check_all_servers()
                clock.tick(timedelta(minutes=1))
        asked(world)
        assert (await check_for(world, clock, 30))[1] == 30


# --- a new match ----------------------------------------------------------------

async def test_a_match_of_two_is_posted_once(world):
    world.queue(1, 1, 2)
    world.history = {1: [finished('m1')], 2: [finished('m1')]}
    for _ in range(3):
        await world.tracker._check_all_servers()
    world.client.get_match_details.assert_awaited_once_with('m1')
    (guild, match, squad), options = world.tracker.posts.post.await_args
    assert world.tracker.posts.post.await_count == 1
    assert (match['metadata']['matchid'], len(squad), options) == ('m1', 2, {})
    assert world.client.record_match_stats_for_players.call_args.args[1] == ['p1', 'p2']
    assert world.tracker.tracked_members == {(9, 1): 'm1', (9, 2): 'm1'}
    assert world.tracker.is_stack_in_progress(1, {world.members[1]})
    world.history[1] = [finished('m2')]
    await world.tracker._check_all_servers()
    assert world.tracker.posts.post.await_count == 2


async def test_a_match_alone_is_kept_but_not_posted(world):
    world.queue(1, 1, 2)
    world.played = [1]
    world.history = {1: [finished('m1')]}
    await world.tracker._check_all_servers()
    world.client.record_match_stats_for_players.assert_called_once()
    world.tracker.posts.post.assert_not_awaited()


async def test_old_matches_are_not_even_looked_up(world):
    world.queue(1, 1)
    world.history = {1: [finished('m1', minutes_ago=180)]}
    await world.tracker._check_all_servers()
    world.client.get_match_details.assert_not_awaited()
    assert world.tracker.tracked_members == {(9, 1): 'm1'}


async def test_one_failing_answer_does_not_cost_the_others(world):
    world.queue(1, 1, 2)
    world.history = {1: RuntimeError('down'), 2: [finished('m1')]}
    await world.tracker._check_all_servers()
    world.tracker.posts.post.assert_awaited_once()


@pytest.mark.parametrize('answer', [None, {'metadata': {'matchid': 'm1', 'game_length': 0}}],
                         ids=['no answer', 'not over'])
async def test_a_match_that_cannot_be_read_yet_is_tried_again(world, answer):
    """It used to count as seen, so its recap never came."""
    world.queue(1, 1, 2)
    world.history = {1: [finished('m1')], 2: [finished('m1')]}
    ready = world.client.get_match_details.side_effect
    world.client.get_match_details.side_effect = lambda match_id: answer
    await world.tracker._check_all_servers()
    assert world.client.get_match_details.await_count == 1      # once a check, not once a player
    world.tracker.posts.post.assert_not_awaited()
    world.client.get_match_details.side_effect = ready
    await world.tracker._check_all_servers()
    world.tracker.posts.post.assert_awaited_once()


async def test_a_recap_that_was_not_posted_is_tried_again(world):
    """It used to count as handled, so Discord being down for a moment cost it."""
    world.queue(1, 1, 2)
    world.history = {1: [finished('m1')], 2: [finished('m1')]}
    world.tracker.posts.post.return_value = False
    for _ in range(2):
        await world.tracker._check_all_servers()
    assert world.tracker.posts.post.await_count == 2            # once a check, not once a player
    world.db.save_posted_recap.assert_not_called()
    world.tracker.posts.post.return_value = True
    for _ in range(2):
        await world.tracker._check_all_servers()
    assert world.tracker.posts.post.await_count == 3
    world.db.save_posted_recap.assert_called_once_with(9, 'm1')


async def test_a_match_is_not_posted_again_after_a_restart(world):
    """Somebody whose history has it only now, or who joins the queue only now."""
    world.db.get_posted_recaps.return_value = {9: {'m1': datetime.now(timezone.utc)}}
    world.tracker._load_state_from_database()
    world.queue(1, 3)
    world.history = {3: [finished('m1')]}
    await world.tracker._check_all_servers()
    world.tracker.posts.post.assert_not_awaited()
    world.history = {3: [finished('m2')]}
    await world.tracker._check_all_servers()
    world.tracker.posts.post.assert_awaited_once()


async def test_what_was_posted_is_only_remembered_for_a_while(world):
    with freeze_time(NOW) as clock:
        world.queue(1, 1, 2)
        world.history = {1: [finished('m1')]}
        await world.tracker._check_all_servers()
        assert list(world.tracker.recent_matches[9]) == ['m1']
        clock.tick(timedelta(hours=3))
        await world.tracker._check_all_servers()
        assert world.tracker.recent_matches[9] == {}


# --- what is kept across restarts -------------------------------------------------

def test_only_a_change_is_written(world):
    tracker = world.tracker
    tracker._save_state_to_database()
    assert not world.db.method_calls
    tracker.tracked_members.update({(9, 1): 'm1', (9, 99): 'm1', (8, 1): 'm1'})   # who left
    tracker.stack_has_played[1] = True
    tracker._state_dirty = True
    for _ in range(2):
        tracker._save_state_to_database()
    world.db.save_match_tracker_state.assert_called_once_with(1, 9, {'last_match_id': 'm1'})
    world.db.save_stack_state.assert_called_once()
    tracker._save_state_to_database(force=True)
    assert world.db.save_stack_state.call_count == 2


def test_old_state_is_cleaned_up_once_a_day(world):
    with freeze_time(NOW) as clock:
        for hours, times in ((0, 1), (1, 1), (24, 2)):
            clock.tick(timedelta(hours=hours))
            world.tracker._save_state_to_database(force=True)
            assert world.db.cleanup_old_tracker_state.call_count == times


def test_state_from_before_the_last_update_is_read(world):
    world.db.get_all_tracked_users.return_value = {
        1: {'last_checked': '2026-01-01T00:00:00+00:00', 'last_match_id': 'm1'}, 2: {}}
    world.tracker._load_state_from_database()
    assert world.tracker.tracked_members == {(9, 1): 'm1', (9, 2): None}

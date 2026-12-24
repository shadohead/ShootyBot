"""The bot, end to end: real discord.py client, real cogs, real SQLite, fake Discord."""

import asyncio
import contextlib
import re
import sys
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import discord
import pytest
import pytz
from discord.ext import tasks

import bot as bot_module
import channel_game
import context_manager as cm_module
import data_manager as dm_module
import handlers.reaction_handler as reaction_handler
import match_recap
import recap_posts
from database import DatabaseManager
from handlers.schedule import SCHEDULE_TIMEZONE
from match_tracker import MatchTracker
from match_view import MatchCard
from valorant_client import valorant_client
from tests.evenings import Person, match, session
from tests.replays import FakeWorker, raw_match, tiny_video
from tests.e2e.fake_discord import BOT, CHANNEL, FITNESS, GUILD, ROLE, VOICE, FakeDiscord, text_of, walk

MING, ALEX, SAM, JO, KIT, LEE = 1, 2, 3, 4, 5, 6
EMOJIS = ['👍', '5️⃣', '🔄', '📣']
US = [Person(MING, 'Ming', 'red0'), Person(ALEX, 'Alex', 'red1')]
PEOPLE = {MING: 'Ming', ALEX: 'Alex_', SAM: 'Sam', JO: 'Jo', KIT: 'Kit', LEE: 'Lee'}


@pytest.fixture
async def server():
    fake = await FakeDiscord(PEOPLE).start()
    yield fake
    await fake.stop()
    assert fake.rejections == []


def stop_loops(client):
    """A real exit takes the background loops with it; here the process lives on."""
    for owner in (client, *client.cogs.values()):
        for name in dir(type(owner)):
            if isinstance(getattr(type(owner), name, None), tasks.Loop):
                getattr(owner, name).cancel()


@pytest.fixture
def launch(server, tmp_path, monkeypatch):
    """Start the bot against the fake. Leaving the block is a process exit;
    launching again with the same database is a restart."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(discord.http.Route, 'BASE', f'http://127.0.0.1:{server.port}/api/v10')
    monkeypatch.setattr(discord.webhook.async_.Route, 'BASE', f'http://127.0.0.1:{server.port}/api/v10')
    monkeypatch.setattr(discord.gateway.DiscordWebSocket, 'DEFAULT_GATEWAY',
                        discord.gateway.yarl.URL(f'ws://127.0.0.1:{server.port}/gateway/'))
    monkeypatch.setattr(bot_module.ShootyBot, 'start_match_tracker', AsyncMock())
    monkeypatch.setattr(bot_module.chart_runtime, 'render', AsyncMock())
    monkeypatch.setattr('config.TRENDS_SYNC_INTERVAL_HOURS', 0)

    def everywhere(name, value):
        """Every module of the bot shares one of these. The bot goes on using the
        first ``reaction_handler`` when it loads that afresh as an extension."""
        for module in {*sys.modules.values(), reaction_handler}:
            if isinstance(vars(module).get(name), type(value)):
                monkeypatch.setattr(module, name, value)

    @contextlib.asynccontextmanager
    async def run():
        db = DatabaseManager(str(tmp_path / 'e2e.db'))
        everywhere('database_manager', db)
        contexts, data = cm_module.ContextManager(), dm_module.DataManager()
        # Extensions are executed afresh when the bot loads them, so they pick
        # these up from the modules that own them.
        everywhere('context_manager', contexts)
        everywhere('data_manager', data)
        everywhere('channel_games', channel_game.ChannelGames())
        settings = db.get_channel_settings(CHANNEL)
        if not settings:
            db.save_channel_settings(CHANNEL, role_code=f'<@&{ROLE}>')
        client = bot_module.ShootyBot()
        client._connection.guild_ready_timeout = 0.05  # no more guilds are coming
        async with client:
            task = asyncio.create_task(client.start('token'))
            try:
                for _ in range(200):
                    if client._party_state_ready is not None and client._party_state_ready.is_set():
                        break
                    if task.done():
                        task.result()
                    await asyncio.sleep(0.02)
                else:
                    raise AssertionError("the bot never became ready")
                client.contexts, client.db = contexts, db
                yield client
            finally:
                await client.close()
                stop_loops(client)
                with contextlib.suppress(asyncio.CancelledError):
                    await task
    ours = {name: module for name, module in sys.modules.items() if name.startswith(('commands', 'handlers'))}
    yield run
    # Loading and unloading extensions swaps these modules out; other tests
    # hold on to the originals.
    for name in [n for n in sys.modules if n.startswith(('commands', 'handlers'))]:
        del sys.modules[name]
    sys.modules.update(ours)
    for name, module in ours.items():
        package, _, child = name.rpartition('.')
        if package:
            setattr(sys.modules[package], child, module)


def lines(message):
    """The queue's text without the invisible mark, role and blank line."""
    return text_of(message).replace('\u200e', '').split('\n')


def picked(message, custom_id):
    """What a select shows as chosen."""
    select, = (c for c in walk(message['components']) if custom_id in (c.get('custom_id') or ''))
    return next((o['value'] for o in select['options'] if o.get('default')), None)


def last_active(panel, name):
    """When the settings panel says ``name`` last touched the queue."""
    return int(re.search(rf'^{name}\S* - <t:(\d+):R>$', text_of(panel), re.M).group(1))


async def open_queue(server, uid=MING):
    state = await server.slash(uid, 'st')
    await server.until(lambda: state['followups'], "the queue was posted")
    queue = state['followups'][0]
    return queue


async def settled(client):
    """Let anything still holding the queue finish."""
    context = client.contexts.get_context(CHANNEL)
    async with reaction_handler.party_lock(context):
        pass
    await asyncio.sleep(0.05)


async def react(server, uid, queue, emoji, shows):
    """React, and wait until the queue has a line that says so."""
    await server.react(uid, queue, emoji)
    await server.until(lambda: shows in lines(queue), f"{emoji} by {PEOPLE[uid]}")


async def open_panel(server, uid=MING):
    panel = (await server.slash(uid, 'stsettings'))['original']
    assert panel['flags'] & 64
    return panel


async def test_the_queue_is_a_plain_message(server, launch):
    async with launch():
        before = len(server.requests)
        queue = await open_queue(server)
        await server.until(lambda: server.emojis(queue) == EMOJIS, "the reactions")
        # Deferral, one finished post that is never edited, and a reaction each.
        assert server.count(before) == {'POST': 2, 'PUT': 4}
        assert not queue['flags'] and not queue['embeds'] and server.pings[-1] == {ROLE}
        role, blank, count, name = lines(queue)
        assert (role, blank, count) == (f'<@&{ROLE}>', '', '**1/5**')
        assert name == 'ming' and not queue['components']


async def test_reactions_run_the_queue(server, launch):
    async with launch() as client:
        queue = await open_queue(server)
        await server.until(lambda: server.emojis(queue) == EMOJIS, "the reactions")
        await settled(client)
        before = len(server.requests)
        await react(server, ALEX, queue, '👍', '**2/5**')
        assert lines(queue)[-1] == 'alex\\_, ming'
        await settled(client)
        assert server.count(before) == {'PATCH': 1}              # nothing is looked up first
        await react(server, SAM, queue, '5️⃣', '**2**(3)**/5**')
        assert lines(queue)[-1] == 'alex\\_, ming, *sam*'
        await server.join_voice(ALEX)
        await server.until(lambda: '**alex\\_**, ming' in text_of(queue), "bold in voice")
        await server.react(JO, queue, '📣')
        await server.until(lambda: server.pings[-1] == {MING, ALEX, SAM}, "📣 mentions the party")
        await server.react(ALEX, queue, '👍', added=False)
        await server.until(lambda: 'alex' not in text_of(queue), "taking it off leaves")
        await settled(client)
        assert client.db.get_party_state(CHANNEL)['soloq'] == [MING]
        session = client.contexts.get_context(CHANNEL).current_session_id
        assert set(client.db.get_session(session)['participants']) >= {ALEX, SAM}


@pytest.mark.parametrize('how', ['started it', 'posted again', 'restarted'])
async def test_switching_works_without_a_tap_on_this_post(server, launch, how):
    """Whoever started a queue is in it without a 👍, and so is everyone after 🔄.
    Their 5️⃣ used to do nothing, and taking it off again left them in."""
    async with launch() as client:
        queue = await open_queue(server)
        await server.until(lambda: server.emojis(queue) == EMOJIS, "the reactions")
        who, others = MING, ''
        if how != 'started it':
            await react(server, ALEX, queue, '👍', '**2/5**')
            await server.react(ALEX, queue, '🔄')
            await server.until(lambda: len(server.visible()) == 2, "posted again")
            queue = server.visible()[-1]
            await server.until(lambda: server.emojis(queue) == EMOJIS, "the reactions move along")
            await settled(client)
            who, others = ALEX, ', ming'
        if how != 'restarted':
            name = {MING: 'ming', ALEX: 'alex\\_'}[who]
            await react(server, who, queue, '5️⃣', f'*{name}*{others}')
            await server.react(who, queue, '5️⃣', added=False)
            await server.until(lambda: name not in text_of(queue), "taking it off leaves")
            # A 👍 of their own still counts for more.
            await react(server, who, queue, '👍', f'{name}{others}')
            await server.react(who, queue, '5️⃣')
            await settled(client)
            assert lines(queue)[-1] == f'{name}{others}'
    if how == 'restarted':
        server.reactors[(queue['id'], '5️⃣')].append(ALEX)
        async with launch():
            await server.until(lambda: '*alex\\_*, ming' in lines(queue), "caught up on it")


async def test_the_status_counts_everyone_once_and_only_in_open_queues(server, launch):
    """It said 17 when 7 people were queued: some in two queues, some in one nobody
    had used for days, and some in one whose post was gone."""
    async with launch() as client:
        queue = await open_queue(server)
        await react(server, ALEX, queue, '👍', '**2/5**')
        await server.until(lambda: server.presences[-1] == '2 queued | /shooty', "both")
        guild, gym = client.get_guild(GUILD), client.contexts.get_context(FITNESS)
        gym.current_st_message_id = 5
        gym.bot_soloq_user_set = {guild.get_member(uid) for uid in (ALEX, SAM, JO)}
        for hours_ago, comes, says in ((1, True, '5 queued'), (30, False, '2 queued')):
            gym.last_active = dict.fromkeys((ALEX, SAM, JO), int(time.time()) - hours_ago * 3600)
            await server.react(KIT, queue, '👍', added=comes)
            await server.until(lambda: server.presences[-1] == f'{says} | /shooty', says)


async def test_a_queue_whose_post_is_deleted_is_not_open_but_not_ended(server, launch):
    async with launch() as client:
        queue = await open_queue(server)
        await server.until(lambda: server.presences[-1] == '1 queued | /shooty', "Ming")
        await settled(client)
        await server.delete(queue)
        await server.until(lambda: server.presences[-1].startswith('/shooty | v'), "nobody")
        before = len(server.requests)
        await server.join_voice(MING)
        await server.typed(MING, '$sts')
        await server.until(lambda: server.visible() and '**ming**' in text_of(server.visible()[-1]),
                           "still in it")
        assert server.count(before) == {'POST': 1}          # no edit of a post that is gone
    async with launch() as client:
        await settled(client)
        assert server.presences[-1].startswith('/shooty | v')
        context = client.contexts.get_context(CHANNEL)
        assert {user.id for user in context.users} == {MING} and context.current_session_id
        await open_queue(server, ALEX)
        await server.until(lambda: server.presences[-1] == '1 queued | /shooty', "a new one")


async def test_undoing_keeps_whoever_joined_since(server, launch):
    """It used to put back the old queue, and dropped everyone in the new one."""
    async with launch() as client:
        queue = await open_queue(server)
        await react(server, ALEX, queue, '👍', '**2/5**')
        await server.typed(ALEX, '$stplus 1')
        await server.until(lambda: '**3/5**' in lines(queue), "a guest")
        await settled(client)
        panel = await open_panel(server)
        await server.click(MING, panel, 'b:clear')
        await server.until(lambda: 'sadge' in text_of(queue), "empty")
        await react(server, SAM, queue, '👍', '**1/5**')
        await react(server, MING, queue, '5️⃣', '*ming*, sam')
        await server.click(MING, panel, 'b:restore')
        await server.until(lambda: 'alex\\_+1, *ming*, sam' in lines(queue), "everyone")
        assert '**3**(4)**/5**' in lines(queue)
        await settled(client)


async def test_a_clear_can_be_undone_after_a_restart(server, launch):
    async with launch() as client:
        queue = await open_queue(server)
        await react(server, ALEX, queue, '5️⃣', '*alex\\_*, ming')
        await server.typed(ALEX, '$stplus 1')
        await server.until(lambda: '*alex\\_+1*, ming' in lines(queue), "a guest")
        await settled(client)
        panel = await open_panel(server)
        await server.click(MING, panel, 'b:clear')
        await server.until(lambda: 'sadge' in text_of(queue), "empty")
        await settled(client)
    async with launch() as client:
        await server.click(MING, panel, 'b:restore')
        await server.until(lambda: '*alex\\_+1*, ming' in lines(queue), "everyone")
        await settled(client)


async def test_a_running_game_is_seen_after_joining_with_a_tap(server, launch):
    """Whoever a reaction comes with never hears of a game again."""
    async with launch() as client:
        queue = await open_queue(server)
        await react(server, ALEX, queue, '👍', '**2/5**')
        client.match_tracker = MatchTracker(client)
        assert client.count_active_sessions() == 0
        await server.plays(ALEX, 'VALORANT')
        await server.until(lambda: client.count_active_sessions() == 1, "they are playing")
        client.match_tracker = None


async def test_people_reacting_at_once_share_an_edit(server, launch):
    async with launch() as client:
        queue = await open_queue(server)
        await server.until(lambda: server.emojis(queue) == EMOJIS, "the reactions")
        await settled(client)
        before, server.edit_delay = len(server.requests), 0.3
        for uid in (ALEX, SAM, JO):
            await server.react(uid, queue, '👍')
        await server.until(lambda: '**4/5**' in lines(queue), "everyone")
        await asyncio.sleep(0.5)
        assert server.count(before) == {'PATCH': 2}
        assert client.db.get_party_state(CHANNEL)['soloq'] == [MING, ALEX, SAM, JO]


async def test_someone_who_left_again_still_counts_when_it_ends(server, launch):
    """Even if the queue is still being redrawn at that moment."""
    async with launch() as client:
        client.contexts.get_context(CHANNEL).party_max_size = 2
        queue = await open_queue(server)
        await settled(client)
        context = client.contexts.get_context(CHANNEL)
        session, server.edit_delay = context.current_session_id, 0.4
        await server.react(ALEX, queue, '👍')
        await server.react(ALEX, queue, '👍', added=False)
        await server.typed(MING, '$stend')
        await server.until(lambda: context.current_session_id is None, "the end")
        await settled(client)
        ended = client.db.get_session(session)
        assert set(ended['participants']) == {MING, ALEX} and ended['was_full']


async def test_a_queue_works_without_the_right_to_react(server, launch):
    async with launch():
        server.fail_next.append(('PUT', 403))
        queue = await open_queue(server)
        await react(server, ALEX, queue, '👍', '**2/5**')
        assert BOT not in server.reactors[(queue['id'], '👍')]


async def test_last_active_follows_each_person(server, launch):
    async with launch() as client:
        queue = await open_queue(server)
        await react(server, ALEX, queue, '👍', '**2/5**')
        await settled(client)
        long_ago = int(time.time()) - 7200
        client.contexts.get_context(CHANNEL).last_active = {MING: long_ago, ALEX: long_ago}
        await server.react(ALEX, queue, '👍', added=False)
        await react(server, ALEX, queue, '5️⃣', '*alex\\_*, ming')   # one line, no times
        panel = await open_panel(server, SAM)             # looking changes nothing
        assert last_active(panel, 'Ming') == long_ago            # untouched, so stale
        assert last_active(panel, 'Alex') > time.time() - 10
        await server.react(MING, queue, '📣')
        await server.until(lambda: server.pings[-1] == {MING, ALEX}, "the ping")
        await settled(client)
        assert last_active(await open_panel(server), 'Ming') > time.time() - 10


@pytest.mark.parametrize('may_manage', [True, False])
async def test_repost_moves_the_queue_and_its_reactions(server, launch, may_manage):
    async with launch() as client:
        server.may_manage = may_manage
        queue = await open_queue(server)
        await server.until(lambda: server.emojis(queue) == EMOJIS, "the reactions")
        await server.react(MING, queue, '🔄')
        await server.until(lambda: len(server.visible()) == 2, "posted again")
        again = server.visible()[-1]
        assert server.pings[-1] == set()
        await server.until(lambda: server.emojis(again) == EMOJIS, "the reactions move along")
        # What other people put there takes a right the bot may not have.
        await server.until(lambda: server.emojis(queue) == ([] if may_manage else ['🔄']), "the old ones go")
        await react(server, ALEX, again, '👍', '**2/5**')
        await server.react(SAM, queue, '👍')                     # the old post changes nothing
        await settled(client)
        assert '**2/5**' in lines(again) and '**1/5**' in lines(queue)


async def test_status_is_plain_text(server, launch):
    async with launch():
        queue = await open_queue(server)
        await server.typed(SAM, '$sts')
        await server.until(lambda: server.visible()[-1] is not queue, "the answer")
        status = server.visible()[-1]
        assert '**1/5**' in lines(status) and not status['components'] and server.pings[-1] == set()


async def test_settings_panel_changes_the_queue(server, launch):
    async with launch() as client:
        queue = await open_queue(server)
        await server.react(ALEX, queue, '👍')
        await server.until(lambda: 'alex' in text_of(queue), "joined")
        panel = await open_panel(server)
        await server.click(MING, panel, 's:guests', ['2'])
        await server.until(lambda: 'ming+2' in text_of(queue), "guests")
        await server.click(MING, panel, 's:size', ['10'])
        await server.until(lambda: '**4/10**' in lines(queue), "size")
        await server.click(MING, panel, 's:kick', [str(ALEX)])
        await server.until(lambda: 'alex' not in text_of(queue), "kick")
        await server.click(MING, panel, 'b:clear')
        await server.until(lambda: 'sadge/10' in text_of(queue), "clear")
        await server.click(MING, panel, 'b:restore')
        await server.until(lambda: 'ming+2' in text_of(queue), "undo")
        assert last_active(panel, 'Ming') > time.time() - 10
        await settled(client)


async def test_a_busy_queue_still_answers_in_time(server, launch):
    async with launch() as client:
        queue = await open_queue(server)
        await settled(client)
        server.edit_delay = 1.2
        await server.react(ALEX, queue, '👍')
        await asyncio.sleep(0.2)
        started = time.monotonic()
        state = await server.slash(MING, 'stsettings')
        assert time.monotonic() - started < 0.8 and state['responses'][0][0] == 5
        server.edit_delay = 0
        await server.until(lambda: state['followups'] or not server.edit_delay, "panel")
        await settled(client)


async def test_a_set_time_shows_and_survives_a_restart(server, launch):
    async with launch() as client:
        queue = await open_queue(server)
        panel = await open_panel(server)
        kind, modal = (await server.click(MING, panel, 'b:schedule'))['responses'][0]
        assert kind == 9
        await server.submit(MING, modal, ['30', ''], message=panel)
        await server.until(lambda: 'Shooty at <t:' in text_of(queue), "the queue shows the time")
        await settled(client)
        assert 1700 < client.db.get_party_state(CHANNEL)['scheduled_for'] - time.time() <= 1800
        # Make it come due while the bot is down.
        client.get_cog('ScheduledSessions').announce_scheduled.cancel()
        client.contexts.get_context(CHANNEL).scheduled_for = int(time.time()) - 5
    before = len(server.visible())
    async with launch() as client:
        await server.until(lambda: len(server.visible()) > before, "announced after the restart", 8)
        assert 'Shooty time now! - <t:' in text_of(server.visible()[-1]) and server.pings[-1] == {MING}
        await server.until(lambda: 'Shooty at' not in text_of(queue), "the time is gone")
        await settled(client)
        assert client.db.get_party_state(CHANNEL)['scheduled_for'] is None


async def test_a_queue_can_open_for_later(server, launch):
    async with launch() as client:
        choices = await server.autocomplete(MING, 'st', 'time', '')
        assert len(choices) > 5
        state = await server.slash(MING, 'st', time=choices[2]['value'])
        await server.until(lambda: state['followups'], "the timed queue")
        assert 'Shooty at <t:' in text_of(state['followups'][0]) and server.pings[-1] == {ROLE}
        await settled(client)
        bad = await server.slash(MING, 'st', time='whenever')
        assert bad['responses'][0][1]['flags'] & 64 and len(server.visible()) == 1


@pytest.mark.parametrize('typed, timed', [
    ('$st', False), ('$st anyone up for it?', False), ('$st {soon}', True), ('$shootytime {soon}', True)])
async def test_a_typed_queue(server, launch, typed, timed):
    async with launch() as client:
        soon = datetime.now(pytz.timezone(SCHEDULE_TIMEZONE)) + timedelta(hours=1)
        await server.typed(MING, typed.format(soon=f'{soon:%I:%M %p}'))
        await server.until(server.visible, "the queue")
        assert ('Shooty at <t:' in text_of(server.visible()[0])) == timed
        await settled(client)


@pytest.mark.parametrize('how', ['command', 'panel'])
async def test_ending_leaves_nothing_to_press(server, launch, how):
    async with launch() as client:
        queue = await open_queue(server)
        panel = await open_panel(server)
        await settled(client)
        client.contexts.get_context(CHANNEL).scheduled_for = int(time.time()) + 3600
        before = len(server.visible())
        if how == 'command':
            await server.typed(MING, '$stend')
            await server.until(lambda: 'Session ended' in text_of(server.visible()[-1]), "the end")
        else:
            await server.click(MING, panel, 'b:end')
            await server.until(lambda: 'Session ended' in text_of(panel), "the end")
        await server.until(lambda: 'sadge/5' in text_of(queue), "nobody is left in it")
        assert 'sadge/5' in text_of(queue) and 'Shooty at' not in text_of(queue)
        await server.until(lambda: not server.emojis(queue), "its reactions are gone")
        await server.react(ALEX, queue, '👍')                    # an ended queue stays ended
        await settled(client)
        assert client.contexts.get_context(CHANNEL).get_unique_user_count() == 0
        # Nothing was played, so there is nothing to tell the channel.
        assert len(server.visible()) == before + (how == 'command')
        if how == 'command':
            await server.click(MING, panel, 's:size', ['3'])
            await server.until(lambda: 'over' in text_of(panel), "the open panel says so")


async def test_a_session_from_before_a_restart_still_counts_and_ends(server, launch):
    """Nobody who joined after a restart was in the session, and /stend left it
    open in the history forever."""
    async with launch() as client:
        queue = await open_queue(server)
        await server.react(ALEX, queue, '👍')
        await server.until(lambda: 'alex' in text_of(queue), "joined")
        await settled(client)
    async with launch() as client:
        session = client.contexts.get_context(CHANNEL).current_session_id
        await server.react(SAM, queue, '👍')
        await server.until(lambda: 'sam' in text_of(queue), "joined after the restart")
        await settled(client)
        await server.typed(MING, '$stend')
        await server.until(lambda: client.db.get_session(session)['end_time'], "the end")
        assert set(client.db.get_session(session)['participants']) == {MING, ALEX, SAM}


async def test_failed_send_keeps_the_running_queue(server, launch):
    async with launch() as client:
        queue = await open_queue(server)
        await settled(client)
        session = client.contexts.get_context(CHANNEL).current_session_id
        server.fail_next.append(('POST', 403))
        with contextlib.suppress(asyncio.TimeoutError):
            await server.slash(ALEX, 'st', timeout=0.5)
        await settled(client)
        assert client.contexts.get_context(CHANNEL).current_session_id == session
        await server.react(SAM, queue, '👍')
        await server.until(lambda: '**2/5**' in lines(queue), "still live")


async def test_restart_catches_up_on_reactions(server, launch):
    async with launch() as client:
        queue = await open_queue(server)
        await server.react(ALEX, queue, '👍')
        await server.until(lambda: 'alex' in text_of(queue), "joined")
        await settled(client)
        times = dict(client.contexts.get_context(CHANNEL).last_active)
    server.reactors[(queue['id'], '👍')].append(SAM)              # while the bot was down
    async with launch() as client:
        assert '**3/5**' in lines(queue)
        now = client.contexts.get_context(CHANNEL).last_active
        assert (now[MING], now[ALEX]) == (times[MING], times[ALEX])
        await settled(client)
        assert server.reactors[(queue['id'], '👍')].count(BOT) == 1      # they were there already


async def test_a_queue_with_buttons_gets_reactions(server, launch):
    """Whoever joined with a button of version 3.1 or 3.2 stays in."""
    async with launch() as client:
        queue = await open_queue(server)
        await server.until(lambda: server.emojis(queue) == EMOJIS, "the reactions")
        await settled(client)
        context = client.contexts.get_context(CHANNEL)
        context.add_soloq_user(client.get_guild(GUILD).get_member(ALEX))
        client.contexts.save_context(CHANNEL)
    server.reactors.clear()
    queue['components'] = [{'type': 1, 'components': [
        {'type': 2, 'style': 2, 'custom_id': 'shooty:queue:join', 'emoji': {'name': '👍'}}]}]
    async with launch() as client:
        await server.until(lambda: server.emojis(queue) == EMOJIS, "the reactions")
        assert not queue['components'] and '**2/5**' in lines(queue)
        await react(server, SAM, queue, '👍', '**3/5**')
        await settled(client)


async def test_setup_panel_uses_native_pickers(server, launch):
    async with launch() as client:
        queue = await open_queue(server)
        await settled(client)
        panel = (await server.slash(MING, 'shootysetup'))['original']
        assert panel['flags'] & 64
        voice = {'id': str(VOICE), 'type': 2, 'name': 'Shooty Room', 'permissions': '0', 'position': 1}
        await server.click(MING, panel, 'setup:voice', [str(VOICE)], {'channels': {str(VOICE): voice}})
        await server.until(lambda: client.contexts.get_context(CHANNEL).voice_channel_id == VOICE, "voice set")
        await server.click(MING, panel, 'setup:size', ['3'])
        await server.until(lambda: '**1/3**' in lines(queue), "size reaches the queue")
        # Nobody has said what it is for, but its name does.
        assert 'Looks like VALORANT' in str(panel)
        await server.click(MING, panel, 'setup:plays', ['GYM'])
        await server.until(lambda: picked(panel, 'setup:plays') == 'GYM', "it is for the gym")
        assert not client.contexts.get_context(FITNESS).game_name
        await server.click(MING, panel, 'setup:plays', ['VALORANT'])
        await server.until(lambda: picked(panel, 'setup:plays') == 'VALORANT', "it is for Valorant")
        await server.click(MING, panel, 'setup:voice', [])
        await server.until(lambda: client.contexts.get_context(CHANNEL).voice_channel_id is None, "voice cleared")
        await settled(client)
        settings = client.db.get_party_state(CHANNEL) and client.contexts.get_context(CHANNEL)
        assert (settings.party_max_size, settings.game_name, settings.voice_channel_id) == (3, 'VALORANT', None)
    async with launch() as client:          # a voice channel taken away used to come back
        settings = client.contexts.get_context(CHANNEL)
        assert (settings.party_max_size, settings.game_name, settings.voice_channel_id) == (3, 'VALORANT', None)


async def test_typed_shortcuts(server, launch):
    async with launch() as client:
        await server.typed(MING, '$st')
        await server.until(lambda: server.visible() and '1/5' in text_of(server.visible()[-1]), "$st works")
        await settled(client)
        queue = server.visible()[-1]
        await server.typed(MING, '$stplus 2')
        await server.until(lambda: 'ming+2' in text_of(queue), "$stplus works")
        await server.typed(MING, '$shootykick Min')
        await server.until(lambda: 'sadge/5' in text_of(queue), "$shootykick matches the shown name")


@pytest.fixture
def videos(tmp_path, monkeypatch):
    """Where round videos are made and kept, with a stand-in for the drawing.
    ``videos.render`` makes them, ``videos.made`` lists the rounds asked for."""
    from replay_library import Library
    from replay_studio import studio

    class Videos:
        made = []
        library = Library(tmp_path / 'videos', cap=10 ** 9, free=0)

        @staticmethod
        def render(replay, story, cast):
            return tiny_video()
    Videos.made = []

    async def start(folder):
        def render(replay, story, cast):
            Videos.made.append(story.number)
            return Videos.render(replay, story, cast)
        return FakeWorker(folder, render)
    monkeypatch.setattr(studio, 'library', Videos.library)
    monkeypatch.setattr(studio, 'workers', 4)
    monkeypatch.setattr(studio, '_start', start)
    monkeypatch.setattr('replay_video.available', lambda: True)
    # Nothing counts as slow, however busy this computer is; tests of that set their own.
    monkeypatch.setattr(sys.modules['trend_view'], 'PATIENCE', 10)
    studio._memory.clear()
    sys.modules['replay_posts']._posting.clear()
    return Videos


@pytest.fixture
def played(launch, videos, monkeypatch):
    """The bot running with one saved three-round match that Ming and Alex_ played."""
    @contextlib.asynccontextmanager
    async def run():
        async with launch() as client:
            for uid, puuid in ((MING, 'red0'), (ALEX, 'red1')):
                dm_module.data_manager.get_user(uid).link_valorant_account(f'riot{uid}', 'NA1', puuid)
            match = raw_match(
                ('red', (5, 'red0', 'blue0'), (30, 'plant', 'red2')),
                ('blue', (4, 'red0', 'blue0'), (6, 'red1', 'blue1'), (20, 'blue2', 'red0'),
                 (21, 'red1', 'blue2'), (30, 'blue3', 'red1'), (40, 'blue3', 'red2'),
                 (50, 'blue4', 'red3'), (60, 'blue4', 'red4')),
                ('red',), match_id='match-1')
            valorant_client.record_match_stats_for_players(match, ['red0', 'red1'])
            yield client
    monkeypatch.setattr(valorant_client, 'sync_light_matches', AsyncMock(return_value=0))
    monkeypatch.setattr(valorant_client, 'get_match_details', AsyncMock(return_value=None))
    monkeypatch.setattr('position_geometry.geometry_cache.schedule_refresh', lambda: None)
    return run


def media(message):
    return str([c.get('items') for c in walk(message['components'])])


@pytest.fixture
def slow_video(videos, monkeypatch):
    """Videos take until ``release`` is set, and cards say so almost at once."""
    release = asyncio.Event()

    async def render(*_):
        await asyncio.wait_for(release.wait(), 10)
        return tiny_video()
    videos.render = staticmethod(render)
    monkeypatch.setattr(sys.modules['trend_view'], 'PATIENCE', 0.05)
    return release


async def open_card(server, client, number=2):
    """One round's card, opened with the menu that older messages have."""
    from replay_posts import AnyRoundSelect
    view = discord.ui.View(timeout=None)
    view.add_item(AnyRoundSelect('match-1'))
    post = server.messages[(await client.get_channel(CHANNEL).send('old', view=view)).id]
    state = await server.click(MING, post, 'replay-any', [str(number)])
    await server.until(lambda: server.visible()[-1] is not post and state['deleted'], "the card")
    card = server.visible()[-1]
    assert str(card['message_reference']['message_id']) == post['id']
    return card


async def test_a_card_plays_a_round_and_anyone_can_go_to_the_others(server, played, videos):
    async with played() as client:
        card = await open_card(server, client)
        assert 'Testmap, won 2-1' in text_of(card)
        assert 'Round 2, attack: Lost from 5v3' in text_of(card) and 'round-2.mp4' in media(card)
        posts = len(server.messages)
        await server.click(ALEX, card, 'rep:round', ['1'])
        await server.until(lambda: 'round-1.mp4' in media(card), "round 1")
        await server.click(SAM, card, 'go-nr')
        await server.until(lambda: 'round-2.mp4' in media(card), "round 2")
        await server.click(MING, card, 'go-nr')
        await server.until(lambda: 'no kill times' in text_of(card), "a round without events")
        assert 'Making the video' not in text_of(card)
        await server.click(MING, card, 'go-pr')
        await server.until(lambda: 'round-2.mp4' in media(card), "back to round 2")
        assert sorted(videos.made) == [1, 2]        # each was made once
        assert len(server.messages) == posts


async def test_a_card_opened_before_the_video_is_ready_turns_into_it(server, played, slow_video):
    async with played() as client:
        card = await open_card(server, client)
        assert 'Making the video' in text_of(card) and 'Lost from 5v3' in text_of(card)
        # Another round can be chosen meanwhile, and the first video doesn't cover it.
        await server.click(SAM, card, 'rep:round', ['1'])
        await server.until(lambda: 'Round 1' in text_of(card), "the new round")
        assert 'Making the video' in text_of(card)
        slow_video.set()
        await server.until(lambda: 'round-1.mp4' in media(card), "the video")
        await asyncio.sleep(.2)
        assert 'round-1.mp4' in media(card) and 'Making the video' not in text_of(card)


async def test_a_progress_note_never_covers_what_someone_else_opened(server, played, slow_video,
                                                                     monkeypatch):
    async with played() as client:
        card = await open_card(server, client)
        monkeypatch.setattr(sys.modules['trend_view'], 'PATIENCE', 0.4)
        await server.click(MING, card, 'rep:round', ['1'])
        await server.click(ALEX, card, 'rep:round', ['3'])
        await server.until(lambda: 'no kill times' in text_of(card), "round 3")
        await asyncio.sleep(.8)
        assert 'Round 3' in text_of(card) and 'Making the video' not in text_of(card)


async def test_a_video_that_fails_is_said_on_the_card(server, played, videos):
    videos.render = staticmethod(lambda *_: None)
    async with played() as client:
        card = await open_card(server, client)
        assert "video couldn't be made" in text_of(card) and 'Lost from 5v3' in text_of(card)


async def test_controls_posted_by_older_versions_still_work(server, played):
    """They held a moment of the round and whether the video was chosen."""
    from discord import ui
    async with played() as client:
        old = ui.LayoutView(timeout=None)
        old.add_item(ui.Container(
            ui.TextDisplay('Round 1'),
            ui.ActionRow(ui.Select(custom_id='shooty:rep:round:match-1:1:0:0', options=[
                discord.SelectOption(label='1', value='1'), discord.SelectOption(label='2', value='2')])),
            ui.ActionRow(ui.Button(custom_id='shooty:rep:go-pl:match-1:1:0:1', label='Play round'),
                         ui.Button(custom_id='shooty:rep:go-ns:match-1:1:3:0', label='Moment'),
                         ui.Button(custom_id='shooty:rep:go-nr:match-1:2:99:0', label='Round'))))
        for control, values, expected in (('rep:round', ['2'], 'round-2.mp4'),
                                          ('go-nr', None, 'round-2.mp4'),
                                          ('go-ns', None, 'round-1.mp4'),
                                          ('go-pl', None, 'round-1.mp4')):
            card = server.messages[(await client.get_channel(CHANNEL).send(view=old)).id]
            await server.click(MING, card, control, values)
            await server.until(lambda: expected in media(card), f"{control} to {expected}")


@pytest.fixture
def finish(monkeypatch):
    """Post the recap of the ``played`` match, as the tracker does when it ends."""
    async def run(client, match_id='match-1'):
        recap_goes_to(monkeypatch, client, match_id)
        guild = client.get_channel(CHANNEL).guild
        posts = recap_posts.RecapPosts(client)
        await posts.post(guild, {}, [{'member': guild.get_member(uid)} for uid in (MING, ALEX)])
        return posts
    return run


def recap_goes_to(monkeypatch, client, match_id):
    """Post from this bot's queues and settings, with a recap that is made already."""
    card = MatchCard([(b'the rounds', 'Won'), (b'the squad', 'Everyone')], None, [])
    monkeypatch.setattr(match_recap, 'build', AsyncMock(return_value=match_recap.Recap(
        match_id, 'We won', True, [], {}, [], {}, card=card)))


def is_recap(message):
    return text_of(message).startswith('We won')


async def test_a_recap_is_followed_by_the_rounds_worth_watching(server, played, slow_video, finish):
    async with played() as client:
        await finish(client)
        recap = server.visible()[-1]        # already there while the video is being made
        assert is_recap(recap) and 'match-2.jpg' in media(recap)
        slow_video.set()
        await server.until(lambda: server.visible()[-1] is not recap, "the rounds")
        post = server.visible()[-1]
        assert 'Rounds to watch: Testmap, won 2-1' in text_of(post)
        # Nobody died in round 3, so there is nothing of it to show.
        assert [line.split(':')[0] for line in text_of(post).split('\n')[1:3]] == [
            '🏅 **Round 1, attack', '🔍 **Round 2, attack']
        assert '🔍 **Round 2, attack: Lost from 5v3**' in text_of(post)
        assert 'round-1.mp4' in media(post) and 'round-2.mp4' in media(post)
        assert post['flags'] & 4096                                         # no notification
        assert str(post['message_reference']['message_id']) == recap['id']


async def test_a_recap_stays_alone_without_ffmpeg_or_a_replay(server, played, monkeypatch, finish):
    async with played() as client:
        await asyncio.gather(*(await finish(client, 'gone'))._background_tasks)
        monkeypatch.setattr('replay_video.available', lambda: False)
        await asyncio.gather(*(await finish(client))._background_tasks)
        assert not server.threads
        assert list(map(is_recap, server.visible())) == [True] * 2


def queues_led_to_matches(db, channel, evenings, hours, earlier=0):
    """Ming and Alex queued in a channel on that many evenings, and played together
    so long after it."""
    for k in range(evenings):
        start = datetime.now(timezone.utc) - timedelta(days=30 + 1.2 * k, hours=earlier)
        session(db, US, start, start + timedelta(hours=20), channel, f'{channel}-{k}')
        with db._get_connection() as conn:
            conn.execute("UPDATE session_participants SET joined_at = ? WHERE session_id = ? AND "
                         "discord_id = ?", (start.isoformat(), f'{channel}-{k}', ALEX))
        match(db, US, start + timedelta(hours=hours), name=f'after-{channel}-{k}')


@pytest.mark.parametrize('queued_for_it', [True, False])
async def test_the_gym_and_valorant_keep_out_of_each_others_way(server, launch, monkeypatch, queued_for_it):
    """In a server where no name and no setting says which channel is for what."""
    server.channel_name = 'gaming'
    monkeypatch.setattr(valorant_client, 'get_recent_competitive_updates', AsyncMock(
        return_value=[{'match_id': 'm1', 'started_at': datetime.now(timezone.utc) - timedelta(minutes=40)}]))
    played = raw_match(('red', (9, 'red0', 'blue0')))
    played['metadata']['game_length'] = 2400
    monkeypatch.setattr(valorant_client, 'get_match_details', AsyncMock(return_value=played))
    async with launch() as client:
        for person in US:
            client.db.create_or_update_user(person.id)
            client.db.link_valorant_account(person.id, person.name, 'NA1', person.puuid)
        queues_led_to_matches(client.db, CHANNEL, 12, hours=1)
        queues_led_to_matches(client.db, FITNESS, 12, hours=6, earlier=8)
    async with launch() as client:          # what an update finds when it first starts
        recap_goes_to(monkeypatch, client, None)
        guild = client.get_guild(GUILD)
        gym = client.contexts.get_context(FITNESS)
        gym.current_st_message_id = 5
        gym.last_active = dict.fromkeys((MING, ALEX), int(time.time()))
        gym.bot_soloq_user_set = {guild.get_member(MING), guild.get_member(ALEX)}
        if queued_for_it:
            await open_queue(server)
        tracker = client.match_tracker = MatchTracker(client)
        await server.plays(ALEX, 'VALORANT')
        await server.until(lambda: guild.get_member(ALEX).activities, "Alex_ plays")
        await tracker._check_all_servers()
        recaps = [path for method, path in server.requests if method == 'POST'
                  and path.endswith('/messages')]
        assert recaps == [f'/channels/{CHANNEL}/messages'] * queued_for_it
        asked = {call.args[0] for call in valorant_client.get_recent_competitive_updates.await_args_list}
        assert asked == ({'Ming'} if queued_for_it else set())
        assert client.count_active_sessions() == 0      # Ming isn't playing, and the gym can wait
        started = dm_module.data_manager.get_user(MING).total_sessions
        assert started == int(queued_for_it)
        if queued_for_it:
            context = client.contexts.get_context(CHANNEL)
            assert client.db.get_session(context.current_session_id)['game_name'] == 'VALORANT'
        client.match_tracker = None


@pytest.mark.parametrize('hours, kept_by', [
    (5, None), (3, 'time'), (5, 'a tap'), (5, 'the game'), (5, 'no match'), (5, 'the gym'),
    (5, 'a set time')])
async def test_a_queue_that_is_done_playing_is_emptied(server, launch, monkeypatch, hours, kept_by):
    """People stood in it all night and the next day. Nobody plays from it again."""
    async with launch() as client:
        queue = await open_queue(server)
        await react(server, ALEX, queue, '👍', '**2/5**')
        await settled(client)
        context = client.contexts.get_context(CHANNEL)
        session_id = context.current_session_id
        tracker = client.match_tracker = MatchTracker(client)
        if kept_by != 'no match':
            tracker.stack_last_activity[CHANNEL] = datetime.now(timezone.utc)
        later = time.time() + hours * 3600
        monkeypatch.setattr('match_tracker.time', SimpleNamespace(time=lambda: later))
        if kept_by == 'a tap':
            context.last_active[ALEX] = int(later) - 3600
        if kept_by == 'the game':
            await server.plays(ALEX, 'VALORANT')
            await server.until(lambda: client.get_guild(GUILD).get_member(ALEX).activities, "still playing")
        if kept_by == 'the gym':
            context.game_name = 'GYM'
            client.contexts.save_context(CHANNEL)
        if kept_by == 'a set time':
            context.scheduled_for = int(later) + 3600
        await tracker._empty_finished_queues()
        assert {user.id for user in context.users} == ({MING, ALEX} if kept_by else set())
        if not kept_by:
            assert 'sadge' in text_of(queue) and context.current_session_id == session_id
            await server.until(lambda: server.presences[-1].startswith('/shooty | v'), "nobody")
            panel = await open_panel(server)
            await server.click(MING, panel, 'b:restore')
            await server.until(lambda: '**2/5**' in lines(queue), "both are back")
            await settled(client)
        client.match_tracker = None


async def test_a_queue_that_is_done_playing_is_emptied_after_a_restart(server, launch, monkeypatch):
    async with launch() as client:
        queue = await open_queue(server)
        await react(server, ALEX, queue, '👍', '**2/5**')
        await settled(client)
        tracker = MatchTracker(client)
        tracker.stack_has_played[CHANNEL] = True
        tracker.stack_last_activity[CHANNEL] = datetime.now(timezone.utc)
        tracker._save_state_to_database(force=True)
    later = time.time() + 5 * 3600
    monkeypatch.setattr('match_tracker.time', SimpleNamespace(time=lambda: later))
    async with launch() as client:
        tracker = MatchTracker(client)
        tracker._load_state_from_database()
        assert '**2/5**' in lines(queue)
        await tracker._empty_finished_queues()
        await server.until(lambda: 'sadge' in text_of(queue), "empty")
        await settled(client)
    async with launch() as client:
        assert 'sadge' in text_of(queue)
        await server.click(MING, await open_panel(server), 'b:restore')
        await server.until(lambda: '**2/5**' in lines(queue), "both are back")
        await settled(client)


@pytest.mark.parametrize('may_answer', [True, False])
async def test_a_channel_that_could_be_for_valorant_is_asked_about_once(server, launch, monkeypatch,
                                                                       may_answer):
    server.channel_name = 'gaming'
    if not may_answer:
        monkeypatch.setattr(discord.Permissions, 'manage_channels', False)
    async with launch() as client:
        queues_led_to_matches(client.db, CHANNEL, 2, hours=1)
    async with launch() as client:
        state = await server.slash(MING, 'st')
        await server.until(lambda: len(state['followups']) == 1 + may_answer, "the queue")
        await settled(client)
        context = client.contexts.get_context(CHANNEL)
        assert client.db.get_session(context.current_session_id)['game_name'] is None
        if may_answer:
            question = state['followups'][1]
            assert question['flags'] & 64 and 'What do people queue for here?' in text_of(question)
            await server.click(MING, question, 'setup:plays', ['VALORANT'])
            await server.until(lambda: 'Channel setup' in text_of(question), "the rest of it")
            assert picked(question, 'setup:plays') == 'VALORANT' and context.game_name == 'VALORANT'
        again = await server.slash(MING, 'st')
        await server.until(lambda: again['followups'], "another queue")
        await settled(client)
        assert len(again['followups']) == 1
        game = client.db.get_session(context.current_session_id)['game_name']
        assert game == ('VALORANT' if may_answer else None)


@pytest.mark.parametrize('name, where', [('valorant', CHANNEL), ('gaming', None)])
async def test_an_old_fitness_queue_gets_no_match_recaps(server, launch, monkeypatch, name, where):
    """Queues outlive the evening they were for. One left open in #fitness must
    not collect every match its players finish from then on."""
    server.channel_name = name
    async with launch() as client:
        recap_goes_to(monkeypatch, client, None)
        guild = client.get_channel(CHANNEL).guild
        players = [guild.get_member(MING), guild.get_member(ALEX)]
        old = client.contexts.get_context(FITNESS)
        old.bot_soloq_user_set = set(players)
        old.last_active = {p.id: int(time.time()) - 3 * 86400 for p in players}

        await recap_posts.RecapPosts(client).post(guild, {}, [{'member': p} for p in players])
        posts = [path for method, path in server.requests if method == 'POST' and path.endswith('/messages')]
        assert [f'/channels/{where}/messages' in path for path in posts] == [True] * (where is not None)


async def test_an_unlinked_account_is_gone_at_once(server, played, monkeypatch):
    """It used to stay until the next restart."""
    monkeypatch.setattr(valorant_client, 'get_mmr', AsyncMock(return_value=None))
    async with played() as client:
        assert valorant_client.get_linked_account(ALEX)
        state = await server.slash(ALEX, 'shooty')
        await server.until(lambda: state['followups'], "the menu")
        card = state['followups'][0]
        await server.click(ALEX, card, 'menu:to', ['accounts'])
        await server.until(lambda: 'account:remove' in str(card), "the accounts")
        await server.click(ALEX, card, 'account:remove')
        await server.until(lambda: 'Removed **' in text_of(card), "the answer")
        assert not client.db.get_user(ALEX)['valorant_accounts']
        assert valorant_client.get_linked_account(ALEX) is None
        assert valorant_client.get_all_linked_accounts(ALEX) == []

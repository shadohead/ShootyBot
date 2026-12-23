"""The bot, end to end: real discord.py client, real cogs, real SQLite, fake Discord."""

import asyncio
import contextlib
import re
import sys
import time
from unittest.mock import AsyncMock, patch

import discord
import pytest
from discord.ext import tasks

import bot as bot_module
import context_manager as cm_module
import data_manager as dm_module
import handlers.reaction_handler as reaction_handler
import match_recap
import recap_posts
import session_view
import setup_view
from database import DatabaseManager
from valorant_client import valorant_client
from tests.replays import FakeWorker, raw_match, tiny_video
from tests.e2e.fake_discord import BOT, CHANNEL, FITNESS, GUILD, ROLE, VOICE, FakeDiscord, text_of, walk

MING, ALEX, SAM, JO, KIT, LEE = 1, 2, 3, 4, 5, 6
EMOJIS = ['👍', '5️⃣', '🔄', '📣']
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
    monkeypatch.setattr('commands.trend_commands.TRENDS_SYNC_INTERVAL_HOURS', 0)

    @contextlib.asynccontextmanager
    async def run():
        db = DatabaseManager(str(tmp_path / 'e2e.db'))
        for module in (cm_module, dm_module, reaction_handler, session_view):
            monkeypatch.setattr(module, 'database_manager', db)
        contexts, data = cm_module.ContextManager(), dm_module.DataManager()
        for module in (cm_module, bot_module, reaction_handler, setup_view, session_view):
            monkeypatch.setattr(module, 'context_manager', contexts)
        # Extensions are executed afresh when the bot loads them, so they pick
        # these up from the modules that own them.
        for module in (dm_module, reaction_handler):
            monkeypatch.setattr(module, 'data_manager', data)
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
        await server.slash(MING, 'stend')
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
        await open_queue(server)
        status = (await server.slash(SAM, 'sts'))['original']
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


async def test_shootytime_opens_a_timed_queue(server, launch):
    async with launch() as client:
        choices = await server.autocomplete(MING, 'shootytime', 'game_time', '')
        assert len(choices) > 5
        state = await server.slash(MING, 'shootytime', game_time=choices[2]['value'])
        await server.until(lambda: state['followups'], "the timed queue")
        assert 'Shooty at <t:' in text_of(state['followups'][0]) and server.pings[-1] == {ROLE}
        await settled(client)
        bad = await server.slash(MING, 'shootytime', game_time='whenever')
        assert bad['responses'][0][1]['flags'] & 64


@pytest.mark.parametrize('how', ['command', 'panel'])
async def test_ending_leaves_nothing_to_press(server, launch, how):
    async with launch() as client:
        queue = await open_queue(server)
        panel = await open_panel(server)
        await settled(client)
        client.contexts.get_context(CHANNEL).scheduled_for = int(time.time()) + 3600
        if how == 'command':
            await server.slash(MING, 'stend')
        else:
            await server.click(MING, panel, 'b:end')
        await server.until(lambda: 'Session ended' in text_of(server.visible()[-1]), "the recap")
        assert 'No ranked games' in text_of(server.visible()[-1])
        assert 'sadge/5' in text_of(queue) and 'Shooty at' not in text_of(queue)
        await server.until(lambda: not server.emojis(queue), "its reactions are gone")
        assert not any(c.get('custom_id') for c in walk(server.visible()[-1]['components']))
        await server.react(ALEX, queue, '👍')                    # an ended queue stays ended
        await settled(client)
        assert client.contexts.get_context(CHANNEL).get_unique_user_count() == 0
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
        await server.slash(MING, 'stend')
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
        _, modal = (await server.click(MING, panel, 'setup:game'))['responses'][0]
        await server.submit(MING, modal, ['valorant'], message=panel)
        await server.until(lambda: 'VALORANT' in text_of(panel), "game name")
        await server.click(MING, panel, 'setup:voice', [])
        await server.until(lambda: client.contexts.get_context(CHANNEL).voice_channel_id is None, "voice cleared")
        await settled(client)
        settings = client.db.get_party_state(CHANNEL) and client.contexts.get_context(CHANNEL)
        assert (settings.party_max_size, settings.game_name, settings.voice_channel_id) == (3, 'VALORANT', None)


async def test_help_dropdown_and_typed_commands(server, launch):
    async with launch() as client:
        help_card = (await server.slash(MING, 'shootyhelp'))['original']
        for topic in ('party', 'valorant', 'admin', 'all'):
            await server.click(MING, help_card, 'shooty:help', [topic])
        assert '/shootylink' in text_of(help_card)
        await server.typed(MING, '$st')
        await server.until(lambda: server.visible() and '1/5' in text_of(server.visible()[-1]), "$st works")
        await settled(client)
        queue = server.visible()[-1]
        await server.typed(MING, '$stplus 2')
        await server.until(lambda: 'ming+2' in text_of(queue), "$stplus works")
        await server.typed(MING, '$shootykick Min')
        await server.until(lambda: 'sadge/5' in text_of(queue), "$shootykick matches the shown name")


async def test_member_menus_answer_privately(server, launch):
    async with launch():
        for name in ('Shooty stats', 'Compare with me', 'Stat trends'):
            state = await server.user_menu(MING, name, ALEX)
            await server.until(lambda: state['followups'], name)
            assert state['followups'][0]['flags'] & 64, name


async def test_link_form(server, launch):
    async with launch():
        listing = (await server.slash(MING, 'shootylist'))['original']
        _, modal = (await server.click(MING, listing, 'shooty:link'))['responses'][0]
        linked = AsyncMock(return_value={'success': True, 'username': 'Player', 'tag': 'NA1', 'puuid': 'p'})
        with patch.object(valorant_client, 'link_account', linked):
            state = await server.submit(MING, modal, ['Player#NA1', False], message=listing)
            await server.until(lambda: state['followups'], "the link result")
        linked.assert_awaited_once_with(MING, 'Player', 'NA1')
        assert state['followups'][0]['flags'] & 64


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
            for module in ('database', 'valorant_client', 'replay_view', 'replay_posts',
                           'replay_filler', 'trend_view', 'commands.replay_commands'):
                monkeypatch.setattr(sys.modules[module], 'database_manager', client.db)
            monkeypatch.setattr(sys.modules['valorant_client'], 'data_manager', dm_module.data_manager)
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
    monkeypatch.setattr(recap_posts, 'context_manager', client.contexts)
    monkeypatch.setattr(recap_posts, 'database_manager', client.db)
    monkeypatch.setattr(match_recap, 'build', AsyncMock(return_value=match_recap.Recap(
        discord.Embed(title='Victory'), match_id, 'We won', [], {}, [], {})))


async def test_a_recap_is_followed_by_the_rounds_worth_watching(server, played, slow_video, finish):
    async with played() as client:
        await finish(client)
        recap = server.visible()[-1]        # already there while the video is being made
        assert recap['embeds'][0]['title'] == 'Victory'
        slow_video.set()
        await server.until(lambda: server.visible()[-1] is not recap, "the rounds")
        post = server.visible()[-1]
        assert 'Rounds to watch: Testmap, won 2-1' in text_of(post)
        # Rounds 1 and 3 were won without much happening, so they stay out.
        assert 'Worth a rewatch\n**Round 2, attack: Lost from 5v3' in text_of(post)
        assert 'Round 1' not in text_of(post) and 'Best round' not in text_of(post)
        assert 'round-2.mp4' in media(post) and 'round-1' not in media(post)
        assert post['flags'] & 4096                                         # no notification
        assert str(post['message_reference']['message_id']) == recap['id']


async def test_a_recap_stays_alone_without_ffmpeg_or_a_replay(server, played, monkeypatch, finish):
    async with played() as client:
        await asyncio.gather(*(await finish(client, 'gone'))._background_tasks)
        monkeypatch.setattr('replay_video.available', lambda: False)
        await asyncio.gather(*(await finish(client))._background_tasks)
        assert not server.threads
        assert [m['embeds'][0]['title'] for m in server.visible()] == ['Victory'] * 2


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


async def test_an_unlinked_account_is_gone_at_once(server, played):
    """It used to stay until the next restart."""
    async with played() as client:
        assert valorant_client.get_linked_account(ALEX)
        state = await server.slash(ALEX, 'shootyunlink')
        await server.until(lambda: state['followups'] or state['responses'], "the answer")
        assert not client.db.get_user(ALEX)['valorant_accounts']
        assert valorant_client.get_linked_account(ALEX) is None
        assert valorant_client.get_all_linked_accounts(ALEX) == []

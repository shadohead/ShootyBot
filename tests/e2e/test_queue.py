"""The bot, end to end: real discord.py client, real cogs, real SQLite, fake Discord."""

import asyncio
import contextlib
import json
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
import setup_view
from database import DatabaseManager
from valorant_client import valorant_client
from tests.replays import FakeAssets, FakeWorker, raw_match, tiny_video
from tests.e2e.fake_discord import CHANNEL, FITNESS, ROLE, VOICE, FakeDiscord, text_of, walk

MING, ALEX, SAM, JO, KIT, LEE = 1, 2, 3, 4, 5, 6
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
        for module in (cm_module, dm_module, reaction_handler):
            monkeypatch.setattr(module, 'database_manager', db)
        contexts, data = cm_module.ContextManager(), dm_module.DataManager()
        for module in (cm_module, bot_module, reaction_handler, setup_view):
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


async def open_panel(server, queue, uid=MING):
    panel = (await server.click(uid, queue, 'queue:settings'))['original']
    assert panel['flags'] & 64
    return panel


async def test_the_queue_is_a_plain_message(server, launch):
    async with launch():
        before = len(server.requests)
        queue = await open_queue(server)
        # Deferral and one finished post. No edits, no reactions.
        assert server.count(before) == {'POST': 2}
        assert not queue['flags'] and not queue['embeds'] and server.pings[-1] == {ROLE}
        role, blank, count, name = lines(queue)
        assert (role, blank, count) == (f'<@&{ROLE}>', '', '**1/5**')
        assert name == 'ming'
        buttons = [c for c in walk(queue['components']) if c['type'] == 2]
        assert [b['emoji']['name'] for b in buttons] == ['👍', '5️⃣', '🔄', '📣', '⚙️']
        assert len(queue['components']) == 1 and not any(b.get('label') for b in buttons)


async def test_buttons_run_the_queue(server, launch):
    async with launch() as client:
        queue = await open_queue(server)
        await settled(client)
        before = len(server.requests)
        await server.click(ALEX, queue, 'queue:join')
        assert lines(queue)[-2:] == ['**2/5**', 'alex\\_, ming']
        await settled(client)
        assert server.count(before) == {'POST': 1}               # the press itself is the edit
        await server.click(SAM, queue, 'queue:fullstack')
        assert lines(queue)[-2:] == ['**2**(3)**/5**', 'alex\\_, ming, *sam*']
        await server.join_voice(ALEX)
        await server.until(lambda: '**alex\\_**, ming' in text_of(queue), "bold in voice")
        await server.click(JO, queue, 'queue:mention')
        assert server.pings[-1] == {MING, ALEX, SAM}
        await server.click(ALEX, queue, 'queue:join')            # again leaves
        assert 'alex' not in text_of(queue)
        await settled(client)
        assert client.db.get_party_state(CHANNEL)['soloq'] == [MING]
        session = client.contexts.get_context(CHANNEL).current_session_id
        assert set(client.db.get_session(session)['participants']) >= {ALEX, SAM}


async def test_reactions_still_work(server, launch):
    async with launch() as client:
        queue = await open_queue(server)
        await server.react(ALEX, queue, '👍')
        await server.until(lambda: '**2/5**' in lines(queue), "a reaction joins")
        await server.react(SAM, queue, '5️⃣')
        await server.until(lambda: '**2**(3)**/5**' in lines(queue), "full stack only")
        await server.react(ALEX, queue, '👍', added=False)
        await server.until(lambda: 'alex' not in text_of(queue), "removing it leaves")
        await server.react(JO, queue, '📣')
        await server.until(lambda: {MING, SAM} in server.pings, "📣 mentions the party")
        await settled(client)
        assert client.db.get_party_state(CHANNEL)['soloq'] == [MING]
        session = client.contexts.get_context(CHANNEL).current_session_id
        assert set(client.db.get_session(session)['participants']) >= {ALEX, SAM}


async def test_last_active_follows_each_person(server, launch):
    async with launch() as client:
        queue = await open_queue(server)
        await server.react(ALEX, queue, '👍')
        await server.until(lambda: 'alex' in text_of(queue), "joined")
        await settled(client)
        long_ago = int(time.time()) - 7200
        client.contexts.get_context(CHANNEL).last_active = {MING: long_ago, ALEX: long_ago}
        await server.click(ALEX, queue, 'queue:fullstack')
        assert lines(queue)[-1] == '*alex\\_*, ming'             # one line, no times
        panel = await open_panel(server, queue, SAM)             # looking changes nothing
        assert last_active(panel, 'Ming') == long_ago            # untouched, so stale
        assert last_active(panel, 'Alex') > time.time() - 10
        await server.click(MING, queue, 'queue:mention')
        assert server.pings[-1] == {MING, ALEX}
        await settled(client)
        assert last_active(await open_panel(server, queue), 'Ming') > time.time() - 10


async def test_repost_moves_the_queue_and_its_buttons(server, launch):
    async with launch() as client:
        queue = await open_queue(server)
        await server.click(MING, queue, 'queue:repost')
        await server.until(lambda: len(server.visible()) == 2, "posted again")
        await settled(client)
        again = server.visible()[-1]
        assert server.pings[-1] == set() and not queue['components']
        await server.click(ALEX, again, 'queue:join')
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
        panel = await open_panel(server, queue)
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
        assert any(c.get('custom_id') == 'shooty:queue:settings' for c in walk(queue['components']))
        await settled(client)


async def test_a_busy_queue_still_answers_in_time(server, launch):
    async with launch() as client:
        queue = await open_queue(server)
        await settled(client)
        server.edit_delay = 1.2
        await server.react(ALEX, queue, '👍')
        await asyncio.sleep(0.2)
        started = time.monotonic()
        state = await server.click(MING, queue, 'queue:settings')
        assert time.monotonic() - started < 0.8 and state['responses'][0][0] == 5
        server.edit_delay = 0
        await server.until(lambda: state['followups'] or not server.edit_delay, "panel")
        await settled(client)


async def test_a_set_time_shows_and_survives_a_restart(server, launch):
    async with launch() as client:
        queue = await open_queue(server)
        panel = await open_panel(server, queue)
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
        panel = await open_panel(server, queue)
        await settled(client)
        client.contexts.get_context(CHANNEL).scheduled_for = int(time.time()) + 3600
        recap = AsyncMock(return_value=discord.Embed(title="Recap"))
        with patch.object(client.get_cog('SessionCommands'), '_build_session_recap', recap):
            if how == 'command':
                await server.slash(MING, 'stend')
            else:
                await server.click(MING, panel, 'b:end')
            await server.until(lambda: 'Recap' in text_of(server.visible()[-1]), "the recap")
        assert 'sadge/5' in text_of(queue) and 'Shooty at' not in text_of(queue)
        assert not queue['components']
        assert not server.visible()[-1]['components']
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
        await open_panel(server, queue)


async def test_a_card_from_the_last_version_becomes_a_plain_message(server, launch):
    async with launch() as client:
        queue = await open_queue(server)
        await settled(client)
    # The post as version 3.0.0 left it.
    queue.update(content='', flags=1 << 15, components=[
        {'type': 17, 'components': [{'type': 10, 'content': '## 1/5'}]}])
    async with launch() as client:
        plain = server.visible()[-1]
        assert plain['id'] != queue['id'] and '**1/5**' in lines(plain) and not plain['flags']
        assert text_of(queue) == '-# Queue moved down' and server.pings[-1] == set()
        await server.react(SAM, plain, '👍')
        await server.until(lambda: '**2/5**' in lines(plain), "the new post is live")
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
    return Videos


@pytest.fixture
def played(launch, videos, monkeypatch):
    """The bot running with one saved three-round match that Ming and Alex_ played."""
    import replay_filler         # noqa: F401  (so its database can be replaced below)
    import replay_view

    @contextlib.asynccontextmanager
    async def run():
        async with launch() as client:
            for module in ('database', 'valorant_client', 'replay_view', 'replay_filler',
                           'trend_view'):
                monkeypatch.setattr(sys.modules[module], 'database_manager', client.db)
            monkeypatch.setattr(sys.modules['valorant_client'], 'data_manager', dm_module.data_manager)
            monkeypatch.setattr(replay_view, 'assets', FakeAssets())
            sys.modules['replay_ground']._grounds.clear()
            replay_view._cache.clear()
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
    yield run
    replay_view._cache.clear()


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


async def open_card(server, video=True):
    """Open the replay of the latest match, on its video or else on stills."""
    state = await server.slash(MING, 'shootyreplay')
    await server.until(lambda: state['followups'], "the replay card")
    card = state['followups'][0]
    if not video:
        await server.click(MING, card, 'go-pl')
        await server.until(lambda: '.png' in media(card), "stills")
    return card


async def test_a_replay_plays_steps_and_changes_round(server, played, videos):
    async with played():
        # It opens on the video of the most telling round, which says the rest,
        # so no kill is spelled out under it.
        card = await open_card(server)
        assert 'Testmap, won 2-1' in text_of(card)
        assert 'Round 2, attack: Lost from 5v3' in text_of(card)
        assert 'round-2.mp4' in media(card)
        assert 'killed' not in text_of(card) and 'scrub' not in text_of(card)
        # The other rounds open on theirs.
        await server.click(MING, card, 'rep:round', ['1'])
        await server.until(lambda: 'round-1.mp4' in media(card), "round 1")
        await server.click(MING, card, 'go-nr')
        await server.until(lambda: 'round-2.mp4' in media(card), "round 2")

        # Stills name everyone: linked players as here, the rest as in the game.
        await server.click(MING, card, 'go-pl')
        await server.until(lambda: '0:06: Alex_ (Omen) killed enemy riot-blue1 (Omen)'
                           in media(card), "its biggest moment")
        await server.click(MING, card, 'go-ns')
        await server.until(lambda: '0:20: ' in media(card), "the next moment")
        await server.click(MING, card, 'go-ps')
        await server.until(lambda: '0:06: ' in media(card), "one moment back")
        assert 'killed' not in text_of(card)
        # Whoever chose stills keeps them from round to round.
        await server.click(MING, card, 'go-pr')
        await server.until(lambda: 'round-1.png' in media(card), "a still of round 1")
        await server.click(MING, card, 'rep:round', ['2'])
        await server.until(lambda: 'round-2.png' in media(card), "a still of round 2")
        await server.click(MING, card, 'go-pl')
        await server.until(lambda: 'round-2.mp4' in media(card), "the video again")
        assert sorted(videos.made) == [1, 2]        # each was made once


async def test_a_round_without_a_video_does_not_switch_to_stills(server, played):
    async with played():
        card = await open_card(server)
        await server.click(MING, card, 'rep:round', ['3'])
        await server.until(lambda: 'no kill times' in text_of(card), "a round without events")
        await server.click(MING, card, 'go-pr')
        await server.until(lambda: 'round-2.mp4' in media(card), "back to round 2, on its video")


async def test_a_replay_is_one_card_that_anyone_can_steer(server, played):
    async with played():
        card = await open_card(server, video=False)
        posts = len(server.messages)
        assert not card['flags'] & 64
        theirs = await server.click(ALEX, card, 'go-ns')
        await server.until(lambda: '0:20: ' in media(card), "the next moment, for everyone")
        await server.click(SAM, card, 'rep:round', ['1'])
        await server.until(lambda: 'Round 1' in text_of(card), "round 1, for everyone")
        assert not theirs['followups'] and len(server.messages) == posts


async def test_a_card_opened_before_the_video_is_ready_turns_into_it(server, played, slow_video):
    async with played():
        card = await open_card(server)
        assert 'Making the video' in text_of(card) and '0:06: ' in media(card)
        play = next(c for c in walk(card['components']) if 'go-pl' in (c.get('custom_id') or ''))
        assert play['disabled']
        slow_video.set()
        await server.until(lambda: 'round-2.mp4' in media(card), "the video")
        assert 'Making the video' not in text_of(card)


async def test_a_slow_video_says_so_and_stills_keep_working(server, played, slow_video):
    async with played():
        card = await open_card(server)
        await server.click(MING, card, 'rep:round', ['1'])
        await server.until(lambda: 'round-1.png' in media(card), "a still of the new round")
        assert 'Making the video' in text_of(card)
        slow_video.set()
        await server.until(lambda: 'round-1.mp4' in media(card), "the video")
        assert 'Making the video' not in text_of(card)


async def test_moving_on_while_a_video_is_made_wins_over_it(server, played, slow_video, videos):
    async with played():
        card = await open_card(server)
        await server.click(MING, card, 'go-ns')
        await server.until(lambda: '0:20: ' in media(card), "the next moment")
        slow_video.set()
        await asyncio.sleep(.3)
        assert '0:20: ' in media(card) and '.png' in media(card)
        # It was still made, so asking again is immediate.
        await server.click(MING, card, 'go-pl')
        await server.until(lambda: '.mp4' in media(card), "the finished video")
        assert videos.made == [2]


async def test_a_progress_note_never_covers_what_someone_else_opened(server, played, slow_video,
                                                                     monkeypatch):
    async with played():
        card = await open_card(server)
        await server.click(MING, card, 'go-ns')
        await server.until(lambda: '0:20: ' in media(card), "stills")
        monkeypatch.setattr(sys.modules['trend_view'], 'PATIENCE', 0.4)
        await server.click(MING, card, 'go-pl')
        await server.click(ALEX, card, 'go-ps')
        await server.until(lambda: '0:06: ' in media(card), "one moment back")
        await asyncio.sleep(.8)
        assert '0:06: ' in media(card) and 'Making the video' not in text_of(card)


async def test_a_video_that_fails_leaves_the_still(server, played, videos):
    videos.render = staticmethod(lambda *_: None)
    async with played():
        card = await open_card(server)
        await server.until(lambda: "video couldn't be made" in text_of(card), "a reason")
        assert '.png' in media(card)


async def test_without_ffmpeg_the_video_button_is_off(server, played, monkeypatch):
    monkeypatch.setattr('replay_video.available', lambda: False)
    async with played():
        card = await open_card(server)
        play = next(c for c in walk(card['components']) if 'go-pl' in (c.get('custom_id') or ''))
        assert play['disabled'] and '.png' in media(card)
        assert "couldn't be made" not in text_of(card)


async def test_controls_posted_by_older_versions_still_work(server, played):
    """Their cards opened on stills, so that is where their controls stay."""
    from discord import ui
    async with played() as client:
        old = ui.LayoutView(timeout=None)
        old.add_item(ui.Container(
            ui.TextDisplay('Round 1'),
            ui.ActionRow(ui.Select(custom_id='shooty:rep:round:match-1:1:0:0', options=[
                discord.SelectOption(label='1', value='1'), discord.SelectOption(label='2', value='2')])),
            ui.ActionRow(ui.Button(custom_id='shooty:rep:go-pl:match-1:1:0:1', label='Play round'),
                         ui.Button(custom_id='shooty:rep:go-nr:match-1:2:99:0', label='Round'))))
        for control, values, expected in (('rep:round', ['2'], 'round-2.png'),
                                          ('go-nr', None, 'round-2.png'),
                                          ('go-pl', None, 'round-1.mp4')):
            card = server.messages[(await client.get_channel(CHANNEL).send(view=old)).id]
            await server.click(MING, card, control, values)
            await server.until(lambda: expected in media(card), f"{control} to {expected}")


async def test_the_recap_button_and_missing_replays(server, played):
    from match_stats_display import recap_view
    async with played() as client:
        channel = client.get_channel(CHANNEL)
        for match_id, expected in (('match-1', 'Round 2'), ('gone', 'No replay for this match')):
            sent = await channel.send('recap', view=recap_view(match_id))
            recap = server.messages[sent.id]
            state = await server.click(SAM, recap, 'shooty:replay')
            await server.until(lambda: state['followups'], match_id)
            answer = state['followups'][0]
            assert expected in text_of(answer) and recap['content'] == 'recap'
            # The replay is for the channel, that there is none only for who asked.
            assert bool(answer['flags'] & 64) == (match_id == 'gone')
            assert state['deleted'] == (match_id == 'gone')


async def test_a_replay_that_cannot_open_is_only_said_to_who_asked(server, played, monkeypatch):
    import replay_view
    from match_stats_display import recap_view
    monkeypatch.setattr(replay_view, 'build_replay_message', AsyncMock(side_effect=OSError('disk')))
    async with played() as client:
        sent = await client.get_channel(CHANNEL).send('recap', view=recap_view('match-1'))
        state = await server.click(SAM, server.messages[sent.id], 'shooty:replay')
        await server.until(lambda: state['followups'], "the apology")
        assert state['deleted'] and state['followups'][0]['flags'] & 64
        assert "Couldn't open the replay" in text_of(state['followups'][0])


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

        # Anyone can open any other round for everyone, and anyone can take it on.
        assert not post['flags'] & 64
        before = json.dumps(post)
        state = await server.click(ALEX, post, 'replay-any', ['1'])
        await server.until(lambda: state['followups'], "round 1")
        card = state['followups'][0]
        assert not card['flags'] & 64 and 'Round 1' in text_of(card)
        await server.click(SAM, card, 'go-nr')
        await server.until(lambda: 'Round 2' in text_of(card), "the next round")
        assert json.dumps(post) == before


async def test_recap_rounds_are_stills_without_ffmpeg_and_nothing_without_a_replay(
        server, played, monkeypatch, finish):
    monkeypatch.setattr('replay_video.available', lambda: False)
    async with played() as client:
        await finish(client)
        await server.until(lambda: 'round-2.png' in media(server.visible()[-1]), "the still")
        assert not server.threads
        tracker = await finish(client, 'gone')
        await asyncio.gather(*tracker._background_tasks)
        assert server.visible()[-1]['embeds'][0]['title'] == 'Victory'


async def test_a_replay_without_map_art_still_tells_the_round(server, played, videos, monkeypatch):
    import replay_view
    videos.render = staticmethod(lambda *_: None)
    async with played():
        monkeypatch.setattr(replay_view, 'assets', FakeAssets(maps=False))
        state = await server.slash(MING, 'shootyreplay')
        await server.until(lambda: state['followups'], "the replay card")
        assert "couldn't be drawn" in text_of(state['followups'][0])
        assert 'Lost from 5v3' in text_of(state['followups'][0])
        state = await server.slash(MING, 'shootyreplay', games_ago=4)
        await server.until(lambda: state['followups'], "no such match")
        assert 'has 1 saved match' in text_of(state['followups'][0])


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

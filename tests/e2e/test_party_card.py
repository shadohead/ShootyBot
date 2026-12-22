"""The bot, end to end: real discord.py client, real cogs, real SQLite, fake Discord."""

import asyncio
import contextlib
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
import setup_view
from database import DatabaseManager
from valorant_client import valorant_client
from tests.e2e.fake_discord import CHANNEL, ROLE, VOICE, FakeDiscord, text_of, walk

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


async def open_queue(server, uid=MING):
    state = await server.slash(uid, 'st')
    await server.until(lambda: state['followups'], "the party card was posted")
    return state['followups'][0]


async def settled(server, client):
    """Let anything still holding the queue finish."""
    context = client.contexts.get_context(CHANNEL)
    async with reaction_handler.party_lock(context):
        pass
    await asyncio.sleep(0.05)


async def test_starting_a_session_is_one_finished_post(server, launch):
    async with launch() as client:
        before = len(server.requests)
        card = await open_queue(server)
        await settled(server, client)
        # Deferral, then the card. No seeded reactions, no fetch, no edit.
        assert server.count(before) == {'POST': 2}
        assert server.pings[-1] == {ROLE}
        assert '1/5' in text_of(card) and '**Ming**' in text_of(card)
        assert 'Queue opened' in text_of(card)                   # nothing pops in later


async def test_buttons_answer_in_one_round_trip(server, launch):
    async with launch() as client:
        card = await open_queue(server)
        await settled(server, client)
        before = len(server.requests)
        state = await server.click(ALEX, card, 'party:join')
        assert [kind for kind, _ in state['responses']] == [7]   # the card itself
        await settled(server, client)
        assert server.count(before) == {'POST': 1}
        assert r'**Alex\_**' in text_of(card) and '2/5' in text_of(card)
        assert not any(server.pings[2:])                         # redraws never ping

        await server.click(SAM, card, 'party:stack')
        assert '2(3)/5' in text_of(card) and 'Only if we full stack' in text_of(card)
        await server.click(ALEX, card, 'party:ready')
        await server.click(ALEX, card, 'party:guest')
        assert r'**Alex\_** +1 ✅' in text_of(card)
        await server.click(ALEX, card, 'party:leave')
        assert 'Alex' not in text_of(card) and '1(2)/5' in text_of(card)

        repeat = await server.click(MING, card, 'party:join')
        assert repeat['responses'][0][1]['flags'] & 64           # told privately
        await settled(server, client)
        context = client.contexts.get_context(CHANNEL)
        assert client.db.get_party_state(CHANNEL)['soloq'] == [MING]
        assert client.db.get_party_state(CHANNEL)['fullstack'] == [SAM]
        assert set(client.db.get_session(context.current_session_id)['participants']) >= {ALEX, SAM}


async def test_a_burst_of_clicks_loses_nobody(server, launch):
    async with launch() as client:
        card = await open_queue(server)
        await settled(server, client)
        await asyncio.gather(*(server.click(uid, card, 'party:join') for uid in (ALEX, SAM, JO, KIT)))
        await settled(server, client)
        await server.until(lambda: '5/5' in text_of(card), "the card shows a full party")
        assert 'Full stack' in text_of(card)
        assert client.db.get_party_state(CHANNEL)['soloq'] == [MING, ALEX, SAM, JO, KIT]


async def test_a_click_behind_a_slow_edit_is_acknowledged_in_time(server, launch):
    async with launch() as client:
        card = await open_queue(server)
        await settled(server, client)
        server.edit_delay = 1.2
        await server.join_voice(MING)
        await asyncio.sleep(0.1)
        started = time.monotonic()
        state = await server.click(ALEX, card, 'party:join')
        assert time.monotonic() - started < 0.8
        assert state['responses'][0][0] == 6                     # acknowledged, drawn after
        server.edit_delay = 0
        await server.until(lambda: 'Alex' in text_of(card) and '🔊' in text_of(card), "both changes")


async def test_status_copy_controls_the_same_queue(server, launch):
    async with launch() as client:
        card = await open_queue(server)
        await settled(server, client)
        copy = (await server.slash(SAM, 'sts'))['original']
        assert server.pings[-1] == set() and f'<@&{ROLE}>' not in text_of(copy)
        await server.click(ALEX, copy, 'party:join')
        await server.until(lambda: 'Alex' in text_of(card), "the queue's own post follows")
        assert 'Alex' in text_of(copy)


async def test_reactions_still_join_and_leave(server, launch):
    async with launch() as client:
        card = await open_queue(server)
        await settled(server, client)
        await server.react(ALEX, card, '👍')
        await server.until(lambda: 'Alex' in text_of(card), "a reaction joins")
        await server.react(ALEX, card, '✅')
        await server.until(lambda: '✅' in text_of(card), "a reaction readies")
        await server.react(ALEX, card, '👍', added=False)
        await server.until(lambda: 'Alex' not in text_of(card), "removing it leaves")
        await server.react(SAM, card, '📣')
        await server.until(lambda: server.pings[-1] == {MING}, "📣 mentions the party")
        await server.react(SAM, card, '🔄')
        await server.until(lambda: 'moved further down' in text_of(card), "🔄 reposts")


async def test_bump_moves_the_queue_and_collapses_the_old_card(server, launch):
    async with launch() as client:
        card = await open_queue(server)
        await settled(server, client)
        await server.click(MING, card, 'party:bump')
        await server.until(lambda: 'moved further down' in text_of(card), "old card collapses")
        moved = server.visible()[-1]
        assert moved['id'] in next(c['url'] for c in walk(card['components']) if c.get('url'))
        assert server.pings[-1] == set()
        await server.click(ALEX, moved, 'party:join')
        assert '2/5' in text_of(moved)


async def test_ping_mentions_the_party_once(server, launch):
    async with launch() as client:
        card = await open_queue(server)
        await settled(server, client)
        await server.click(ALEX, card, 'party:join')
        await server.click(ALEX, card, 'party:ping')
        assert server.pings[-1] == {MING, ALEX}
        again = await server.click(MING, card, 'party:ping')
        assert again['responses'][0][1]['flags'] & 64 and server.pings[-1] == set()


async def test_private_panel_changes_the_queue(server, launch):
    async with launch() as client:
        card = await open_queue(server)
        await settled(server, client)
        await server.click(ALEX, card, 'party:join')
        panel = (await server.click(MING, card, 'party:more'))['original']
        assert panel['flags'] & 64
        await server.click(MING, panel, 's:guests', ['2'])
        await server.until(lambda: '**Ming** +2' in text_of(card), "guests")
        await server.click(MING, panel, 's:size', ['10'])
        await server.until(lambda: '4/10' in text_of(card), "size")
        await server.click(MING, panel, 's:kick', [str(ALEX)])
        await server.until(lambda: 'Alex' not in text_of(card), "kick")
        await server.click(MING, panel, 'b:clear')
        await server.until(lambda: 'sadge/10' in text_of(card), "clear")
        await server.click(MING, panel, 'b:restore')
        await server.until(lambda: '**Ming** +2' in text_of(card), "undo")
        await settled(server, client)


async def test_schedule_from_the_panel_announces_and_survives_restart(server, launch):
    async with launch() as client:
        card = await open_queue(server)
        await settled(server, client)
        panel = (await server.click(MING, card, 'party:more'))['original']
        kind, modal = (await server.click(MING, panel, 'b:schedule'))['responses'][0]
        assert kind == 9
        await server.submit(MING, modal, ['30', ''], message=panel)
        await server.until(lambda: 'Shooty at <t:' in text_of(card), "the card shows the time")
        await settled(server, client)
        saved = client.db.get_party_state(CHANNEL)
        assert 1700 < saved['scheduled_for'] - time.time() <= 1800
        # Make it come due while the bot is down.
        saved['scheduled_for'] = int(time.time()) - 5
        client.contexts.get_context(CHANNEL).scheduled_for = saved['scheduled_for']
        client.get_cog('PartyControls').announce_scheduled.cancel()
    before = len(server.visible())
    async with launch() as client:
        await server.until(lambda: len(server.visible()) >= before + 2, "announced after restart", 8)
        await settled(server, client)
        announcement, moved = server.visible()[before:before + 2]
        assert 'Shooty time now' in text_of(announcement)
        assert {MING} in server.pings[-2:]
        assert 'Shooty at' not in text_of(moved) and 'Ming' in text_of(moved)
        assert client.db.get_party_state(CHANNEL)['scheduled_for'] is None


async def test_shootytime_opens_a_timed_session(server, launch):
    async with launch():
        choices = await server.autocomplete(MING, 'shootytime', 'game_time', '')
        assert len(choices) > 5
        state = await server.slash(MING, 'shootytime', game_time=choices[2]['value'])
        await server.until(lambda: state['followups'], "the timed card")
        assert 'Shooty at <t:' in text_of(state['followups'][0]) and server.pings[-1] == {ROLE}
        bad = await server.slash(MING, 'shootytime', game_time='whenever')
        assert bad['responses'][0][1]['flags'] & 64


async def test_ending_closes_the_card_and_run_it_back_reopens(server, launch):
    async with launch() as client:
        card = await open_queue(server)
        await settled(server, client)
        await server.click(ALEX, card, 'party:join')
        stale = dict(card)
        with patch.object(client.get_cog('SessionCommands'), '_build_session_recap',
                          AsyncMock(return_value=discord.Embed(title="Recap"))):
            state = await server.slash(MING, 'stend')
            await server.until(lambda: state['followups'], "the recap")
        assert 'Recap' in text_of(state['followups'][0])
        assert 'Session over' in text_of(card) and 'Alex' in text_of(card)
        # Someone whose client still shows the old controls clicks one.
        late = await server.click(SAM, stale, 'party:join')
        await server.until(lambda: late['followups'], "told it is over")
        assert 'over' in text_of(late['followups'][0]) and late['followups'][0]['flags'] & 64
        assert client.contexts.get_context(CHANNEL).get_unique_user_count() == 0

        await server.click(SAM, state['followups'][0], 'party:start')
        await server.until(lambda: '1/5' in text_of(server.visible()[-1]), "a new queue")
        await settled(server, client)
        fresh = server.visible()[-1]
        assert '**Sam**' in text_of(fresh) and server.pings[-1] == {ROLE}
        second = await server.click(JO, card, 'party:start')
        await server.until(lambda: second['followups'], "pointed at the live queue")
        assert fresh['id'] in text_of(second['followups'][0])


async def test_failed_send_keeps_the_running_queue(server, launch):
    async with launch() as client:
        card = await open_queue(server)
        await settled(server, client)
        session = client.contexts.get_context(CHANNEL).current_session_id
        server.fail_next.append(('POST', 403))
        with contextlib.suppress(asyncio.TimeoutError):
            await server.slash(ALEX, 'st', timeout=0.5)
        await settled(server, client)
        assert client.contexts.get_context(CHANNEL).current_session_id == session
        await server.click(SAM, card, 'party:join')
        assert '2/5' in text_of(card)


async def test_restart_keeps_controls_and_upgrades_an_old_text_queue(server, launch):
    async with launch() as client:
        card = await open_queue(server)
        await settled(server, client)
        await server.click(ALEX, card, 'party:join')
        await settled(server, client)
    # The post as the previous version left it: plain text, no components.
    card.update(content=f'\u200e<@&{ROLE}>\n\n**2/5**\nming, alex', components=[], flags=0)
    async with launch() as client:
        assert '2/5' in text_of(card) and card['content'] == ''
        await server.click(SAM, card, 'party:join')
        assert '3/5' in text_of(card)


async def test_setup_panel_uses_native_pickers(server, launch):
    async with launch() as client:
        card = await open_queue(server)
        await settled(server, client)
        panel = (await server.slash(MING, 'shootysetup'))['original']
        assert panel['flags'] & 64
        voice = {'id': str(VOICE), 'type': 2, 'name': 'Shooty Room', 'permissions': '0', 'position': 1}
        await server.click(MING, panel, 'setup:voice', [str(VOICE)], {'channels': {str(VOICE): voice}})
        await server.until(lambda: any(str(VOICE) in (c.get('url') or '') for c in walk(card['components'])),
                           "the card gains a Join voice button")
        await server.click(MING, panel, 'setup:size', ['3'])
        await server.until(lambda: '1/3' in text_of(card), "size reaches the card")
        _, modal = (await server.click(MING, panel, 'setup:game'))['responses'][0]
        await server.submit(MING, modal, ['valorant'], message=panel)
        await server.until(lambda: 'VALORANT' in text_of(panel), "game name")
        await server.click(MING, panel, 'setup:voice', [])
        await server.until(lambda: not any(c.get('url') for c in walk(card['components'])), "voice cleared")
        await settled(server, client)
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
        await settled(server, client)
        card = server.visible()[-1]
        await server.typed(MING, '$stplus 2')
        await server.until(lambda: '**Ming** +2' in text_of(card), "$stplus works")
        await server.typed(MING, '$shootykick Min')
        await server.until(lambda: 'sadge/5' in text_of(card), "$shootykick matches the shown name")


async def test_member_menus_answer_privately(server, launch):
    async with launch():
        for name in ('Shooty stats', 'Valorant rank', 'Compare with me', 'Stat trends'):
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


async def test_leaderboard_switches_stat_in_place(server, launch):
    async with launch() as client:
        cog = client.get_cog('ValorantCommands')
        entry = {'member': client.get_guild(100).get_member(MING), 'account': {},
                 'stats': {'total_matches': 5, 'kda_ratio': 1.5, 'win_rate': 60.0, 'wins': 3, 'losses': 2}}
        with patch.object(cog, '_gather_member_stats', AsyncMock(return_value=[entry])):
            state = await server.slash(MING, 'shootyleaderboard')
            await server.until(lambda: state['followups'], "the leaderboard")
            board = state['followups'][0]
            assert 'KDA' in text_of(board)
            await server.click(MING, board, 'shooty:leaderboard', ['winrate'])
            await server.until(lambda: 'Win Rate' in text_of(board), "switched")

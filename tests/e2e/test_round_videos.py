"""A match's videos, end to end: made after a recap, posted in the match's one
thread, kept, and found again from wherever somebody asks for them."""

import asyncio
import contextlib
import json
import os
import shutil
import subprocess
from datetime import timedelta
from unittest.mock import AsyncMock, MagicMock

import aiohttp
import discord
import pytest

import recap_posts
import replay_posts
import replay_store
from replay_filler import Filler
from replay_library import title
from replay_studio import Worker, studio
from replay_view import cast_for
from tests.e2e.fake_discord import BOT, CHANNEL, EPHEMERAL, FITNESS, GUILD, text_of, walk
from tests.e2e.test_queue import (ALEX, MING, SAM, finish, is_recap, launch, media,  # noqa: F401
                                  played, server, videos)
from tests.layouts import old_buttons
from tests.replays import raw_match, save_art, tiny_video
from valorant_client import valorant_client

ROUNDS = 26
MB = 1_000_000


@pytest.fixture
def long_match(played):                                                     # noqa: F811
    """``played`` with a match of 26 rounds as well. Nobody dies in round 5."""
    @contextlib.asynccontextmanager
    async def run():
        async with played() as client:
            rounds = [('red' if n % 2 else 'blue', (5, 'red0', 'blue0'), (9, 'blue1', 'red1'))
                      for n in range(1, ROUNDS + 1)]
            rounds[4] = ('red',)
            valorant_client.record_match_stats_for_players(
                raw_match(*rounds, match_id='match-2'), ['red0', 'red1'])
            yield client
    return run


def thread_rounds(server, recap):                                           # noqa: F811
    return [[int(name[6:-4]) for name in server.uploads[int(m['id'])]]
            for m in server.in_thread(recap)]


def rounds_button(message):
    return next(c for c in walk(message['components']) if c.get('label') == 'All rounds')


def link_to(message):
    """The end of a link to the thread on ``message``."""
    return f"/channels/{GUILD}/{message['id']}"


async def old_recap(client, match_id='match-2', channel=CHANNEL):
    """One from when a recap was an embed. Their buttons stay in use for good."""
    return await client.get_channel(channel).send('recap', view=old_buttons(match_id))


async def idle(match_id='match-2'):
    """Until nothing is being posted any more."""
    while (match_id, GUILD) in replay_posts._posting:
        await asyncio.sleep(.02)


async def settle(tracker):
    """The limit only ends a hang. Making real videos takes over a minute on a Mac
    that is busy with other things, where the updater runs these tests."""
    await asyncio.wait_for(asyncio.gather(*tracker._background_tasks), 240)


async def test_all_rounds_are_posted_in_the_recaps_thread(server, long_match, videos, finish):
    videos.render = staticmethod(lambda replay, story, cast: tiny_video(1_300_000))
    async with long_match() as client:
        tracker = await finish(client, 'match-2')
        recap = server.visible()[-1]
        await settle(tracker)
        thread, = server.threads.values()
        assert thread['id'] == recap['id'] and thread['name'] == 'All rounds: Testmap, drew 13-13'
        posts = server.in_thread(recap)
        assert sum(thread_rounds(server, recap), []) == [n for n in range(1, 27) if n != 5]
        for post in posts:
            files = server.uploads[int(post['id'])]
            assert len(files) <= 10 and sum(map(len, files.values())) <= 9_500_000
            assert post['flags'] & 4096                                     # no notification
        assert not any(server.pings[-len(posts):])
        text = text_of(posts[0])
        assert text.startswith('### First half\n🟩 **Round 1: ')
        assert '🟥 **Round 2: ' in text and text.count('\n') == len(server.uploads[int(posts[0]['id'])])

        # The rounds to watch come first. They were made first.
        card = server.visible()[-1]
        assert 'Rounds to watch' in text_of(card) and int(card['id']) < int(posts[0]['id'])
        # From the card as from the recap it is one tap to all of them.
        for message in (card, recap):
            assert rounds_button(message)['url'].endswith(link_to(recap))
        # The recap is as it was but for that button, with the pictures it was posted with.
        assert [c['type'] for c in recap['components']] == [10, 12, 12, 1]
        assert is_recap(recap) and list(server.uploads[int(recap['id'])]) == ['match-1.jpg', 'match-2.jpg']
        for picture in ('match-1.jpg', 'match-2.jpg'):
            assert f'cdn.discordapp.com/attachments/{CHANNEL}/' in media(recap) and picture in media(recap)
        watched = [int(name[6:-4]) for name in server.uploads[int(card['id'])]]
        assert watched and videos.made[:len(watched)] == watched
        assert sorted(videos.made) == [n for n in range(1, 27) if n != 5]   # each once


async def test_the_best_round_won_and_the_worst_one_lost_share_a_row(server, played, videos, finish):  # noqa: F811
    async with played() as client:
        valorant_client.record_match_stats_for_players(raw_match(
            ('red', (5, 'red0', 'blue0')),
            ('red', *((5 + k, 'red0', f'blue{k}') for k in range(5))),
            ('blue', (1, 'red0', 'blue0'), (2, 'red0', 'blue1'),
             *((10 + k, f'blue{2 + k % 3}', f'red{k}') for k in range(5))),
            match_id='match-3'), ['red0', 'red1'])
        await settle(await finish(client, 'match-3'))
        card = server.visible()[-1]
        gallery, = [c for c in walk(card['components']) if c['type'] == 12]
        assert ['round-2.mp4' in str(gallery['items'][0]), 'round-3.mp4' in str(gallery['items'][1])] == [True] * 2
        assert list(server.uploads[int(card['id'])]) == ['round-2.mp4', 'round-3.mp4']
        assert '🏅 **Round 2: Ming got an ace**' in text_of(card)
        assert '🔍 **Round 3: Lost from 5v3**' in text_of(card)
        # The thread says the same about them, and that these two are worth it.
        posts = '\n'.join(map(text_of, server.in_thread(server.visible()[-2])))
        assert '🟩 **Round 2: Ming got an ace** ⭐' in posts and '🟥 **Round 3: Lost from 5v3** ⭐' in posts


async def test_two_channels_share_one_thread(server, long_match, videos):
    async with long_match() as client:
        recaps = [await old_recap(client, channel=c) for c in (CHANNEL, FITNESS)]
        await replay_posts.follow(recaps, 'match-2', recaps[0].guild, client)
        first, second = (server.messages[r.id] for r in recaps)
        assert list(server.threads) == [recaps[0].id] and len(videos.made) == 25
        assert len(sum(thread_rounds(server, first), [])) == 25
        cards = [m for m in server.visible() if 'Rounds to watch' in text_of(m)]
        assert [int(c['channel_id']) for c in cards] == [CHANNEL, FITNESS]
        for message in (first, second, *cards):
            assert rounds_button(message)['url'].endswith(link_to(first))


async def test_an_old_recaps_button_opens_the_thread_and_then_leads_there(server, long_match, videos):
    gate = asyncio.Event()

    async def render(replay, story, cast):
        if story.number > 12:
            await gate.wait()
        return tiny_video(MB)
    videos.render = staticmethod(render)
    async with long_match() as client:
        recap = server.messages[(await old_recap(client)).id]
        again = server.messages[(await old_recap(client)).id]
        # Two people press at once, on two recaps of the match. Either may be first.
        states = await asyncio.gather(server.click(SAM, recap, 'shooty:replay'),
                                      server.click(ALEX, again, 'shooty:replay'))
        for state in states:
            await server.until(lambda: state['followups'], "the way there")
        opened, = (message for message in (recap, again) if int(message['id']) in server.threads)
        for answer in (state['followups'][0] for state in states):
            assert answer['flags'] & 64 and rounds_button(answer)['url'].endswith(link_to(opened))
        gate.set()
        await idle()
        assert list(server.threads) == [int(opened['id'])]
        assert sum(thread_rounds(server, opened), []) == [n for n in range(1, 27) if n != 5]
        # Nothing else was posted, and the next one gets there with one tap.
        assert server.visible() == [recap, again]
        for message in (recap, again):
            assert rounds_button(message)['url'].endswith(link_to(opened))
    async with long_match() as client:              # also after a restart
        late = server.messages[(await old_recap(client)).id]
        state = await server.click(MING, late, 'shooty:replay')
        await server.until(lambda: state['followups'], "the way there")
        assert rounds_button(state['followups'][0])['url'].endswith(link_to(opened))
        assert len(server.threads) == 1 and len(videos.made) == 25
        guild = client.get_guild(GUILD)
        assert replay_posts.rounds_link('match-2', guild).endswith(link_to(opened))
        assert replay_posts.rounds_link('match-1', guild) is None


@pytest.mark.parametrize('owner, posts, expected', [
    (MING, 1, 25), (BOT, 1, 0), (BOT, 0, 25)],
    ids=['where people talk about it', 'ours from before it was saved', 'ours but empty'])
async def test_a_recap_that_has_a_thread_already(server, long_match, videos, owner, posts, expected):
    async with long_match() as client:
        sent = await old_recap(client)
        recap = server.messages[sent.id]
        server.open_thread(CHANNEL, sent.id, {'name': 'gg'}, owner=owner)
        server.threads[sent.id]['message_count'] = posts
        state = await server.click(SAM, recap, 'shooty:replay')
        await server.until(lambda: state['followups'], "the way there")
        await idle()
        assert rounds_button(state['followups'][0])['url'].endswith(link_to(recap))
        assert len(sum(thread_rounds(server, recap), [])) == expected


@pytest.mark.parametrize('private', [False, True])
async def test_a_card_about_several_matches_is_left_as_it_is(server, long_match, videos, private):
    """Its buttons all do the same: show a round there, or lead to a thread there is."""
    async with long_match() as client:
        view = discord.ui.LayoutView(timeout=None)
        view.add_item(discord.ui.ActionRow(*(
            replay_posts.rounds_button(f'match-{n}', None, f"{n}. Testmap") for n in (1, 2))))
        post = server.messages[(await client.get_channel(CHANNEL).send(view=view)).id]
        post['flags'] |= EPHEMERAL * private
        before = json.dumps(post)
        for n in (1, 2):
            state = await server.click(SAM, post, f'shooty:replay:match-{n}')
            await server.until(lambda: state['followups'] if private else state['deleted'], "a card")
            card = state['followups'][0] if private else server.visible()[-1]
            assert '.mp4' in media(card) and bool(card['flags'] & EPHEMERAL) == private
            assert not private or len(state['followups']) == 1
        assert not server.threads and json.dumps(post) == before and len(videos.made) == 2

        await replay_posts.follow([await old_recap(client)], 'match-1', client.get_guild(GUILD), client)
        state = await server.click(SAM, post, 'shooty:replay:match-1')
        await server.until(lambda: state['followups'], "the way there")
        assert rounds_button(state['followups'][0])['url']
        assert json.dumps(post) == before


async def test_a_match_without_a_replay_says_so_to_who_asked(server, long_match):
    async with long_match() as client:
        recap = server.messages[(await old_recap(client, 'gone')).id]
        state = await server.click(SAM, recap, 'shooty:replay')
        await server.until(lambda: state['followups'], "the answer")
        assert 'No rounds to watch' in text_of(state['followups'][0])
        assert state['followups'][0]['flags'] & 64 and server.visible() == [recap]


async def test_without_ffmpeg_the_button_still_leads_to_a_thread(server, long_match, monkeypatch):
    async with long_match() as client:
        guild = client.get_guild(GUILD)
        recap = server.messages[(await old_recap(client)).id]
        await replay_posts.follow([await client.get_channel(CHANNEL).fetch_message(int(recap['id']))],
                                  'match-2', guild, client)
        monkeypatch.setattr('replay_video.available', lambda: False)
        for match_id, expected in (('match-2', 'is in its thread'), ('match-1', "can't be made")):
            other = server.messages[(await old_recap(client, match_id)).id]
            state = await server.click(SAM, other, 'shooty:replay')
            await server.until(lambda: state['followups'], "the answer")
            assert expected in text_of(state['followups'][0])
            assert state['followups'][0]['flags'] & 64


@pytest.mark.parametrize('bit', [35, 38], ids=['create threads', 'write in threads'])
async def test_without_permission_the_videos_are_still_made(server, long_match, videos, finish, bit,
                                                            monkeypatch):
    monkeypatch.setattr(replay_posts, '_no_threads', set())
    server.denied = 1 << bit
    async with long_match() as client:
        await settle(await finish(client, 'match-2'))
        card = server.visible()[-1]
        assert not server.threads and 'Rounds to watch' in text_of(card)
        assert len(videos.made) == 25

        # The button brings a card for everyone, with the way to every round.
        state = await server.click(SAM, card, 'shooty:replay')
        await server.until(lambda: state['deleted'], "the card")
        opened = server.visible()[-1]
        assert str(opened['message_reference']['message_id']) == card['id'] and not state['followups']
        await server.click(ALEX, opened, 'rep:round', ['7'])
        await server.until(lambda: 'round-7.mp4' in media(opened), "round 7")
        assert len(videos.made) == 25 and not server.threads


async def test_a_card_that_cannot_open_is_only_said_to_who_asked(server, long_match, monkeypatch):
    monkeypatch.setattr('replay_view.build_replay_message', AsyncMock(side_effect=OSError('disk')))
    server.denied = 1 << 35
    async with long_match() as client:
        recap = server.messages[(await old_recap(client)).id]
        state = await server.click(SAM, recap, 'shooty:replay')
        await server.until(lambda: state['followups'], "the apology")
        assert state['followups'][0]['flags'] & 64 and server.visible() == [recap]
        assert "Couldn't open the rounds" in text_of(state['followups'][0])


async def test_a_round_that_fails_is_left_out(server, long_match, videos, finish):
    videos.render = staticmethod(
        lambda replay, story, cast: None if story.number in (1, 8) else tiny_video())
    async with long_match() as client:
        await settle(await finish(client, 'match-2'))
        recap = next(filter(is_recap, server.visible()))
        assert sum(thread_rounds(server, recap), []) == [
            n for n in range(1, 27) if n not in (1, 5, 8)]


async def test_a_deleted_thread_does_not_stop_the_videos(server, long_match, videos, finish):
    videos.render = staticmethod(lambda replay, story, cast: tiny_video(MB))
    async with long_match() as client:
        tracker = await finish(client, 'match-2')
        recap = server.visible()[-1]
        await server.until(lambda: server.in_thread(recap), "the first rounds")
        server.fail_next.append(('POST', 404))
        await settle(tracker)
        assert 0 < len(server.in_thread(recap)) < 4 and len(videos.made) == 25
        assert replay_posts.rounds_link('match-2', client.get_guild(GUILD)) is None


async def test_a_lost_message_is_made_up_for(server, long_match, videos, finish, monkeypatch):
    """The connection breaks once. The rest follows later, nothing twice."""
    videos.render = staticmethod(lambda replay, story, cast: tiny_video(MB))
    send, calls = discord.Thread.send, []

    async def flaky(thread, **message):
        calls.append(thread)
        if len(calls) == 2:
            raise aiohttp.ServerDisconnectedError()
        return await send(thread, **message)
    monkeypatch.setattr(discord.Thread, 'send', flaky)
    async with long_match() as client:
        await settle(await finish(client, 'match-2'))
        recap = next(filter(is_recap, server.visible()))
        assert len(server.in_thread(recap)) == 1 and len(videos.made) == 25
        await replay_posts.finish(client)
        assert sum(thread_rounds(server, recap), []) == [n for n in range(1, 27) if n != 5]
        assert len(videos.made) == 25
        posts = len(server.messages)
        await replay_posts.finish(client)
        assert len(server.messages) == posts


async def test_a_thread_that_takes_no_more_is_left_alone(server, long_match, videos, finish):
    videos.render = staticmethod(lambda replay, story, cast: tiny_video(MB))
    async with long_match() as client:
        tracker = await finish(client, 'match-2')
        recap = server.visible()[-1]
        await server.until(lambda: server.in_thread(recap), "the first rounds")
        server.fail_next.append(('POST', 403))
        await settle(tracker)
        posts = len(server.messages)
        await replay_posts.finish(client)
        assert len(server.messages) == posts and len(videos.made) == 25


async def test_a_thread_that_takes_nothing_is_not_called_full(server, long_match, videos, finish):
    """Its button led to an empty thread for good."""
    async with long_match() as client:
        guild, recap = client.get_guild(GUILD), await old_recap(client)
        send, discord.Thread.send = discord.Thread.send, AsyncMock(
            side_effect=discord.Forbidden(MagicMock(status=403), 'Missing Permissions'))
        try:
            await replay_posts.follow([recap], 'match-2', guild, client, highlights=False)
        finally:
            discord.Thread.send = send
        assert len(server.threads) == 1 and replay_posts.rounds_link('match-2', guild) is None
        await replay_posts.follow([recap], 'match-2', guild, client, highlights=False)
        assert len(sum(thread_rounds(server, server.messages[recap.id]), [])) == 25


@pytest.mark.parametrize('posted, days, kept', [(0, 0, True), (0, 2, False), (12, 0, True), (12, 2, True)])
async def test_a_thread_is_not_tried_for_ever(server, long_match, videos, monkeypatch, posted, days, kept):
    """Every try makes and uploads the rounds again."""
    refused = AsyncMock(side_effect=discord.HTTPException(MagicMock(status=400), 'no'))
    monkeypatch.setattr(discord.Thread, 'send', refused)
    async with long_match() as client:
        recap = await old_recap(client)
        server.open_thread(CHANNEL, recap.id, {'name': 'gg'})
        monkeypatch.setattr(replay_posts, 'snowflake_time',
                            lambda _: discord.utils.utcnow() - timedelta(days=days))
        replay_store.save_thread(client.db, replay_store.Thread(
            'match-2', GUILD, recap.id, posted, False))
        for _ in range(3):
            await replay_posts.finish(client)
        assert refused.await_count == (1 if days else 3)
        left = replay_store.thread_of(client.db, 'match-2', GUILD)
        assert bool(left) is kept and (not left or (left.posted, left.done) == (posted, days > 0))


async def test_the_rounds_to_watch_get_a_second_chance(server, long_match, videos, monkeypatch):
    monkeypatch.setattr(replay_posts, 'AGAIN_SECONDS', 0)
    reply, calls = discord.Message.reply, []

    async def flaky(message, **card):
        calls.append(card)
        if len(calls) == 1:
            raise aiohttp.ServerDisconnectedError()
        return await reply(message, **card)
    monkeypatch.setattr(discord.Message, 'reply', flaky)
    async with long_match() as client:
        recap = await old_recap(client)
        await replay_posts.follow([recap], 'match-2', client.get_guild(GUILD), client)
        card, = [m for m in server.visible() if 'Rounds to watch' in text_of(m)]
        assert len(calls) == 2 and server.uploads[int(card['id'])]


async def test_a_deleted_threads_recap_can_open_another(server, long_match, videos):
    async with long_match() as client:
        guild, recap = client.get_guild(GUILD), await old_recap(client)
        await replay_posts.follow([recap], 'match-2', guild, client)
        post = server.messages[recap.id]
        assert rounds_button(post)['url'].endswith(link_to(post))
        gone = server.threads.pop(recap.id)
        await server.dispatch('THREAD_DELETE', {k: gone[k] for k in ('id', 'guild_id', 'parent_id', 'type')})
        await server.until(lambda: 'custom_id' in rounds_button(post), "the button")
        assert replay_posts.rounds_link('match-2', guild) is None
        state = await server.click(SAM, post, 'shooty:replay')
        await server.until(lambda: state['followups'], "the way there")
        await server.until(lambda: 'url' in rounds_button(post), "the link")
        assert rounds_button(post)['url'].endswith(link_to(post)) and len(server.threads) == 1
        await idle()


async def test_nothing_is_posted_when_nothing_can_be_made(server, long_match, videos, finish):
    videos.render = staticmethod(lambda *_: None)
    async with long_match() as client:
        await settle(await finish(client, 'match-2'))
        assert not server.threads and is_recap(server.visible()[-1])


@pytest.mark.parametrize('by', ['finish', 'follow'])
async def test_a_restart_finishes_the_videos_and_the_thread(server, long_match, videos, finish, by):
    gate = asyncio.Event()

    async def render(replay, story, cast):
        if 14 < story.number < ROUNDS - 1:          # the last two are the ones to watch
            await gate.wait()
        return tiny_video(MB)
    videos.render = staticmethod(render)
    async with long_match() as client:
        tracker = await finish(client, 'match-2')
        recap = server.visible()[-1]
        await server.until(lambda: server.in_thread(recap), "the first rounds")
        await asyncio.sleep(.2)
    await asyncio.gather(*tracker._background_tasks, return_exceptions=True)
    posted, others = sum(thread_rounds(server, recap), []), server.visible()
    assert posted and posted[-1] < 15 and not studio._running and not studio._free
    gate.set()
    videos.made.clear()
    async with long_match() as client:
        if by == 'finish':
            await replay_posts.finish(client)
        else:
            message = await client.get_channel(CHANNEL).fetch_message(int(recap['id']))
            await replay_posts.follow([message], 'match-2', message.guild, client, highlights=False)
        assert sum(thread_rounds(server, recap), []) == [n for n in range(1, 27) if n != 5]
        headings = [t for t in map(text_of, server.in_thread(recap)) if t.startswith('### ')]
        assert [t.split('\n')[0] for t in headings] == ['### First half', '### Second half',
                                                        '### Overtime']
        assert server.visible() == others
        await Filler(client).fill()
        replay = await valorant_client.get_replay('match-2')
        cast = cast_for(replay, client.guilds[0], client)
        assert all(videos.library.has('match-2', title('match-2', n, cast)) for n in range(1, 27) if n != 5)
        # Only what was missing, and the two rounds of the other match.
        assert sorted(videos.made) == [1, 2, *range(15, ROUNDS - 1)]


@pytest.mark.parametrize('cut', ['before the thread', 'before the rounds to watch'])
async def test_a_restart_costs_a_recap_none_of_its_rounds(server, long_match, videos, finish,
                                                          monkeypatch, cut):
    back, lead_there = asyncio.Event(), replay_posts._lead_there

    async def render(*_):
        await back.wait()
        return tiny_video(MB)

    async def lead(*args):
        await back.wait()
        await lead_there(*args)
    if cut == 'before the thread':
        videos.render = staticmethod(render)
    else:
        monkeypatch.setattr(replay_posts, '_lead_there', lead)
    async with long_match() as client:
        posts = await finish(client, 'match-2')
        recap, before = server.visible()[-1], len(server.visible())
        if cut != 'before the thread':
            await server.until(lambda: server.threads, "the thread")
        await asyncio.sleep(.1)
    for task in posts._background_tasks:
        task.cancel()
    await asyncio.gather(*posts._background_tasks, return_exceptions=True)
    assert len(server.visible()) == before and not server.in_thread(recap)
    back.set()
    for _ in range(2):
        async with long_match() as client:
            posts = recap_posts.RecapPosts(client)
            await posts.resume()
            while posts._background_tasks:
                await settle(posts)
            await replay_posts.finish(client)
        assert len(server.visible()) == before + 1
        assert 'Rounds to watch' in text_of(server.visible()[-1])
        assert sum(thread_rounds(server, recap), []) == [n for n in range(1, 27) if n != 5]
        assert rounds_button(recap)['url'].endswith(link_to(recap))
        server.once.clear()


@pytest.mark.skipif(not shutil.which('ffmpeg') or not shutil.which('ffprobe'),
                    reason='ffmpeg is not installed')
async def test_real_videos_from_real_workers(server, played, videos, finish, tmp_path, monkeypatch):
    """Nothing stands in for the drawing, the encoding or the processes here."""
    monkeypatch.setattr('config.DATA_DIR', str(tmp_path))
    monkeypatch.setattr(studio, '_start', Worker.start)
    save_art(tmp_path / 'replay_assets')
    async with played() as client:
        await settle(await finish(client))
        recap = next(filter(is_recap, server.visible()))
        assert thread_rounds(server, recap) == [[1, 2]]
        for name, data in server.uploads[int(server.in_thread(recap)[0]['id'])].items():
            (tmp_path / name).write_bytes(data)
            found = json.loads(subprocess.run(
                ['ffprobe', '-v', 'error', '-show_entries', 'stream=codec_name,width', '-of', 'json',
                 str(tmp_path / name)], capture_output=True, check=True).stdout)
            assert [(s['codec_name'], s.get('width')) for s in found['streams']] == [
                ('h264', 1280), ('aac', None)]
        pids = [w._process.pid for w, _ in studio._free]
        assert pids
    for pid in pids:
        with pytest.raises(ProcessLookupError):
            os.kill(pid, 0)
    assert not list((videos.library.root / '.work').iterdir())

"""A match's videos, end to end: made after a recap, posted in its thread, kept."""

import asyncio
import contextlib
import json
import os
import shutil
import subprocess

import pytest

import replay_posts
from replay_filler import Filler
from replay_library import title
from replay_studio import Worker, studio
from replay_view import cast_for
from tests.e2e.fake_discord import CHANNEL, FITNESS, GUILD, text_of, walk
from tests.e2e.test_queue import (ALEX, MING, SAM, finish, launch, media,  # noqa: F401
                                  played, server, videos)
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

        # The rounds to watch come first, and point to it. They were made first.
        card = server.visible()[-1]
        assert 'Rounds to watch' in text_of(card) and int(card['id']) < int(posts[0]['id'])
        link, = (c for c in walk(card['components']) if c.get('url'))
        assert link['url'].endswith(f"/channels/{GUILD}/{thread['id']}")
        watched = [int(name[6:-4]) for name in server.uploads[int(card['id'])]]
        assert watched and videos.made[:len(watched)] == watched
        assert sorted(videos.made) == [n for n in range(1, 27) if n != 5]   # each once

        # From now on whatever anyone opens is there at once.
        state = await server.click(SAM, card, 'replay-any', ['7'])
        await server.until(lambda: state['followups'], "round 7")
        assert 'round-7.mp4' in media(state['followups'][0]) and len(videos.made) == 25


async def test_two_channels_get_a_thread_each_from_the_same_videos(server, long_match, videos):
    async with long_match() as client:
        recaps = [await client.get_channel(c).send('recap') for c in (CHANNEL, FITNESS)]
        await replay_posts.follow(recaps, 'match-2', recaps[0].guild, client)
        first, second = (thread_rounds(server, server.messages[r.id]) for r in recaps)
        assert first == second and len(sum(first, [])) == 25
        assert len(videos.made) == 25


@pytest.mark.parametrize('bit', [35, 38], ids=['create threads', 'write in threads'])
async def test_without_permission_the_videos_are_still_made(server, long_match, videos, finish, bit,
                                                            monkeypatch):
    monkeypatch.setattr(replay_posts, '_no_threads', set())
    server.denied = 1 << bit
    async with long_match() as client:
        await settle(await finish(client, 'match-2'))
        card = server.visible()[-1]
        assert not server.threads and 'Rounds to watch' in text_of(card)
        assert not any(c.get('url') for c in walk(card['components']))
        assert len(videos.made) == 25


async def test_a_round_that_fails_is_left_out(server, long_match, videos, finish):
    videos.render = staticmethod(
        lambda replay, story, cast: None if story.number in (1, 8) else tiny_video())
    async with long_match() as client:
        await settle(await finish(client, 'match-2'))
        recap = next(m for m in server.visible() if m['embeds'])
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


async def test_nothing_is_posted_when_nothing_can_be_made(server, long_match, videos, finish,
                                                          monkeypatch):
    videos.render = staticmethod(lambda *_: None)
    monkeypatch.setattr('replay_view.replay_chart.render_moment', lambda *_: None)
    async with long_match() as client:
        await settle(await finish(client, 'match-2'))
        assert not server.threads and server.visible()[-1]['embeds']


async def test_a_restart_finishes_the_videos_but_not_the_thread(server, long_match, videos, finish):
    gate = asyncio.Event()

    async def render(replay, story, cast):
        if 14 < story.number < ROUNDS:              # the last one is the one to watch
            await gate.wait()
        return tiny_video(MB)
    videos.render = staticmethod(render)
    async with long_match() as client:
        tracker = await finish(client, 'match-2')
        recap = server.visible()[-1]
        await server.until(lambda: server.in_thread(recap), "the first rounds")
        await asyncio.sleep(.2)
    await asyncio.gather(*tracker._background_tasks, return_exceptions=True)
    posts, before = len(server.in_thread(recap)), len(server.messages)
    assert not studio._running and not studio._free
    gate.set()
    videos.made.clear()
    async with long_match() as client:
        await Filler(client).fill()
        replay = await valorant_client.get_replay('match-2')
        cast = cast_for(replay, client.guilds[0], client)
        assert all(videos.library.has('match-2', title(n, cast)) for n in range(1, 27) if n != 5)
        # Only what was missing, and the two rounds of the other match.
        assert sorted(videos.made) == [1, 2, *range(15, ROUNDS)]
        assert len(server.in_thread(recap)) == posts and len(server.messages) == before


@pytest.mark.skipif(not shutil.which('ffmpeg') or not shutil.which('ffprobe'),
                    reason='ffmpeg is not installed')
async def test_real_videos_from_real_workers(server, played, videos, finish, tmp_path, monkeypatch):
    """Nothing stands in for the drawing, the encoding or the processes here."""
    monkeypatch.setattr('config.DATA_DIR', str(tmp_path))
    monkeypatch.setattr(studio, '_start', Worker.start)
    save_art(tmp_path / 'replay_assets')
    async with played() as client:
        await settle(await finish(client))
        recap = next(m for m in server.visible() if m['embeds'])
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

"""The reel of a night: it joins the recap of the night by itself, once."""

import asyncio
import shutil

import pytest

import night_reel
import replay_store
from replay_library import Library
from replay_studio import Worker, studio
from tests.e2e.fake_discord import GUILD, text_of, walk
from tests.e2e.test_queue import ALEX, MING, PEOPLE, launch, server, settled  # noqa: F401
from tests.e2e.test_sessions import ago, both_in, labels, played, playing  # noqa: F401
from tests.replays import FakeWorker, raw_match, save_art, tiny_video

ACE = ('red', *[(10 + 2 * k, 'red0', f'blue{k}') for k in range(5)])
FOUR = ('red', *[(10 + 2 * k, 'red1', f'blue{k}') for k in range(4)], (30, 'red2', 'blue4'))
QUIET = ('red', *[(10 + 20 * k, f'red{k}', f'blue{k}') for k in range(5)])


@pytest.fixture
async def reels(tmp_path, monkeypatch):
    """The reels that were asked for, each as who does what in which match.
    ``reels.render`` makes them."""
    class Reels(list):
        @staticmethod
        def render(clips):
            return tiny_video()
    made = Reels()

    async def start(folder):
        def render(clips):
            made.append([(moment.match, moment.who, moment.kills) for _, moment in clips])
            return made.render(clips)
        return FakeWorker(folder, render)
    monkeypatch.setattr(studio, 'library', Library(tmp_path / 'videos', cap=10 ** 9, free=0))
    monkeypatch.setattr(studio, '_start', start)
    monkeypatch.setattr(studio, 'workers', 4)
    monkeypatch.setattr('replay_video.available', lambda: True)
    monkeypatch.setattr(night_reel, 'AGAIN_SECONDS', .05)
    return made


def seen(client, number, *rounds):
    """What happened in the rounds of a match."""
    name = f'tonight-{number}'
    replay_store.record(client.db, name, raw_match(*rounds, match_id=name))


def reel_in(message):
    """The reel on a message: its file and what is said about it."""
    items = [item for part in walk(message['components']) for item in part.get('items') or ()
             if night_reel.FILENAME in item['media']['url']]
    return [item['description'] for item in items]


async def evening(server, client, *rounds):                  # noqa: F811
    """Two matches, and the recap of them."""
    await both_in(server)
    for number, minutes in ((1, 220), (2, 180)):
        played(client, number, minutes)
    seen(client, 1, *rounds)
    seen(client, 2, QUIET)
    await client.nights.check(client.get_guild(GUILD))
    return server.visible()[-1]


async def done(client):
    """Wait for whatever a night's reel is still at."""
    for _ in range(500):
        if not (client.nights._reels._making or client.nights._reels._resuming):
            return
        await asyncio.sleep(.01)
    raise AssertionError("still making a reel")


async def test_a_reel_joins_the_recap(server, playing, reels):               # noqa: F811
    async with playing() as client:
        recap = await evening(server, client, ACE, FOUR, QUIET)
        before = list(server.uploads[int(recap['id'])])
        assert 'Session recap' in text_of(recap)
        await server.until(lambda: reel_in(recap), "the reel", timeout=5)
        await done(client)
        assert reels == [[('tonight-1', ALEX, 4), ('tonight-1', MING, 5)]]
        words, = reel_in(recap)
        assert words.splitlines()[-1] == f'{PEOPLE[MING]}: Ace in 8 seconds on Testmap'
        assert 'red0' not in words
        # Everything that was there stays, and the buttons are still last.
        assert list(server.uploads[int(recap['id'])]) == [*before, night_reel.FILENAME]
        assert labels(recap) == ['1. Ascent', '2. Ascent', 'My stats', 'Face-off']
        card, = recap['components']
        gallery, rows = 12, 1
        kinds = [part['type'] for part in card['components']]
        assert kinds[-2 - kinds.count(rows):] == [gallery, gallery] + [rows] * kinds.count(rows)
        assert len(server.visible()) == 2 and not server.rejections
    async with playing() as client:                         # and a restart changes nothing
        await client.nights.check(client.get_guild(GUILD))
        await done(client)
        assert len(reels) == 1 and len(reel_in(recap)) == 1


async def test_a_night_with_nothing_special_has_none(server, playing, reels):    # noqa: F811
    async with playing() as client:
        recap = await evening(server, client, QUIET)
        await done(client)
        assert not reels and not reel_in(recap)


async def test_a_reel_can_be_turned_off(server, playing, reels, monkeypatch):    # noqa: F811
    monkeypatch.setattr('config.RECAP_ROUNDS', False)
    async with playing() as client:
        recap = await evening(server, client, ACE)
        await done(client)
        assert not reels and not reel_in(recap)


async def test_what_a_restart_cut_short_is_made_up_for(server, playing, reels):  # noqa: F811
    reels.render = lambda clips: None
    async with playing() as client:
        recap = await evening(server, client, ACE)
        await done(client)
        assert len(reels) == 2 and not reel_in(recap)       # it was tried twice
    reels.render = lambda clips: tiny_video()
    async with playing() as client:
        guild = client.get_guild(GUILD)
        await client.nights.check(guild)
        await server.until(lambda: reel_in(recap), "the reel", timeout=5)
        await client.nights.check(guild)
        await done(client)
        assert len(reels) == 3 and len(server.visible()) == 2


async def test_a_reel_waits_for_discord(server, playing, reels):             # noqa: F811
    async with playing() as client:
        def render(clips):
            server.fail_next.append(('PATCH', 503))
            return tiny_video()
        reels.render = render
        recap = await evening(server, client, ACE)
        await server.until(lambda: reel_in(recap), "the reel", timeout=5)
        await done(client)
        assert len(reels) == 1 and len(reel_in(recap)) == 1


async def test_the_reel_goes_with_its_recap(server, playing, reels):         # noqa: F811
    async with playing() as client:
        old = await evening(server, client, ACE)
        await server.until(lambda: reel_in(old), "the reel")
        played(client, 3, 21, (13, 2))
        seen(client, 3, FOUR)
        await server.typed(MING, '$stend')
        await server.until(lambda: 'Session recap: 3 wins' in text_of(server.visible()[-1]), "all of it")
        new = server.visible()[-1]
        await server.until(lambda: reel_in(new), "its reel")
        await done(client)
        await settled(client)
        assert old not in server.visible()
        assert [len(clips) for clips in reels] == [1, 2]


async def test_a_reel_still_being_made_for_an_old_recap_is_dropped(server, playing, reels):  # noqa: F811
    first, second = tiny_video(size=80, fill=b'1'), tiny_video(size=80, fill=b'2')
    release = asyncio.Event()

    async def render(clips):
        if len(reels) == 1:
            await release.wait()
            return first
        return second
    reels.render = render
    async with playing() as client:
        old = await evening(server, client, ACE)
        await server.until(lambda: len(reels) == 1, "the first reel is being made", timeout=5)
        played(client, 3, 21, (13, 2))
        seen(client, 3, FOUR)
        await server.typed(MING, '$stend')
        await server.until(lambda: 'Session recap: 3 wins' in text_of(server.visible()[-1]), "all of it")
        new = server.visible()[-1]
        await server.until(lambda: reel_in(new), "its reel", timeout=5)
        tried = [path for method, path in server.requests if method == 'PATCH' and old['id'] in path]
        release.set()
        await done(client)
        await asyncio.sleep(.1)
        assert server.uploads[int(new['id'])][night_reel.FILENAME] == second
        assert len(reel_in(new)) == 1 and old not in server.visible()
        assert tried == [path for method, path in server.requests
                         if method == 'PATCH' and old['id'] in path]


async def test_no_reel_for_a_recap_that_is_gone(server, playing, reels):     # noqa: F811
    async with playing() as client:
        def render(clips):
            del server.messages[int(server.visible()[-1]['id'])]
            return tiny_video()
        reels.render = render
        await evening(server, client, ACE)
        await done(client)
        assert len(reels) == 1 and len(server.visible()) == 1


@pytest.mark.skipif(not shutil.which('ffmpeg'), reason='ffmpeg is not installed')
async def test_a_real_reel_from_a_real_worker(server, playing, reels, tmp_path, monkeypatch):  # noqa: F811
    """Nothing stands in for the drawing, the encoding or the process here."""
    monkeypatch.setattr('config.DATA_DIR', str(tmp_path))
    monkeypatch.setattr(studio, '_start', Worker.start)
    save_art(tmp_path / 'replay_assets')
    async with playing() as client:
        recap = await evening(server, client, ACE)
        await server.until(lambda: reel_in(recap), "the reel", timeout=120)
        video = server.uploads[int(recap['id'])][night_reel.FILENAME]
        assert video[4:8] == b'ftyp' and len(video) > 50_000
        assert [path.name for path in studio.library.root.iterdir()] == ['.work']  # it isn't kept

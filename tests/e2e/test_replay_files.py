"""A match's replay file comes after its rounds were posted: the videos in the thread and
under the recap are made again and take the places of the old ones."""

import asyncio

import discord
import pytest

import config
import replay_posts
import replay_renew
import replay_store
import stage_video
from database import database_manager
from stage_recording import recordings
from tests.e2e.fake_discord import GUILD
from tests.e2e.test_queue import finish, launch, played, server, videos  # noqa: F401
from tests.e2e.test_round_videos import long_match, settle, thread_rounds  # noqa: F401
from tests.replays import tiny_video

SMALL, LARGE = 2_500_000, 4_600_000


@pytest.fixture
def files(monkeypatch, tmp_path):
    """Replay files that came, by match. Videos of these are different ones."""
    monkeypatch.setattr(config, 'DATA_DIR', str(tmp_path))
    monkeypatch.setattr(stage_video, 'available', lambda name: True)
    came = set()
    monkeypatch.setattr(recordings, 'has', came.__contains__)
    return came


@pytest.fixture
def posted(server, long_match, videos, finish, files):                      # noqa: F811
    """Both the recap's card and the thread are there, with guessed movement."""
    videos.size = {False: LARGE, True: LARGE}

    def render(replay, story, cast):
        real = 'match-2' in files
        return tiny_video(videos.size[real], b'R' if real else b'g')
    videos.render = staticmethod(render)

    class Posted:
        def __init__(self):
            self.run = long_match()

        async def __aenter__(self):
            client = await self.run.__aenter__()
            tracker = await finish(client, 'match-2')
            self.recap = server.visible()[-1]
            await settle(tracker)
            self.card = server.visible()[-1]
            return client

        async def __aexit__(self, *error):
            return await self.run.__aexit__(*error)

        def shows(self):
            """What is in every message with rounds: b'R' for the real ones."""
            there = [self.card, *server.in_thread(self.recap)]
            return {int(m['id']): {name: data[-1:] for name, data in server.uploads[int(m['id'])].items()} for m in there}
    return Posted()


async def came(client, files):                                              # noqa: F811
    files.add('match-2')
    replay_store.add_recording(database_manager, 'match-2')
    await replay_renew.renew(client)


async def test_the_real_videos_take_the_places_of_the_old_ones(server, posted, files, videos):    # noqa: F811
    async with posted as client:
        before, texts = posted.shows(), [m['components'] for m in server.in_thread(posted.recap)]
        assert {kind for shown in before.values() for kind in shown.values()} == {b'g'}
        pings, made = len(server.pings), len(videos.made)
        await came(client, files)
        after = posted.shows()
        assert [(k, list(v)) for k, v in after.items()] == [(k, list(v)) for k, v in before.items()]
        assert {kind for shown in after.values() for kind in shown.values()} == {b'R'}
        assert len(server.pings) == pings                   # nobody was notified
        now = [m['components'] for m in server.in_thread(posted.recap)]
        assert len(now) == len(texts) and now[0][0]['components'][0]['content'].startswith('### First half')
        # What somebody watches is what is under the recap, so that is made first.
        watched = sorted(int(name[6:-4]) for name in after[int(posted.card['id'])])
        assert sorted(videos.made[made:made + len(watched)]) == watched
        assert not replay_store.late_recordings(database_manager) and not replay_posts._posting
        await replay_renew.renew(client)
        assert len(videos.made) == made + 25                # and that was it


async def test_larger_videos_go_into_more_messages(server, posted, files, videos):     # noqa: F811
    videos.size[False] = SMALL
    async with posted as client:
        old = thread_rounds(server, posted.recap)
        assert max(map(len, old)) == 3
        await came(client, files)
        new = thread_rounds(server, posted.recap)
        assert max(map(len, new)) == 2 and sum(new, []) == sum(old, []) == [n for n in range(1, 27) if n != 5]
        assert {kind for shown in posted.shows().values() for kind in shown.values()} == {b'R'}
        saved = replay_store.thread_of(database_manager, 'match-2', GUILD)
        assert saved.done and saved.posted == 26


async def test_it_waits_while_the_match_is_still_being_posted(posted, files):
    async with posted as client:
        before = posted.shows()
        replay_posts._posting['match-2', GUILD] = asyncio.get_running_loop().create_future()
        await came(client, files)
        assert posted.shows() == before and replay_store.late_recordings(database_manager)
        del replay_posts._posting['match-2', GUILD]
        await replay_renew.renew(client)                    # as every ten minutes, and after a restart
        assert posted.shows() != before and not replay_store.late_recordings(database_manager)


async def test_an_error_is_made_up_for_later(server, posted, files, monkeypatch):      # noqa: F811
    async with posted as client:
        server.fail_next = [('PATCH', 400)]
        await came(client, files)
        assert replay_store.late_recordings(database_manager)
        await replay_renew.renew(client)
        assert {kind for shown in posted.shows().values() for kind in shown.values()} == {b'R'}
        # But not for ever.
        replay_store.add_recording(database_manager, 'match-2')
        monkeypatch.setattr(replay_renew, 'GIVE_UP_SECONDS', -1)
        server.fail_next = [('PATCH', 400)]
        await replay_renew.renew(client)
        assert not replay_store.late_recordings(database_manager)


async def test_what_was_deleted_stays_deleted(server, posted, files):       # noqa: F811
    async with posted as client:
        card = await client.get_channel(int(posted.card['channel_id'])).fetch_message(int(posted.card['id']))
        await card.delete()
        thread = server.in_thread(posted.recap)
        await came(client, files)
        assert int(posted.card['id']) not in server.messages
        assert [m['id'] for m in server.in_thread(posted.recap)] == [m['id'] for m in thread]
        assert not replay_store.late_recordings(database_manager)


async def test_a_match_nobody_posted_and_a_map_without_3d_are_left_alone(posted, files, monkeypatch):
    async with posted as client:
        before = posted.shows()
        replay_store.add_recording(database_manager, 'never-posted')
        monkeypatch.setattr(stage_video, 'available', lambda name: False)
        await came(client, files)
        assert posted.shows() == before and not replay_store.late_recordings(database_manager)


async def test_an_archived_thread_is_opened_for_it(posted, files, monkeypatch):
    async with posted as client:
        opened = []

        async def edit(self, **how):
            opened.append(how)
            self.archived = False
        existing = replay_posts._existing

        async def archived(saved, guild):
            thread = await existing(saved, guild)
            thread.archived = True
            return thread
        monkeypatch.setattr(replay_posts, '_existing', archived)
        monkeypatch.setattr(discord.Thread, 'edit', edit)
        await came(client, files)
        assert opened == [{'archived': False}]
        assert {kind for shown in posted.shows().values() for kind in shown.values()} == {b'R'}

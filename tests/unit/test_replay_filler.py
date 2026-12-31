"""Filling the library in idle time: which matches, for whom, and when it stops."""

from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

import database
import replay_filler
import replay_store
import replay_video
import replay_view
from replay_filler import Filler
from replay_library import Library, title
from replay_studio import IDLE, Studio
from round_replay import stories
from tests.replays import FakeWorker, raw_match, tiny_video

MING, ALEX, SAM = 1, 2, 3
START = 1_766_300_000


@pytest.fixture
async def world(tmp_path, monkeypatch):
    """A database with Ming (red0), Alex (red1) and Sam (blue0) linked, a server
    they are all in, and a studio that makes videos at once."""
    db = database.DatabaseManager(str(tmp_path / 'fill.db'))
    monkeypatch.setattr(replay_filler, 'database_manager', db)
    monkeypatch.setattr(replay_view, 'database_manager', db)
    monkeypatch.setattr(replay_video, 'available', lambda: True)
    for uid, puuid in ((MING, 'red0'), (ALEX, 'red1'), (SAM, 'blue0')):
        db.link_valorant_account(uid, f'riot{uid}', 'NA1', puuid)

    class World:
        made = []
        fails = set()           # numbers of rounds that can't be made
        sessions = 0

    def render(replay, story, cast):
        World.made.append((replay['map'], story.number, cast.names[0]))
        return None if story.number in World.fails else tiny_video(1000)

    async def start(folder):
        return FakeWorker(folder, render)
    World.made, World.fails = [], set()
    World.db = db
    World.library = Library(tmp_path / 'videos', cap=10 ** 9, free=0)
    World.studio = Studio(World.library, 4, start)
    World.client = SimpleNamespace(
        guilds=[server(Ming=MING, Alex=ALEX, Sam=SAM)],
        count_active_sessions=lambda: World.sessions)
    World.filler = Filler(World.client, World.studio)
    yield World
    await World.studio.close()


def server(**members):
    people = {uid: SimpleNamespace(display_name=name) for name, uid in members.items()}
    return SimpleNamespace(get_member=people.get)


def play(world, match_id, day, where='Testmap', rounds=2, cached=False):
    """A match on ``day``, as a saved replay or only as Henrik's full answer."""
    match = raw_match(*[('red', (5, 'red0', 'blue0'))] * rounds, ('blue',), match_id=match_id)
    match['metadata'].update(map=where, game_start=START + day * 86_400)
    if cached:
        world.db.store_match(match_id, match)
    else:
        replay_store.record(world.db, match_id, match)
    return START + day * 86_400


async def test_newest_first_then_nothing_left_to_do(world):
    play(world, 'old', 1, 'Old')
    play(world, 'new', 3, 'New')
    play(world, 'mid', 2, 'Mid')
    assert await world.filler.fill() == 6
    assert [made[:2] for made in world.made] == [
        ('New', 1), ('New', 2), ('Mid', 1), ('Mid', 2), ('Old', 1), ('Old', 2)]
    assert await world.filler.fill() == 0 and len(world.made) == 6


async def test_only_what_a_restart_left_out_is_made(world):
    play(world, 'm1', 1, rounds=5)
    await world.filler.fill()
    for file in list(world.library.root.glob('*/m1/*'))[:2]:
        file.unlink()
    world.made.clear()
    again = Filler(world.client, world.studio)
    assert await again.fill() == 2 and len(world.made) == 2


async def test_a_cached_match_is_enough_and_does_not_count_as_used(world):
    play(world, 'm1', 1, cached=True)

    def touched():
        with world.db._lock:
            conn = world.db._get_connection()
            try:
                return conn.execute('SELECT last_accessed FROM henrik_matches').fetchone()[0]
            finally:
                conn.close()
    before = touched()
    assert await world.filler.fill() == 2 and touched() == before
    assert replay_store.is_current(world.db, 'm1')      # and its replay is kept from now on


async def test_it_stops_where_the_library_is_full(world, monkeypatch):
    monkeypatch.setattr(replay_filler, 'ROUND_BYTES', 1000)
    world.library._cap = 4500
    for day in range(1, 6):
        play(world, f'm{day}', day, f'Map{day}')
    assert await world.filler.fill() == 4
    assert {made[0] for made in world.made} == {'Map5', 'Map4'}
    for _ in range(3):
        assert await world.filler.fill() == 0           # and doesn't keep trying the next
    assert len(world.made) == 4
    play(world, 'm6', 6, 'Map6')                        # a newer one takes the oldest's place
    assert await world.filler.fill() == 2
    kept = {p.name for p in world.library.root.glob('[!.]*/*')}
    assert kept == {'m6', 'm5'}
    assert await world.filler.fill() == 0


async def test_a_match_counts_as_used_when_it_was_played(world):
    start = play(world, 'm1', 1)
    await world.filler.fill()
    folder, = world.library.root.glob('*/m1')
    assert folder.stat().st_mtime == start


async def test_a_match_that_cannot_be_made_is_not_tried_for_ever(world, monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(replay_filler, 'time', SimpleNamespace(monotonic=lambda: clock[0]))
    play(world, 'bad', 2, rounds=3)
    play(world, 'good', 1, 'Good', rounds=1)
    world.db.store_match('junk', {'metadata': {'mode': 'Competitive'}, 'rounds': 'what'})
    world.fails.add(3)
    assert await world.filler.fill() == 3
    tries = len(world.made)
    assert await world.filler.fill() == 0 and len(world.made) == tries
    clock[0] += replay_filler.RETRY_SECONDS + 1
    world.fails.clear()
    assert await world.filler.fill() == 1


async def test_a_match_belongs_to_servers_with_two_of_its_players(world):
    world.client.guilds = [server(Ming=MING), server(Mingo=MING, Al=ALEX), server(Sammy=SAM, M=MING),
                           server()]
    play(world, 'm1', 1, rounds=1)
    assert await world.filler.fill() == 2
    assert sorted(name for _, _, name in world.made) == ['M', 'Mingo']


async def test_servers_with_the_same_names_share_a_video(world):
    world.client.guilds = [server(Ming=MING, Alex=ALEX), server(Ming=MING, Alex=ALEX)]
    play(world, 'm1', 1, rounds=1)
    assert await world.filler.fill() == 1


async def test_a_match_with_one_linked_player_is_left_for_when_somebody_asks(world):
    world.client.guilds = [server(Ming=MING)]
    play(world, 'm1', 1)
    assert await world.filler.fill() == 0 and not world.made


async def test_new_names_replace_old_videos_but_not_another_servers(world):
    play(world, 'm1', 1, rounds=1)
    await world.filler.fill()
    alone = server(Solo=MING)                   # too few for its own, but somebody asked
    replay = replay_store.load(world.db, 'm1')
    cast = replay_view.cast_for(replay, alone, world.client)
    await world.studio.video('m1', replay, stories(replay, cast)[0], cast)
    world.client.guilds = [server(Minger=MING, Alex=ALEX, Sam=SAM), alone]
    assert await world.filler.fill() == 1
    names = {p.stem for p in world.library.root.glob('*/m1/*')}
    assert names == {title('m1', 1, replay_view.cast_for(replay, g, world.client))
                     for g in world.client.guilds}


async def test_a_small_machine_does_nothing_during_a_session(world):
    world.studio.workers = 1
    play(world, 'm2', 2, rounds=3)
    play(world, 'm1', 1)
    world.sessions = 1
    assert await world.filler.fill() == 0 and not world.made
    world.sessions = 0
    video = world.studio.video

    async def and_then_a_session_starts(*args, **options):
        assert args[4] == IDLE
        world.sessions = 1
        return await video(*args, **options)
    world.studio.video = and_then_a_session_starts
    await world.filler.fill()
    assert len(world.made) == 1                 # it stops after the round it was at
    world.sessions = 0
    world.studio.video = video
    assert await world.filler.fill() == 4       # and carries on later, nothing given up
    world.studio.workers, world.sessions = 4, 1
    play(world, 'm3', 3)
    assert await world.filler.fill() == 2       # a larger one has cores to spare


async def test_without_ffmpeg_it_does_nothing(world, monkeypatch):
    monkeypatch.setattr(replay_video, 'available', lambda: False)
    play(world, 'm1', 1)
    assert await world.filler.fill() == 0


def test_newest_orders_by_when_a_match_started(world):
    play(world, 'a', 1)
    play(world, 'c', 3, cached=True)
    play(world, 'b', 2)
    world.db.store_player_match_stats_bulk([('red0', 'c', {
        'mode': 'competitive', 'started_at': datetime.fromtimestamp(
            START + 3 * 86_400, timezone.utc).isoformat()})])
    assert [m for m, _ in replay_store.newest(world.db)] == ['c', 'b', 'a']
    assert replay_store.newest(world.db)[0][1] == START + 3 * 86_400

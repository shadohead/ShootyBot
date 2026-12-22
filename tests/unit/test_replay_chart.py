"""Drawing replays, fetching their art and saving them."""

import io
import json
import math

import pytest
from PIL import Image, ImageSequence

import replay_chart
import replay_store
from database import DatabaseManager
from replay_assets import Assets, parse_index
from replay_chart import (HEIGHT, KEY_HOLD, LAST_HOLD, MAX_FRAMES, SIZE, SPIKE, THEM, US, Ground,
                          Tracks, drawable, plan, render_moment, render_round)
from round_replay import Cast, build, tell
from tests.replays import FakeAssets, raw_match

ROUND = ('blue', (4, 'red0', 'blue0'), (12, 'blue1', 'red1'), (13, 'red0', 'blue1'),
         (30, 'plant', 'red0'), (41, 'blue2', 'red2'), (60, 'defuse', 'blue3'))


@pytest.fixture(autouse=True)
def fresh_maps():
    replay_chart._grounds.clear()
    yield
    replay_chart._grounds.clear()


def told(*rounds, names=None):
    replay = build(raw_match(*(rounds or (ROUND,))))
    cast = Cast(replay, names or {'red0': 'Seleção', 'red1': 'spooky meme slam'})
    return replay, tell(replay, 1, cast), cast


def test_every_moment_draws_and_keeps_its_meaning_colours():
    replay, story, cast = told()
    for step in range(len(story.beats)):
        image = Image.open(render_moment(replay, story, cast, step, FakeAssets()))
        assert image.size == (SIZE, HEIGHT)
        colours = {c for _, c in image.convert('RGB').getcolors(1 << 20)}
        for meaning in (US, THEM, SPIKE):       # saving rounds a little, never to another hue
            assert min(math.dist(meaning, c) for c in colours) < 6


def test_the_round_animates_every_moment_and_loops():
    replay, story, cast = told()
    out = render_round(replay, story, cast, FakeAssets())
    gif = Image.open(out)
    frames = [(f.info['duration'], f.convert('RGB').copy()) for f in ImageSequence.Iterator(gif)]
    expected = plan(story.beats)
    assert gif.info['loop'] == 0 and [d for d, _ in frames] == [f[3] for f in expected]
    # Stored as differences, yet each frame must come out as it was drawn.
    painter = replay_chart._painter(replay, story, cast, FakeAssets())
    for k in (0, len(frames) // 2, len(frames) - 1):
        drawn = painter.frame(*expected[k][:3])
        worst = max(abs(a - b) for x in range(0, SIZE, 37) for y in range(0, HEIGHT, 41)
                    for a, b in zip(drawn.getpixel((x, y)), frames[k][1].getpixel((x, y))))
        assert worst <= 40


def test_the_plan_dwells_on_key_moments_and_stays_bounded():
    _, story, _ = told()
    holds = {n: ms for _, n, exact, ms in plan(story.beats) if exact}
    untraded = next(i for i, b in enumerate(story.beats) if b.victim == 2)
    assert holds[untraded] == KEY_HOLD and holds[len(story.beats) - 1] == LAST_HOLD
    times = [t for t, *_ in plan(story.beats)]
    assert times == sorted(times)
    long = tuple(b._replace(t=i * 9000) for i, b in enumerate(story.beats * 4))
    assert len(plan(long)) <= MAX_FRAMES
    same = tuple(b._replace(t=5000) for b in story.beats)
    assert len(plan(same)) == len(same)


def test_no_art_or_no_events_means_no_picture():
    replay, story, cast = told()
    assert render_moment(replay, story, cast, 0, FakeAssets(maps=False)) is None
    assert render_round(replay, story, cast, FakeAssets(maps=False)) is None
    empty = told(('red',))
    assert render_round(*empty, FakeAssets()) is None


def test_routes_go_around_walls():
    ground = Ground(FakeAssets().map_art('Testmap'))
    a, b = (100, 400), (100, 700)
    assert not ground.clear(a, b)
    path = ground.route(a, b)
    assert path[0] == a and path[-1] == b and max(x for x, _ in path) >= 800
    assert all(ground.clear(p, q) for p, q in zip(path, path[1:]))
    assert ground.metre == pytest.approx(20)


def test_players_only_slide_at_a_speed_someone_can_run():
    ground = Ground(FakeAssets().map_art('Testmap'))

    def events(ms):
        return [{'k': 'plant', 't': 0, 'a': 0, 'p': [[0, 0, 0, None]]},
                {'k': 'defuse', 't': ms, 'a': 0, 'p': [[0, 0, 2000, None]]}]
    walked = Tracks(events(5000), ground).at(2500)[0]       # 20 m in 5 s
    assert walked.guess == 2500 and math.dist(walked.at, ground.place(0, 1000)) < 2
    jumped = Tracks(events(1000), ground).at(400)[0]        # 20 m in 1 s
    assert jumped.at == ground.place(0, 0)


def test_names_the_font_cannot_draw_are_refused():
    assert drawable('Seleção') and drawable('ming 2')
    assert not drawable('🔥ming') and not drawable('a\nb') and not drawable('  ')


# --- art --------------------------------------------------------------------

UUID = '0' * 8 + '-0000-0000-0000-' + '0' * 12
HOST = 'https://media.valorant-api.com/'


def api(calls, image_host=HOST):
    icon = io.BytesIO()
    Image.new('RGBA', (8, 8), (1, 2, 3, 255)).save(icon, 'PNG')
    transform = {'xMultiplier': 1e-4, 'yMultiplier': -1e-4, 'xScalarToAdd': .5, 'yScalarToAdd': .5}

    def get(url, limit):
        calls.append(url)
        if 'maps' in url and 'v1' in url:
            return json.dumps({'data': [
                dict(transform, uuid=UUID, displayName='Sunset', displayIcon=image_host + 'm.png'),
                {'uuid': UUID, 'displayName': 'The Range', 'displayIcon': None}]}).encode()
        if 'agents' in url and 'v1' in url:
            return json.dumps({'data': [{'uuid': UUID, 'displayName': 'KAY/O',
                                         'displayIconSmall': image_host + 'a.png'}]}).encode()
        return icon.getvalue()
    return get


def test_art_is_fetched_once_and_then_read_from_disk(tmp_path):
    calls = []
    art = Assets(tmp_path, api(calls))
    assert art.map_art('sunset').image.size == (1024, 1024)
    assert art.agent_icon('KAY/O').size == (128, 128)
    assert len(calls) == 4

    def offline(url, limit):
        raise OSError('offline')
    again = Assets(tmp_path, offline)
    assert again.map_art('Sunset').transform['yMultiplier'] == -1e-4 and again.agent_icon('KAY/O')
    assert again.map_art('Newmap') is None and again.agent_icon(None) is None
    assert again.map_art('Sunset')                          # a failed refresh keeps the old index


def test_an_unknown_map_asks_again_only_once_an_hour(tmp_path):
    calls = []
    art = Assets(tmp_path, api(calls))
    assert art.map_art('Newmap') is None and art.map_art('Newmap') is None
    assert len(calls) == 2


def test_images_only_come_from_the_expected_host(tmp_path):
    calls = []
    assert Assets(tmp_path, api(calls, 'https://example.com/')).map_art('Sunset') is None
    assert not any('example.com' in url for url in calls)


def test_a_missing_image_is_not_asked_for_on_every_draw(tmp_path):
    calls = []
    good = api(calls)

    def no_images(url, limit):
        if 'media' in url:
            calls.append(url)
            raise OSError('offline')
        return good(url, limit)
    art = Assets(tmp_path, no_images)
    assert [art.agent_icon('KAY/O') for _ in range(3)] == [None] * 3
    assert sum('media' in url for url in calls) == 1


def test_a_broken_index_is_refused():
    with pytest.raises(ValueError):
        parse_index({'data': []}, {'data': []})


# --- storage ----------------------------------------------------------------

def test_replays_are_saved_reloaded_and_pruned(tmp_path, monkeypatch):
    monkeypatch.setattr(replay_store, 'MAX_REPLAYS', 2)
    db = DatabaseManager(str(tmp_path / 'r.db'))
    for i in range(3):
        raw = raw_match(ROUND, match_id=f'm{i}')
        raw['metadata']['game_start'] += i * 1000
        saved = replay_store.record(db, f'm{i}', raw)
        assert replay_store.is_current(db, f'm{i}') and replay_store.load(db, f'm{i}') == saved
    assert replay_store.load(db, 'm0') is None              # the oldest game went
    assert db.get_database_stats()['match_replays'] == 2
    monkeypatch.setattr(replay_store, 'REPLAY_VERSION', 99)
    assert replay_store.load(db, 'm2') is None and not replay_store.is_current(db, 'm2')
    assert replay_store.record(db, 'dm', raw_match(('red',), mode='Deathmatch')) is None

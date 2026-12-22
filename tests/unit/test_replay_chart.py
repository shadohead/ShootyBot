"""Drawing replays, fetching their art and saving them."""

import io
import json
import math
import struct

import pytest
from PIL import Image, ImageDraw

import replay_chart
import replay_ground
import replay_store
import replay_video
from database import DatabaseManager
from replay_assets import Assets, parse_index
from replay_chart import (HEIGHT, SPIKE_INK, THEM, US, WIDTH, drawable, moments,
                          painter_for, render_moment)
from replay_ground import SIZE, Ground, Tracks
from replay_magnifier import GLASS, WIDE, Magnifier
from replay_pace import Pace
from round_replay import Cast, build, tell
from tests.replays import FakeAssets, raw_match

ROUND = ('blue', (4, 'red0', 'blue0'), (12, 'blue1', 'red1'), (13, 'red0', 'blue1'),
         (30, 'plant', 'red0'), (41, 'blue2', 'red2'), (60, 'defuse', 'blue3'))


@pytest.fixture(autouse=True)
def fresh_maps():
    replay_ground._grounds.clear()
    yield
    replay_ground._grounds.clear()


def told(*rounds, names=None):
    replay = build(raw_match(*(rounds or (ROUND,))))
    cast = Cast(replay, names or {'red0': 'Seleção', 'red1': 'spooky meme slam'})
    return replay, tell(replay, 1, cast), cast


def test_every_moment_draws_and_keeps_its_meaning_colours():
    replay, story, cast = told()
    for step in range(len(story.beats)):
        image = Image.open(render_moment(replay, story, cast, step, FakeAssets()))
        assert image.size == (WIDTH, HEIGHT)
        colours = {c for _, c in image.convert('RGB').getcolors(1 << 20)}
        for meaning in (US, THEM, SPIKE_INK):   # saving rounds a little, never to another hue
            assert min(math.dist(meaning, c) for c in colours) < 6


def test_a_player_card_goes_dark_when_they_die_and_the_score_moves_at_the_end():
    painter = painter_for(*told(), FakeAssets())
    before, after = (painter.frame(painter.pace.beats[1] + ms) for ms in (-50, 50))
    edge = (18, replay_chart.TOP + 8 + replay_chart.CARD_STEP + 30)     # red1's team colour
    assert before.getpixel(edge) == US and after.getpixel(edge) != US
    playing, over = (painter.frame(painter.pace.result + ms) for ms in (-50, 50))
    score = (WIDTH - 550, 15, WIDTH - 500, 60)                          # theirs: 0, then 1
    assert playing.crop(score).tobytes() != over.crop(score).tobytes()


def on_map(painter, spot, close=None):
    """Where a player is in the picture: on the map, or in its magnifier."""
    painter.view = close.view if close else WIDE
    x, y = painter.point(spot.at)
    left, top = close.at if close else (0, 0)
    return round(x + left) + replay_chart.SIDE, round(y + top) + replay_chart.TOP


def test_a_kill_points_from_the_killer_to_the_victim_in_the_killers_colour():
    painter = painter_for(*told(), FakeAssets())
    for step, killer, victim, colour in ((0, 0, 5, US), (1, 6, 1, THEM)):
        spots, at = painter.tracks.at(painter.story.beats[step].t), painter.pace.beats[step]
        close = painter.magnifiers.of[step]

        def middle(picture):
            a, b = (on_map(painter, spots[i], close) for i in (killer, victim))
            return picture.getpixel(tuple(round((p + q) / 2) for p, q in zip(a, b)))
        for picture in (painter.frame(at + 600), painter.still(step)):
            assert math.dist(middle(picture), colour) < 12
        # The arrow and the greyed out victim are gone once the clock runs again.
        assert math.dist(middle(painter.frame(painter.pace.ends[step] + 20)), colour) > 60


def test_a_kill_at_no_distance_and_a_death_without_a_killer_still_draw():
    painter = painter_for(*told(('red', (5, 'red0', 'blue0'), (9, 'blue1', 'blue1'))), FakeAssets())
    spots = painter.tracks.at(5_000)
    touching = dict(spots)
    touching[5] = spots[5]._replace(at=spots[0].at)
    image = Image.new('RGB', (WIDTH, HEIGHT))
    painter._kill(image, ImageDraw.Draw(image), painter.story.beats[0], touching, 1)
    assert painter.still(1).size == (WIDTH, HEIGHT)


def test_the_map_stays_whole_and_everyone_on_it_while_a_fight_is_magnified():
    painter = painter_for(*told(), FakeAssets())
    step, beat = 0, painter.story.beats[0]
    spots = {i: s for i, s in painter.tracks.at(beat.t).items() if i not in beat.fallen}
    points = [painter.ground.pixel(painter.tracks.at(beat.t)[i].at)
              for i in (beat.actor, beat.victim)]
    close = Magnifier(0, 1, points)
    plain = painter._stage(beat.t, step, False, beat, 1, None, 1)
    painter.magnifiers.of[step] = close
    for close.at in ((6, 6), (SIZE - GLASS - 6, SIZE - GLASS - 6)):
        shown = painter._stage(beat.t, step, False, beat, 1, close, 1)
        left, top = close.at
        assert shown.crop((left, top, left + GLASS, top + GLASS)).tobytes() != plain.crop(
            (left, top, left + GLASS, top + GLASS)).tobytes()
        seen = 0
        for i, spot in spots.items():
            x, y = (round(v) for v in painter.ground.pixel(spot.at))
            if i == beat.actor or (left - 20 < x < left + GLASS + 20
                                   and top - 20 < y < top + GLASS + 20):
                continue
            ring = (x - 14, y)
            seen += math.dist(shown.getpixel(ring), plain.getpixel(ring)) < 40
        assert seen
    # Half way in it is a mix of the two.
    half = painter._stage(beat.t, step, False, beat, 1, close, .5)
    assert half.tobytes() not in (shown.tobytes(), plain.tobytes())


def test_words_over_the_map_move_out_of_a_magnifiers_way():
    close = Magnifier(0, 1, [(300, 300), (310, 310)])
    middle = replay_chart.Painter._middle
    assert middle(None, 6, 32) == SIZE / 2
    close.at = (6, 6)
    assert middle(close, 6, 32) == (SIZE + GLASS) / 2 and middle(close, 500, 66) == SIZE / 2
    close.at = (SIZE - GLASS - 6, SIZE - GLASS - 6)
    assert middle(close, 6, 32) == SIZE / 2 and middle(close, 500, 66) == (SIZE - GLASS) / 2


@pytest.mark.parametrize('killer,victim,starts', [
    ('runic', 'Harry S.', ('runic', 'Harry S.')),           # fits once both are smaller
    ('runic', 'HARMFULHALIBUT92', ('runic', 'HARM')),       # only the long one is cut
    ('HARMFULHALIBUT92', 'runic', ('HARM', 'runic')),
    ('drk knight dummo', 'StealthShampoo', ('drk', 'Stea'))])
def test_both_names_in_the_feed_can_be_told(monkeypatch, killer, victim, starts):
    replay, story, cast = told(('red', (5, 'red0', 'blue0')),
                               names={'red0': killer, 'blue0': victim})
    painter, drawn, text = painter_for(replay, story, cast, FakeAssets()), [], ImageDraw.ImageDraw.text

    def spy(self, xy, words, *args, **kwargs):
        drawn.append((words, xy[0], self.textlength(words, font=kwargs['font'])))
        return text(self, xy, words, *args, **kwargs)
    monkeypatch.setattr(ImageDraw.ImageDraw, 'text', spy)
    image = Image.new('RGB', (WIDTH, HEIGHT))
    painter._feed_row(image, ImageDraw.Draw(image), story.beats[0],
                      replay_chart.SIDE + SIZE + 16, WIDTH - 16, 300, True)
    _, (first, left, wide), (second, right, width) = drawn
    for words, name, start in zip((first, second), (killer, victim), starts):
        assert words == name or (name != 'runic' and words[-1] == '…' and words.startswith(start))
    assert left + wide < right - width


def test_a_feed_row_is_split_into_the_two_teams_colours():
    painter = painter_for(*told(), FakeAssets())
    row = painter.still(0).crop((replay_chart.SIDE + SIZE + 58, replay_chart.LIST_TOP + 16,
                                 WIDTH - 16, replay_chart.LIST_TOP + 36))
    assert row.getpixel((0, 1)) == US and row.getpixel((row.width - 1, 1)) == THEM
    colours = [c for _, c in row.getcolors(1 << 16)]
    assert replay_chart._tint(US, .6) in colours and replay_chart._tint(THEM, .6) in colours


def test_only_the_video_says_when_it_is_sped_up():
    painter = painter_for(*told(), FakeAssets())
    fast = next(v for v in range(int(painter.pace.beats[2]), int(painter.pace.beats[3]), 100)
                if painter.pace.speed(v) > 1)

    def shown(picture):
        return len(picture.crop((690, 20, 712, 54)).getcolors()) > 1
    assert shown(painter.frame(fast)) and not shown(painter.frame(painter.pace.beats[1]))
    assert not shown(painter.still(1))


def test_frames_need_no_economy_no_totals_and_no_icons():
    raw = raw_match(ROUND)
    for p in raw['rounds'][0]['player_stats']:
        del p['economy'], p['damage_events']
    replay = build(raw)
    assert replay['rounds'][0]['buy'] is None

    class Bare(FakeAssets):
        agent_icon = weapon_icon = armour_icon = lambda self, name: None
    story = tell(replay, 1, Cast(replay, {}))._replace(tally=None, side=None)
    painter = painter_for(replay, story, Cast(replay, {}), Bare())
    for at in [0, *painter.pace.beats, painter.pace.length]:
        assert painter.frame(at).size == (WIDTH, HEIGHT)


def test_key_moments_stand_alone_and_keep_the_ending_for_last():
    replay, story, cast = told(
        ('blue', (4, 'red0', 'blue0'), (6, 'red1', 'blue1'), (20, 'blue2', 'red0'),
         (30, 'blue3', 'red1'), (40, 'blue3', 'red2'), (50, 'blue4', 'red3'), (60, 'blue4', 'red4')))
    lines = moments(story, cast)
    assert [m.t for m in lines] == sorted(m.t for m in lines)
    assert lines[0].text == 'First blood: Seleção'
    assert any(m.text == 'Seleção not traded, help 5 m away' for m in lines)
    assert lines[-1].text == 'Up 5v3, lost the round' and lines[-1].t == story.end
    _, story, cast = told(('blue', (4, 'blue0', 'red0')))
    assert [m.text for m in moments(story, cast)][0] == 'First death: Seleção, not traded, help 5 m away'


def test_no_art_or_no_events_means_no_picture():
    replay, story, cast = told()
    assert render_moment(replay, story, cast, 0, FakeAssets(maps=False)) is None
    assert replay_video.render_round(replay, story, cast, FakeAssets(maps=False)) is None
    assert replay_video.render_round(*told(('red',)), FakeAssets()) is None


# --- video ------------------------------------------------------------------

needs_ffmpeg = pytest.mark.skipif(not replay_video.available(), reason='ffmpeg is not installed')


def boxes(data):
    """The top-level parts of an MP4, in order."""
    at, found = 0, {}
    while at < len(data):
        size, kind = struct.unpack('>I4s', data[at:at + 8])
        found[kind.decode()] = data[at:at + size]
        at += size
    return found


@needs_ffmpeg
def test_the_video_is_as_long_as_its_pace_and_starts_before_it_has_loaded():
    replay, story, cast = told()
    parts = boxes(replay_video.render_round(replay, story, cast, FakeAssets()).getvalue())
    assert list(parts)[0] == 'ftyp' and list(parts).index('moov') < list(parts).index('mdat')
    header = parts['moov'].index(b'mvhd') + 4
    scale, length = struct.unpack('>II', parts['moov'][header + 12:header + 20])
    assert length / scale == pytest.approx(Pace(story).length / 1000, abs=.1)
    assert length / scale < 40                              # a 60 second round
    assert b'avc1' in parts['moov'] and b'mp4a' in parts['moov']


@needs_ffmpeg
def test_a_video_without_its_sound_is_better_than_none(monkeypatch, caplog):
    monkeypatch.setattr(FakeAssets, 'sound', lambda self, name: 1 / 0)
    parts = boxes(replay_video.render_round(*told(), FakeAssets()).getvalue())
    assert b'avc1' in parts['moov'] and b'mp4a' not in parts['moov']
    assert 'sound failed' in caplog.text


def test_without_ffmpeg_there_is_no_video(monkeypatch):
    monkeypatch.setattr(replay_video.shutil, 'which', lambda name: None)
    assert not replay_video.available() and replay_video.render_round(*told(), FakeAssets()) is None


@pytest.mark.parametrize('command', [
    ['sh', '-c', 'echo no such encoder >&2; exit 1'],
    ['sh', '-c', 'cat > /dev/null; echo broke at the end >&2; exit 1']])
def test_an_encoder_that_fails_leaves_nothing_behind(monkeypatch, tmp_path, caplog, command):
    monkeypatch.setattr(replay_video, 'available', lambda: True)
    monkeypatch.setattr(replay_video, 'command', lambda *_: command)
    monkeypatch.setattr(replay_video.tempfile, 'tempdir', str(tmp_path))
    assert replay_video.render_round(*told(), FakeAssets()) is None
    assert command[-1].split('echo ')[1].split(' >&2')[0] in caplog.text
    assert not list(tmp_path.iterdir())


@needs_ffmpeg
def test_a_video_too_large_to_post_is_dropped(monkeypatch):
    monkeypatch.setattr(replay_video, 'MAX_BYTES', 1000)
    assert replay_video.render_round(*told(), FakeAssets()) is None


# --- the map ----------------------------------------------------------------

def test_the_map_is_cut_to_where_people_can_walk():
    art = FakeAssets().map_art('Testmap')
    small = Image.new('RGBA', (1024, 1024), (0, 0, 0, 0))
    small.paste(art.image.crop((0, 0, 512, 400)), (256, 312))
    ground = Ground(art._replace(image=small))
    left, top = ground.pixel((256, 312))
    right, bottom = ground.pixel((768, 712))
    assert right - left > SIZE * .85 and left == pytest.approx(SIZE - right, abs=8)
    assert top == pytest.approx(SIZE - bottom, abs=8)
    assert ground.picture.getpixel((SIZE // 2, SIZE // 2)) != replay_ground.BG
    assert ground.picture.getpixel((3, 3)) == replay_ground.BG


def test_routes_go_around_walls():
    ground = Ground(FakeAssets().map_art('Testmap'))
    a, b = (100, 400), (100, 700)
    assert not ground.clear(a, b)
    path = ground.route(a, b)
    assert path[0] == a and path[-1] == b and max(x for x, _ in path) >= 800
    assert all(ground.clear(p, q) for p, q in zip(path, path[1:]))
    assert ground.metre == pytest.approx(20)


def test_a_view_shows_its_part_of_the_picture():
    ground = Ground(FakeAssets().map_art('Testmap'))
    assert ground.view(*WIDE) is ground.picture
    close = ground.view(100, 200, 100, 400)
    assert close.size == (400, 400)
    for x, y in ((40, 40), (300, 350), (380, 90)):
        there = ground.picture.getpixel((round(100 + x / 4), round(200 + y / 4)))
        assert math.dist(close.getpixel((x, y)), there) < 40
    assert ground.view(-300, -300, 100, 200).getpixel((5, 5)) == replay_ground.BG    # off the map


def test_players_only_slide_at_a_speed_someone_can_run():
    ground = Ground(FakeAssets().map_art('Testmap'))

    def events(ms):
        return [{'k': 'plant', 't': 0, 'a': 0, 'p': [[0, 0, 0, None]]},
                {'k': 'defuse', 't': ms, 'a': 0, 'p': [[0, 0, 2000, None]]}]
    walked = Tracks(events(5000), ground).at(2500)[0]       # 20 m in 5 s
    assert walked.guess == 2500 and math.dist(walked.at, ground.place(0, 1000)) < 2
    jumped = Tracks(events(1000), ground).at(400)[0]        # 20 m in 1 s
    assert jumped.at == ground.place(0, 0)


def test_everyone_starts_at_their_spawn_and_survivors_stay_put():
    ground = Ground(FakeAssets().map_art('Testmap'))
    events = [{'k': 'kill', 't': 20_000, 'a': 0, 'v': 1, 'at': [0, 2000],
               'p': [[0, 0, 0, None]]}]
    tracks = Tracks(events, ground, ['defense', 'attack'])
    start = tracks.at(0)
    assert math.dist(start[0].at, ground.place(1000, -500)) <= 3 * ground.metre + 1
    assert math.dist(start[1].at, ground.place(1000, 3500)) <= 3 * ground.metre + 1
    assert start[0].guess == 20_000                         # assumed, so never shown as recorded
    later = tracks.at(25_000)
    assert later[0].at == ground.place(0, 0) and later[0].guess == 5000 and 1 not in later
    # Sides unknown: they wait, as a guess, where they are first seen.
    waiting = Tracks(events, ground).at(4000)
    assert waiting[0].at == ground.place(0, 0) and waiting[0].guess == 16_000
    assert waiting[1].at == ground.place(0, 2000)


def test_a_long_moment_parts_at_its_comma():
    d = ImageDraw.Draw(Image.new('RGB', (10, 10)))
    font = replay_chart._font(15)
    assert replay_chart._wrap(d, 'Naginata not traded, help 10 m away', font, 254) == [
        'Naginata not traded,', 'help 10 m away']
    assert replay_chart._wrap(d, 'Spike down', font, 254) == ['Spike down']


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
                dict(transform, uuid=UUID, displayName='Sunset', displayIcon=image_host + 'm.png',
                     callouts=[{'regionName': 'Spawn', 'superRegionName': 'Attacker Side',
                                'location': {'x': 1, 'y': 2}},
                               {'regionName': 'Main', 'superRegionName': 'A'}]),
                {'uuid': UUID, 'displayName': 'The Range', 'displayIcon': None}]}).encode()
        if 'agents' in url and 'v1' in url:
            return json.dumps({'data': [{'uuid': UUID, 'displayName': 'KAY/O',
                                         'role': {'displayName': 'Initiator'},
                                         'displayIconSmall': image_host + 'a.png'}]}).encode()
        if 'weapons' in url and 'v1' in url:
            return json.dumps({'data': [{'uuid': UUID, 'displayName': 'Vandal',
                                         'killStreamIcon': image_host + 'w.png'}]}).encode()
        if 'gear' in url and 'v1' in url:
            return json.dumps({'data': [{'uuid': UUID, 'displayName': 'Heavy Armor',
                                         'displayIcon': image_host + 'g.png'}]}).encode()
        return icon.getvalue()
    return get


def test_art_is_fetched_once_and_then_read_from_disk(tmp_path):
    calls = []
    art = Assets(tmp_path, api(calls))
    assert art.map_art('sunset').image.size == (1024, 1024)
    assert art.agent_icon('KAY/O').size == (128, 128)
    assert art.map_art('sunset').spawns == {'attack': [1, 2]}
    assert art.weapon_icon('Vandal').size == art.armour_icon('Heavy Armor').size == (8, 8)
    assert len(calls) == 8                                  # four lists and four pictures

    def offline(url, limit):
        raise OSError('offline')
    again = Assets(tmp_path, offline)
    assert again.map_art('Sunset').transform['yMultiplier'] == -1e-4 and again.agent_icon('KAY/O')
    assert again.weapon_icon('Vandal') and again.weapon_icon(None) is None
    assert again.map_art('Newmap') is None and again.agent_icon(None) is None
    assert again.map_art('Sunset')                          # a failed refresh keeps the old index


def test_an_agents_role_is_known_without_a_picture(tmp_path):
    calls = []
    art = Assets(tmp_path, api(calls))
    assert art.agent_role('kay/o') == 'initiator' and len(calls) == 4
    assert art.agent_role('Newcomer') is None and art.agent_role(None) is None
    no_role = [{'data': [{'uuid': UUID, 'displayName': 'New', 'displayIconSmall': HOST + 'a.png'}]},
               {'data': []}, {'data': []}]
    maps = json.loads(api([])('v1/maps', 0))
    assert parse_index(maps, *no_role)['agents']['new']['role'] is None


def test_an_unknown_map_asks_again_only_once_an_hour(tmp_path):
    calls = []
    art = Assets(tmp_path, api(calls))
    assert art.map_art('Newmap') is None and art.map_art('Newmap') is None
    assert len(calls) == 4


def test_an_index_from_an_older_version_is_replaced(tmp_path):
    (tmp_path / 'index.json').write_text('{"maps": {"sunset": {}}, "agents": {}}')
    assert Assets(tmp_path, api([])).weapon_icon('Vandal')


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
        parse_index(*[{'data': []}] * 4)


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
    with db._get_connection() as conn:
        assert conn.execute('SELECT COUNT(*) FROM match_replays').fetchone()[0] == 2
    monkeypatch.setattr(replay_store, 'REPLAY_VERSION', 99)
    assert replay_store.load(db, 'm2') is None and not replay_store.is_current(db, 'm2')
    assert replay_store.record(db, 'dm', raw_match(('red',), mode='Deathmatch')) is None

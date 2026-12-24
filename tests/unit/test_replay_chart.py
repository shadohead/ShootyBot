"""Drawing replays, fetching their art and saving them."""

import io
import json
import math
import re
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
                          painter_for)
from replay_ground import SIZE, Ground
from replay_magnifier import GLASS, WIDE, Magnifier
from round_replay import Cast, build, tell
from tests.replays import PLAYERS, FakeAssets, raw_match

ROUND = ('blue', (4, 'red0', 'blue0'), (12, 'blue1', 'red1'), (13, 'red0', 'blue1'),
         (30, 'plant', 'red0'), (41, 'blue2', 'red2'), (60, 'defuse', 'blue3'))


@pytest.fixture(autouse=True)
def fresh_maps():
    replay_ground._grounds.clear()
    yield
    replay_ground._grounds.clear()


def told(*rounds, names=None):
    replay = build(raw_match(*(rounds or (ROUND,))))
    cast = Cast(replay, names or {'red0': 'Coração', 'red1': 'sleepy goose run'})
    return replay, tell(replay, 1, cast), cast


def on_kill(painter, step):
    """The picture while the clock stands still on an event."""
    return painter.frame(painter.pace.beats[step] + 600)


def test_every_moment_draws_with_the_colours_that_mean_something():
    painter = painter_for(*told(), FakeAssets())
    for step in range(len(painter.story.beats)):
        image = on_kill(painter, step)
        assert image.size == (WIDTH, HEIGHT)
        assert {US, THEM, SPIKE_INK} <= {c for _, c in image.getcolors(1 << 20)}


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
        spots = painter.tracks.at(painter.story.beats[step].t)
        close = painter.magnifiers.of[step]

        def middle(picture):
            a, b = (on_map(painter, spots[i], close) for i in (killer, victim))
            return picture.getpixel(tuple(round((p + q) / 2) for p, q in zip(a, b)))
        assert math.dist(middle(on_kill(painter, step)), colour) < 12
        # The arrow and the greyed out victim are gone once the clock runs again.
        assert math.dist(middle(painter.frame(painter.pace.ends[step] + 20)), colour) > 60


def test_a_kill_at_no_distance_and_a_death_without_a_killer_still_draw():
    painter = painter_for(*told(('red', (5, 'red0', 'blue0'), (9, 'blue1', 'blue1'))), FakeAssets())
    spots = painter.tracks.at(5_000)
    touching = dict(spots)
    touching[5] = spots[5]._replace(at=spots[0].at)
    image = Image.new('RGB', (WIDTH, HEIGHT))
    painter._kill(image, ImageDraw.Draw(image), painter.story.beats[0], touching, 1)
    assert on_kill(painter, 1).size == (WIDTH, HEIGHT)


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
    row = on_kill(painter, 0).crop((replay_chart.SIDE + SIZE + 58, replay_chart.LIST_TOP + 16,
                                    WIDTH - 16, replay_chart.LIST_TOP + 36))
    assert row.getpixel((0, 1)) == US and row.getpixel((row.width - 1, 1)) == THEM
    colours = [c for _, c in row.getcolors(1 << 16)]
    assert replay_chart._tint(US, .6) in colours and replay_chart._tint(THEM, .6) in colours


def said(monkeypatch, painter, video):
    """Every text in a freshly drawn frame, with its colour."""
    drawn, text = [], ImageDraw.ImageDraw.text

    def spy(self, xy, words, *args, **kwargs):
        drawn.append((words, kwargs.get('fill')))
        return text(self, xy, words, *args, **kwargs)
    with monkeypatch.context() as patch:
        patch.setattr(ImageDraw.ImageDraw, 'text', spy)
        painter.frame(video)
    return drawn


def test_nothing_needs_a_legend(monkeypatch):
    """The one at the bottom is gone, and what a mark can't say is a word where it is."""
    drawn = said(monkeypatch, painter_for(*told(), FakeAssets()), 0)
    words = [text for text, _ in drawn]
    assert not {'Died here', 'Hit a headshot', 'Our team', 'Ability'} & set(words)
    assert not any('aded' in text or 'estimated' in text for text in words)
    assert ('Spike', SPIKE_INK) in drawn and ('Defuse', SPIKE_INK) in drawn


def test_a_kill_with_an_ability_says_so(monkeypatch):
    replay = build(raw_match(('red', (5, 'red0', 'blue0'))))
    replay['rounds'][0]['e'][0]['w'] = 'Paint Shells'
    cast = Cast(replay, {})
    painter = painter_for(replay, tell(replay, 1, cast), cast, FakeAssets())
    assert 'ability' in [text for text, _ in said(monkeypatch, painter, painter.pace.beats[0] + 300)]


def test_the_feed_holds_eight_kills_above_the_timeline(monkeypatch):
    kills = [(5 * k + 5, *pair) for k, pair in enumerate(
        [('red0', f'blue{i}') for i in range(4)] + [('blue4', f'red{i}') for i in range(4)])]
    painter, rows = painter_for(*told(('red', *kills)), FakeAssets()), []
    draw = painter._feed_row
    monkeypatch.setattr(painter, '_feed_row', lambda image, d, beat, left, right, y, new: (
        rows.append(y), draw(image, d, beat, left, right, y, new)))
    painter.frame(painter.pace.beats[-1] + 300)
    assert len(rows) == 8 and max(rows) + replay_chart.FEED_ROW / 2 <= replay_chart.TIMELINE - 26


def test_a_defused_spike_no_longer_counts_down(monkeypatch):
    painter = painter_for(*told(), FakeAssets())
    before, after = ([text for text, _ in said(monkeypatch, painter, painter.pace.beats[-1] + ms)]
                     for ms in (-100, 100))
    assert 'Spike 16s' in before and 'Defused' not in before
    assert 'Defused' in after and not any(re.fullmatch(r'Spike \d+s', text) for text in after)
    x, y = (round(v) for v in painter.ground.pixel(painter.ground.place(0, 0)))
    around = (replay_chart.SIDE + x - 14, replay_chart.TOP + y - 14,
              replay_chart.SIDE + x + 14, replay_chart.TOP + y + 14)
    monkeypatch.setattr(painter.tracks, 'at', lambda t: {})     # so nobody stands on it
    colours = [[c for _, c in painter.frame(painter.pace.beats[-1] + ms).crop(around).getcolors(
        1 << 16)] for ms in (-100, 100)]
    assert SPIKE_INK in colours[0] and SPIKE_INK not in colours[1]


def test_a_revived_player_leaves_no_cross_behind():
    """It stayed on the map while they were up and walking."""
    def crosses(revive):
        replay = build(raw_match(('red', (10, 'red0', 'blue0'), (30, 'red1', 'blue3')),
                                 revive=revive))
        cast = Cast(replay, {})
        painter = painter_for(replay, tell(replay, 1, cast), cast, FakeAssets())
        painter.tracks.at = lambda t: {}
        x, y = (round(v) for v in painter.ground.pixel(painter.tracks.deaths[0][2]))
        picture = painter.frame(painter.pace.ends[1] + 50)
        return picture.getpixel((replay_chart.SIDE + x, replay_chart.TOP + y)) == THEM
    assert crosses(()) and not crosses(('blue0',))


def test_the_clock_counts_up_to_zero_while_people_still_buy(monkeypatch):
    replay = build(raw_match(('red', (1, 'red0', 'blue0'))), lambda *_: ['red'])
    cast = Cast(replay, {})
    painter = painter_for(replay, tell(replay, 1, cast), cast, FakeAssets())
    assert painter.tracks.start < -1_000
    words = [text for text, _ in said(monkeypatch, painter, 0)]
    assert 'Buy phase' in words and any(text.startswith('-0:0') for text in words)
    assert not any(text.startswith('In game') for text in words)
    words = [text for text, _ in said(monkeypatch, painter, painter.pace.beats[0])]
    assert 'Buy phase' not in words and 'In game 1:39' in words


def test_overtime_starts_at_the_spawns_too():
    """Without a plant nobody's side was known, and everyone stood where first seen."""
    rounds = [('red', (30, 'red0', 'blue0'))] * 26
    replay = build(raw_match(*rounds), lambda *_: ['red'] * 12 + ['blue'] * 12 + [None] * 2)
    cast = Cast(replay, {})
    for number, attack in ((25, 'red'), (26, 'blue')):
        painter = painter_for(replay, tell(replay, number, cast), cast, FakeAssets())
        spots = painter.tracks.at(0)
        for i, name in enumerate(PLAYERS):
            side = 'attack' if name.startswith(attack) else 'defense'
            assert math.dist(spots[i].at, painter.ground.spawns[side]) < 14 * painter.ground.metre


def test_it_says_when_it_is_sped_up():
    painter = painter_for(*told(), FakeAssets())
    fast = next(v for v in range(int(painter.pace.beats[2]), int(painter.pace.beats[3]), 100)
                if painter.pace.speed(v) > 1)

    def shown(picture):
        return len(picture.crop((690, 20, 712, 54)).getcolors()) > 1
    assert shown(painter.frame(fast)) and not shown(painter.frame(painter.pace.beats[1]))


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
    assert lines[0].text == 'First blood: Coração'
    assert any(m.text == 'Coração not traded, help 5 m away' for m in lines)
    assert lines[-1].text == 'Up 5v3, lost the round' and lines[-1].t == story.end
    _, story, cast = told(('blue', (4, 'blue0', 'red0')))
    assert [m.text for m in moments(story, cast)][0] == 'First death: Coração, not traded, help 5 m away'


def test_no_art_or_no_events_means_no_picture():
    replay, story, cast = told()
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
    pace = painter_for(replay, story, cast, FakeAssets()).pace
    assert length / scale == pytest.approx(pace.length / 1000, abs=.1)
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


def test_a_long_moment_parts_at_its_comma():
    d = ImageDraw.Draw(Image.new('RGB', (10, 10)))
    font = replay_chart._font(15)
    assert replay_chart._wrap(d, 'Halberda not traded, help 10 m away', font, 254) == [
        'Halberda not traded,', 'help 10 m away']
    assert replay_chart._wrap(d, 'Spike down', font, 254) == ['Spike down']


def test_no_word_is_left_alone_on_a_line():
    """Key moments used to end in a line that only said "2.1s"."""
    d = ImageDraw.Draw(Image.new('RGB', (10, 10)))
    font = replay_chart._font(15)
    text = 'Traded quiet little fox in 2.1s'
    wide = d.textlength('Traded quiet little fox in', font=font) + 4
    assert replay_chart._wrap(d, text, font, wide) == ['Traded quiet little fox', 'in 2.1s']
    # Unless there is no room for two.
    assert replay_chart._wrap(d, 'Traded ALONGNAMEINCAPS1', font, 172) == [
        'Traded', 'ALONGNAMEINCAPS1']


def test_names_the_font_cannot_draw_are_refused():
    assert drawable('Coração') and drawable('nova 2')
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
    assert art.agent_id('KAY/O') == UUID.lower() and art.agent_id('Newcomer') is None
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

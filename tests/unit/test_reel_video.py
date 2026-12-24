"""Drawing the reel of a night: what a clip shows, and what is heard."""

import io
import json
import shutil
import subprocess

import pytest
from PIL import Image

import reel_video
import replay_ground
import replay_sound
from match_card import GOLD
from reel_moments import TITLE_MS, find
from reel_video import FADE_MS, MAP, ROWS, Clip, heard, render_reel
from replay_chart import HEIGHT, INK2, SPIKE_INK, THEM, US, WIDTH
from replay_ground import SIZE, Ground, ground_for
from replay_video import FPS, MAX_BYTES
from round_replay import Cast, build
from tests.matches import FakeArt
from tests.replays import raw_match

ACE = ('red', *[(10 + 2 * k, 'red0', f'blue{k}') for k in range(5)])
WIPED = ('blue', *[(10 + k, 'blue0', f'red{k}') for k in range(5)])
LATE = ('red', (10, 'red2', 'blue0'), (20, 'plant', 'blue1'), (30, 'red3', 'blue1'),
        (40, 'red4', 'blue2'), (50, 'red0', 'blue3'), (55, 'red0', 'blue4'),
        (64.2, 'defuse', 'red1'))


@pytest.fixture(autouse=True)
def fresh_maps():
    replay_ground._grounds.clear()
    yield
    replay_ground._grounds.clear()


def moments(*rounds, names=None):
    """The clips of a reel, as ``render_reel`` takes them."""
    replay = build(raw_match(*rounds))
    names = names or {'red0': 'Növa', 'red1': 'Mika of the hills'}
    cast = Cast(replay, names)
    who = {i: player[0] for i, player in enumerate(replay['players']) if player[0] in names}
    return [(replay, moment) for moment in find('m1', replay, cast, who)]


def clips(*rounds, **options):
    return [Clip(replay, moment, ground_for('Testmap', FakeArt()), FakeArt())
            for replay, moment in moments(*rounds, **options)]


def near(colour, other, by=12):
    return all(abs(a - b) <= by for a, b in zip(colour, other))


def has(image, colour):
    return any(near(found, colour) for _, found in image.getcolors(1 << 21))


def beside(image):
    return image.crop((0, 0, WIDTH - MAP, HEIGHT))


def test_a_clip_starts_with_its_title_and_turns_into_the_round():
    clip, = clips(ACE)
    title, still, round_ = (clip.frame(ms) for ms in (0, TITLE_MS - FADE_MS, TITLE_MS + 1500))
    assert title.size == round_.size == (WIDTH, HEIGHT)
    assert title.tobytes() == still.tobytes() != round_.tobytes()
    assert has(beside(title), GOLD) and not has(title, US) and not has(title, THEM)
    assert has(round_.crop((WIDTH - MAP + 50, 0, WIDTH, HEIGHT)), THEM)
    # The words stay where they were, so nothing jumps.
    words = (0, 0, 400, 200)
    assert title.crop(words).tobytes() == round_.crop(words).tobytes()


def test_everybody_who_falls_is_crossed_out():
    clip, = clips(ACE)
    first, last = clip.frame(TITLE_MS + 100), clip.frame(clip.length)
    scale = WIDTH / reel_video.WIDE
    ours, theirs = ((0, int((y - 6) * scale), int(460 * scale), int((y + 78) * scale))
                    for y in ROWS)
    assert has(first.crop(theirs), THEM) and not has(last.crop(theirs), THEM)
    assert has(last.crop(ours), US) and has(last.crop(ours), GOLD)       # the star among them


def test_what_everyone_did_has_no_star():
    clip, = clips(WIPED)
    assert clip.painter.star is None
    assert not any(has(clip.frame(ms), GOLD) for ms in (0, TITLE_MS + 2000, clip.length))


def test_the_spike_counts_down_once_it_is_planted():
    clip, = clips(LATE)

    def shown(t, n):
        image = Image.new('RGB', (WIDTH, HEIGHT))
        clip._countdown(image, t, n)
        return image
    assert not shown(15_000, 0).getbbox()
    planted, later, defused, over = (
        shown(t, n) for t, n in ((20_000, 1), (50_000, 4), (64_200, 6), (70_000, 6)))
    assert planted.tobytes() != later.tobytes() and has(later, SPIKE_INK)
    assert has(defused, INK2) and not has(defused, SPIKE_INK)
    assert defused.tobytes() == over.tobytes()      # it stops with the round


@pytest.mark.parametrize('rnd', [ACE, WIPED, LATE])
def test_what_happens_is_never_at_the_edge(rnd):
    clip, = clips(rnd)
    view, ground, tracks = clip._view, clip.painter.ground, clip.painter.tracks
    assert view.size <= SIZE
    for n in clip.moment.beats:
        beat = clip.moment.story.beats[n]
        for i in filter(None, (beat.actor, beat.victim)):
            x, y = ground.pixel(tracks.at(beat.t)[i].at)
            for v, start in ((x, view.left), (y, view.top)):
                assert start + .05 * view.size < v < start + .95 * view.size


def test_long_names_stay_in_their_column():
    clip, = clips(LATE, names={'red0': 'Növa', 'red1': 'W' * 40})
    plain, = clips(LATE)
    beyond = (int((reel_video.LEFT + reel_video.COLUMN + 4) * WIDTH / reel_video.WIDE), 0,
              WIDTH, HEIGHT)
    long, short = clip.frame(0), plain.frame(0)
    assert long.tobytes() != short.tobytes()
    assert long.crop(beyond).tobytes() == short.crop(beyond).tobytes()


def test_only_what_is_shown_is_heard():
    made = clips(ACE, LATE)
    cues = heard(made)
    total = sum(clip.length for clip in made)
    assert cues == sorted(cues, key=lambda cue: cue.at)
    assert all(0 <= cue.at < total for cue in cues)
    assert all(cue.at >= TITLE_MS for cue in made[0].heard())
    whole = replay_sound.cues(made[1].moment.story, made[1].moment.cast, made[1].painter.pace)
    assert 0 < len(made[1].heard()) < len(whole)
    # The announcer finishes one line before the next.
    lines = [cue for cue in cues if cue.sound in replay_sound.LINES]
    assert len(lines) > 1
    for line, after in zip(lines, lines[1:]):
        assert after.at >= line.at + replay_sound.LINES[line.sound].length * 1000


def test_no_reel_without_a_map():
    class Nothing(FakeArt):
        def map_art(self, name):
            return None
    assert render_reel(moments(ACE), Nothing()) is None


def test_the_ground_is_only_drawn_once_for_a_clip(monkeypatch):
    views = []
    view = Ground.view
    monkeypatch.setattr(Ground, 'view', lambda self, *a: views.append(a) or view(self, *a))
    clip, = clips(ACE)
    for ms in range(TITLE_MS, TITLE_MS + 2000, 200):
        clip.frame(ms)
    assert len(set(views)) == len(views)


@pytest.mark.skipif(not shutil.which('ffmpeg') or not shutil.which('ffprobe'),
                    reason='ffmpeg is not installed')
def test_a_reel_is_one_video_with_sound(tmp_path):
    shown = moments(ACE, WIPED)
    data = render_reel(shown, FakeArt())
    assert isinstance(data, io.BytesIO) and len(data.getvalue()) < MAX_BYTES
    path = tmp_path / 'reel.mp4'
    path.write_bytes(data.getvalue())
    found = json.loads(subprocess.run(
        ['ffprobe', '-v', 'error', '-show_entries', 'stream=codec_name,width,height,duration',
         '-of', 'json', str(path)], capture_output=True, check=True).stdout)['streams']
    assert [(s['codec_name'], s.get('width'), s.get('height')) for s in found] == [
        ('h264', WIDTH, HEIGHT), ('aac', None, None)]
    long = sum(clip.length for clip in clips(ACE, WIPED)) + reel_video.END_MS
    assert float(found[0]['duration']) * 1000 == pytest.approx(long, abs=3000 / FPS)

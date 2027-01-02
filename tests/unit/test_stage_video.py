"""A round in 3D from the bot's side: what the page is told, what is made of its answer,
and what happens when there is none."""

import errno
import itertools
import json
import os
import shutil
import subprocess
import sys
from io import BytesIO
from types import SimpleNamespace

import pytest

import config
import reel_moments
import reel_video
import replay_video
import stage_browser
import stage_maps
import stage_reel
import stage_video
from replay_library import fingerprint, title, whole
from replay_sound import Cue
from round_replay import Cast, build, tell
from stage_browser import Browser
from stage_recording import recordings, slim
from tests.replays import FakeAssets, raw_match
from tests.stages import TESTMAP, collision, view

ROUNDS = [('red', (5, 'red0', 'blue0'), (9, 'red1', 'blue1'), (12, 'blue2', 'red3'), (15, 'red0', 'blue2'),
           (18, 'red0', 'blue3'), (20, 'red0', 'blue4'))]
needs_ffmpeg = pytest.mark.skipif(not shutil.which('ffmpeg'), reason='ffmpeg is not installed')


class Page:
    """Stands in for Chrome with the page."""
    alive = True

    def __init__(self):
        self.jobs, self.fail, self.stuck = [], None, []

    def ask(self, job, seconds):
        self.jobs.append(json.loads(json.dumps(job)))
        if self.fail:
            raise self.fail
        if self.stuck:
            raise self.stuck.pop()
        frames = round((job['length'] + ((job.get('card') or {}).get('ms') or 0)) * job['fps'] / 1000)
        raw = subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', f'testsrc=s=320x180:r={job["fps"]}',
                              '-frames:v', str(frames), '-c:v', 'libx264', '-preset', 'ultrafast', '-pix_fmt', 'yuv420p',
                              '-f', 'h264', '-'], check=True, capture_output=True).stdout
        return stage_browser.Answer([raw[:1000], raw[1000:]], {'ok': True, 'frames': frames})

    def close(self):
        self.alive = False


@pytest.fixture
def stage(tmp_path, monkeypatch):
    page = Page()
    folder = tmp_path / 'stage'
    (folder / 'maps').mkdir(parents=True)
    (folder / 'maps/testmap.collision.json').write_text(json.dumps(collision()))
    monkeypatch.setattr(config, 'REPLAY_3D', True)
    monkeypatch.setattr(os, 'cpu_count', lambda: 12)
    monkeypatch.setattr(stage_video, '_failed', 0)
    monkeypatch.setitem(stage_maps.MAPS, 'Testmap', TESTMAP)
    monkeypatch.setattr(stage_browser, 'chrome', lambda: 'chrome')
    monkeypatch.setattr(stage_video, 'files', SimpleNamespace(folder=folder, ready=lambda name: name == 'testmap'))
    monkeypatch.setattr(stage_video, '_browser', page)
    monkeypatch.setattr(stage_video, '_open', lambda: page)
    return page


@pytest.fixture
def played():
    replay = build(raw_match(*ROUNDS))
    cast = Cast(replay, {'red0': 'Ming', 'red1': 'Alex'})
    return replay, tell(replay, 1, cast), cast


class Assets(FakeAssets):
    missed = False

    def map_splash(self, name):
        return None

    agent_portrait = map_splash


@needs_ffmpeg
def test_a_round_in_3d(stage, played):
    assets = Assets()
    video = stage_video.render('m1', *played, assets).getvalue()
    assert whole(BytesIO(video)) and len(video) <= stage_video.MAX_BYTES and not assets.missed
    job, = stage.jobs
    assert job['map'] == 'testmap' and [t['who'] for t in job['takes']] == [0, 1, 3, 0]
    assert job['players'][0] == {'agent': 'Jett', 'ours': True, 'guns': ['vandal']} and not job['players'][5]['ours']
    assert [d['who'] for d in job['deaths']] == [5, 6, 3, 7, 8, 9]
    for take in job['takes']:
        assert take['health'] is None
        for run in take['runs']:                # to the end of the take, or until they die
            assert len(run['s']) % 6 == 0
        assert max(r['from'] + len(r['s']) / 6 for r in take['runs']) * job['step'] >= take['end'] - take['start']
    assert job['hud']['note'].startswith('data:')       # that it is a guess
    streams = json.loads(subprocess.run(
        ['ffprobe', '-v', 'error', '-show_streams', '-of', 'json', '-'], input=video, capture_output=True).stdout)
    assert [s['codec_type'] for s in streams['streams']] == ['video', 'audio']


@needs_ffmpeg
def test_a_round_from_its_replay_file(stage, played, monkeypatch):
    facts, ways = slim(view(ROUNDS, crouched=['red0']))
    facts['ways'] = {int(name[1:]): way for name, way in ways.items()}
    monkeypatch.setattr(recordings, 'load', {'m1': facts}.get)
    assert stage_video.render('m1', *played, Assets())
    job, = stage.jobs
    assert job['hud']['note'] is None and job['takes'][0]['health'][0][1:] == [100, 50]
    mine = next(run for run in job['takes'][0]['runs'] if run['i'] == 0)
    assert mine['s'][5] == 1                            # crouched, as they were
    # A file that doesn't fit is as good as none.
    facts['players'][0][2] = 'Miks'
    assert stage_video.render('m1', *played, Assets()) and stage.jobs[1]['hud']['note']


def test_without_3d_the_round_is_on_the_map(stage, played, monkeypatch):
    monkeypatch.setattr(replay_video, 'render_round', lambda *_: BytesIO(b'the map'))
    assets = Assets()
    stage.fail = RuntimeError('no graphics')
    assert stage_video.render('m1', *played, assets).getvalue() == b'the map'
    assert assets.missed and not stage.alive            # tried again some day, with a new Chrome
    # It doesn't go on trying for every round of a match.
    asked = len(stage.jobs)
    assert asked == 2 and stage_video.render('m1', *played, assets) and len(stage.jobs) == 4
    assets = Assets()
    assert stage_video.render('m1', *played, assets) and len(stage.jobs) == 4 and assets.missed
    monkeypatch.setattr(stage_video, '_failed', 0)
    for off in ((config, 'REPLAY_3D', False), (stage_browser, 'chrome', lambda: None), (os, 'cpu_count', lambda: 4)):
        with monkeypatch.context() as patch:
            patch.setattr(*off)
            assets, asked = Assets(), len(stage.jobs)
            assert stage_video.render('m1', *played, assets).getvalue() == b'the map'
            assert not assets.missed and len(stage.jobs) == asked


@needs_ffmpeg
def test_a_page_that_gets_stuck_once_is_no_reason_for_the_map(stage, played):
    stage.stuck = [TimeoutError('quiet')]
    assets = Assets()
    assert stage_video.render('m1', *played, assets) and not assets.missed and len(stage.jobs) == 2


def test_what_somebody_holds():
    assert [stage_video._model(gun) for gun in ('Vandal', 'Warden', 'Melee', 'Spike', 'Hot Hands', None)] == [
        'vandal', 'guardian', 'knife', '', '', '']


@needs_ffmpeg
def test_a_video_is_never_too_large_to_post(tmp_path):
    raw = subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', f'nullsrc=s=640x360:r={stage_video.FPS},geq=random(1)*255:128:128',
                          '-t', '2', '-c:v', 'libx264', '-preset', 'ultrafast', '-pix_fmt', 'yuv420p', '-f', 'h264', '-'],
                         check=True, capture_output=True).stdout
    assert len(raw) > 1_000_000
    video = stage_video.finish([raw], [Cue(500, 'beep', 0)], 2, Assets(), 800_000)
    assert 400_000 < len(video.getvalue()) <= 800_000


# --- the reel ----------------------------------------------------------------

@needs_ffmpeg
def test_a_reel_in_3d_has_a_card_before_every_clip(stage, played):
    replay, story, cast = played
    moment, = (m for m in reel_moments.find('m1', replay, cast, {0: 1, 1: 2}) if m.player == 0)
    video = stage_reel.render_reel([(replay, moment)] * 2, Assets())
    first, second = stage.jobs
    assert first['card']['image'].startswith('data:') and first['card']['ms'] == reel_moments.TITLE_MS
    assert {t['who'] for t in first['takes']} == {0}
    seconds = float(json.loads(subprocess.run(
        ['ffprobe', '-v', 'error', '-show_format', '-of', 'json', '-'], input=video.getvalue(),
        capture_output=True).stdout)['format'].get('duration', 0))
    assert seconds == pytest.approx((first['length'] + second['length'] + 2 * reel_moments.TITLE_MS) / 1000, abs=.1)


def test_a_reel_with_a_map_there_is_no_3d_for_is_on_the_map(stage, played, monkeypatch):
    replay, story, cast = played
    monkeypatch.setattr(reel_video, 'render_reel', lambda *_: 'on the map')
    moment = reel_moments.find('m1', replay, cast, {0: 1})[0]
    assert stage_reel.render_reel([({**replay, 'map': 'Breeze'}, moment)], Assets()) == 'on the map' and not stage.jobs
    stage.fail = RuntimeError('no graphics')
    assert stage_reel.render_reel([(replay, moment)], Assets()) == 'on the map' and stage.jobs


# --- the library -------------------------------------------------------------

def test_a_replay_file_makes_another_video(played, monkeypatch):
    cast = played[2]
    before = title('m1', 1, cast)
    monkeypatch.setattr(recordings, 'has', lambda match_id: match_id == 'm1')
    assert title('m1', 1, cast) != before and title('m2', 1, cast) == before


def test_the_library_starts_over_with_the_page_or_a_chrome(stage, monkeypatch):
    seen = set()
    for possible in (True, False):
        monkeypatch.setattr(stage_video, 'possible', lambda: possible)
        fingerprint.cache_clear()
        seen.add(fingerprint())
    fingerprint.cache_clear()
    assert len(seen) == 2


# --- Chrome ------------------------------------------------------------------

CHROME = '''#!/usr/bin/env python3
# Does what the page does, without drawing anything.
import http.client, json, sys, time, urllib.request
base = sys.argv[-1].rsplit("stage/page.html", 1)[0]
def get(path): return urllib.request.urlopen(base + path)
def post(path, data): urllib.request.urlopen(urllib.request.Request(base + path, data)).read()
def part(n, data, of=0): post(f"part?job={job['id'] - of}&n={n}", data)
def done(is_, of=0): post("done", json.dumps({**is_, "id": job["id"] - of}).encode())
assert b"main.js" in get("stage/page.html").read()
while True:
    try: answer = get("next"); job = answer.status == 200 and json.load(answer)
    except (OSError, http.client.HTTPException, ValueError): continue
    if not job: continue
    if job["kind"] == "die": sys.exit()
    if job["kind"] == "hang": continue
    if job["kind"] == "fetch":
        try: part(0, get(job["path"]).read())
        except Exception as e: done({"ok": False, "error": str(e)}); continue
    if job["kind"] == "slow":
        for k in range(8): time.sleep(.1); post("alive", b"frame %d" % k)
    # Some of it comes twice, in another order, or from the job before.
    part(2, b"three"); part(1, b"two"); part(1, b"two"); part(1, b"old", of=1)
    done({"ok": True, "frames": 1}, of=1)
    done({"ok": True, "frames": 2})
    done({"ok": True, "frames": 2})
'''


@pytest.fixture
def browser(tmp_path, monkeypatch):
    chrome, assets = tmp_path / 'chrome', tmp_path / 'assets'
    chrome.write_text(CHROME)
    chrome.chmod(0o755)
    assets.mkdir()
    (assets / 'map.bin').write_bytes(b'x' * 3_000_000)
    (tmp_path / 'secret.txt').write_text('no')
    monkeypatch.setenv('CHROME', str(chrome))
    made = Browser(assets)
    yield made
    made.close()
    assert not made.alive


def test_chrome_gets_its_files_and_gives_back_the_pieces(browser):
    answer = browser.ask({'kind': 'fetch', 'path': 'assets/map.bin'}, 20)
    assert [len(p) for p in answer.parts] == [3_000_000, 3, 5] and answer.facts['frames'] == 2
    assert browser.ask({'kind': 'other'}, 20).parts == [b'two', b'three']
    for path in ('assets/../secret.txt', 'assets/%2e%2e/secret.txt', 'elsewhere/x'):
        with pytest.raises(RuntimeError, match='404'):
            browser.ask({'kind': 'fetch', 'path': path}, 20)


def test_a_chrome_that_dies_or_hangs_is_noticed(browser, monkeypatch):
    with pytest.raises(TimeoutError, match='not done after'):
        browser.ask({'kind': 'hang'}, .5)
    browser.ask({'kind': 'other'}, 20)
    monkeypatch.setattr(stage_browser, 'QUIET_SECONDS', .4)
    assert browser.ask({'kind': 'slow'}, 20)            # takes longer than that, but not in silence
    with pytest.raises(TimeoutError, match='quiet for .* it took the job'):
        browser.ask({'kind': 'hang'}, 20)
    monkeypatch.setattr(stage_browser, 'QUIET_SECONDS', 20)
    with pytest.raises(RuntimeError, match='Chrome stopped'):
        browser.ask({'kind': 'die'}, 20)


def test_connections_that_are_full_or_break(browser, monkeypatch):
    """What several workers fetching maps at once can lead to."""
    some, turns = stage_browser.Pipe._some, itertools.count()

    class Full:
        def __init__(self, real):
            self.real = real

        def send(self, piece):
            if next(turns) % 3 == 0:
                raise OSError(errno.ENOBUFS, 'No buffer space available')
            return self.real.send(piece)
    monkeypatch.setattr(stage_browser, 'WAITS', (.001,) * 8)
    monkeypatch.setattr(stage_browser.Pipe, '_some', lambda self, piece: some(
        SimpleNamespace(_connection=Full(self._connection)), piece))
    assert len(browser.ask({'kind': 'fetch', 'path': 'assets/map.bin'}, 20).parts[0]) == 3_000_000

    left = [1, 1]

    def breaks(self, piece):
        if b'"kind"' in bytes(piece[:100]) and left:
            left.pop()
            raise ConnectionResetError
        return some(self, piece)
    monkeypatch.setattr(stage_browser.Pipe, '_some', breaks)
    assert browser.ask({'kind': 'other'}, 20).facts['ok'] and not left      # the job isn't lost


@pytest.mark.skipif(sys.platform != 'darwin' or not stage_browser.chrome(), reason='needs a Chrome with graphics')
def test_the_page_starts_in_a_real_chrome(tmp_path):
    """All its scripts are found and it can draw. What it draws needs the game's files."""
    page = Browser(tmp_path)
    try:
        with pytest.raises(RuntimeError, match='the stage failed: .*is not a function'):
            page.ask({'kind': 'nothing'}, 60)
    finally:
        page.close()


def test_the_page_needs_nobody_elses_server():
    ours = [file for file in stage_browser.STAGE.glob('*') if file.suffix in ('.js', '.html')]
    assert len(ours) > 5 and not [file.name for file in ours if '://' in file.read_text()]

"""The video library: what makes a video a different one, and what is kept."""

import os
import shutil
import time
from collections import namedtuple

import pytest

import replay_library
from replay_library import ROUGH_SECONDS, WORK, Library, fingerprint, title
from round_replay import Cast, build
from tests.replays import raw_match, tiny_video

KB = 1024
NOW = 2_000_000_000             # later than any test runs


@pytest.fixture
def shelves(tmp_path):
    return Library(tmp_path / 'videos', cap=10 * KB, free=0)


def put(shelves, match_id, name='1-a', size=KB, used=NOW, **options):
    source = os.path.join(shelves.workspace(), 'finished.mp4')
    with open(source, 'wb') as file:
        file.write(tiny_video(size, name[:1].encode()))
    return shelves.add(match_id, name, source, used, **options)


def matches(shelves):
    folder = shelves.root / fingerprint()
    return {p.name for p in folder.iterdir()} if folder.is_dir() else set()


def size(shelves):
    return sum(f.stat().st_size for f in (shelves.root / fingerprint()).rglob('*') if f.is_file())


# --- the key ----------------------------------------------------------------

def test_a_title_covers_everything_that_changes_the_picture():
    replay = build(raw_match(('red', (5, 'red0', 'blue0'))))

    def cast(names, linked=(), others=None):
        return Cast(replay, names, linked, others)
    plain = title('m1', 1, cast({'red0': 'Ming'}))
    assert plain == title('m1', 1, cast({'red0': 'Ming'}))
    others = [title('m1', 2, cast({'red0': 'Ming'})), title('m1', 1, cast({'red0': 'Alex'})),
              title('m1', 1, cast({'blue0': 'Ming'})),                    # told from the other side
              title('m1', 1, cast({'red0': 'Ming', 'red1': 'Sam'})),
              title('m1', 1, cast({'red0': 'Ming'}, others={'blue0': 'rival'})),
              # "enemy Sam" for an opponent who isn't linked, "Sam" for one who is
              title('m1', 1, cast({'red0': 'Ming', 'red1': 'Jo', 'blue0': 'Sam'})),
              title('m1', 1, cast({'red0': 'Ming', 'red1': 'Jo'}, others={'blue0': 'Sam'}))]
    assert len({plain, *others}) == len(others) + 1
    assert 'red0' not in plain and 'Ming' not in plain


def test_a_title_follows_the_replay_version(monkeypatch):
    cast = Cast(build(raw_match(('red', (5, 'red0', 'blue0')))), {'red0': 'Ming'})
    before = title('m1', 1, cast)
    monkeypatch.setattr(replay_library, 'REPLAY_VERSION', 999)
    assert title('m1', 1, cast) != before


def test_the_fingerprint_follows_every_file_that_draws_or_mixes(tmp_path, monkeypatch):
    """Copy the code, change one file at a time and see what counts."""
    here = os.path.dirname(replay_library.__file__)
    for file in os.listdir(here):
        if file.endswith('.py'):
            shutil.copy(os.path.join(here, file), tmp_path)
    shutil.copytree(os.path.join(here, 'stage'), tmp_path / 'stage')
    monkeypatch.setattr(replay_library, '__file__', str(tmp_path / 'replay_library.py'))
    look = fingerprint.__wrapped__
    before = look()
    assert before == look() == fingerprint()
    for name, counts in (('replay_sound', True), ('replay_chart', True), ('replay_ground', True),
                         ('replay_pace', True), ('replay_magnifier', True), ('round_replay', True),
                         ('replay_video', True), ('replay_assets', True), ('config', False),
                         ('stage_video', True), ('stage_floor', True), ('stage_recording', True),
                         ('stage/film.js', True), ('stage_reel', False), ('replay_inbox', False),
                         ('reel_video', False), ('reel_moments', False),
                         ('replay_view', False), ('match_tracker', False), ('database', False),
                         # What only says which rounds to watch, and in what words.
                         ('round_picks', False), ('win_chance', False)):
        with open(tmp_path / (name if '.' in name else f'{name}.py'), 'a') as file:
            file.write('\n# another line\n')
        after = look()
        assert (after != before) == counts, name
        before = after


# --- keeping ----------------------------------------------------------------

def test_what_goes_in_comes_out(shelves):
    assert shelves.get('m1', '1-a') is None and not shelves.has('m1', '1-a')
    assert put(shelves, 'm1')
    assert shelves.get('m1', '1-a') == tiny_video(KB, b'1') and shelves.has('m1', '1-a')
    assert shelves.get('m1', '2-a') is None and shelves.get('m2', '1-a') is None


def test_a_match_id_never_leads_out_of_the_library(shelves, tmp_path):
    for match_id in ('..', '../../x', 'a/b', '', 'x' * 49):
        assert not put(shelves, match_id) and shelves.get(match_id, '1-a') is None
        shelves.keep_only(match_id, [])
    assert matches(shelves) == set()


@pytest.mark.parametrize('damage', [
    lambda data: data[:-10], lambda data: data[:20], lambda data: b'', lambda data: data + b'x',
    lambda data: b'\0' * len(data), lambda data: tiny_video()[:8] + data],
    ids=['cut short', 'only a start', 'empty', 'too long', 'zeros', 'nonsense in front'])
def test_a_damaged_file_is_dropped_and_can_be_made_again(shelves, damage, caplog):
    put(shelves, 'm1')
    path, = (shelves.root / fingerprint() / 'm1').iterdir()
    path.write_bytes(damage(path.read_bytes()))
    assert not shelves.has('m1', '1-a') and shelves.get('m1', '1-a') is None
    assert not path.exists() and 'damaged' in caplog.text
    assert put(shelves, 'm1') and shelves.has('m1', '1-a')


def test_a_rough_video_is_kept_for_a_while_and_replaced_by_a_better_one(shelves):
    put(shelves, 'm1', rough=True)
    assert shelves.has('m1', '1-a')
    put(shelves, 'm1')
    path, = (shelves.root / fingerprint() / 'm1').iterdir()
    assert path.name == '1-a.mp4'

    put(shelves, 'm2', rough=True)
    path, = (shelves.root / fingerprint() / 'm2').iterdir()
    old = time.time() - ROUGH_SECONDS - 60
    os.utime(path, (old, old))
    assert not shelves.has('m2', '1-a') and not path.exists()


# --- the cap ----------------------------------------------------------------

def test_the_longest_unused_match_makes_room(shelves):
    for i in range(5):
        assert put(shelves, f'm{i}', size=2 * KB, used=1000 + i)
    assert size(shelves) == 10 * KB
    shelves.get('m0', '1-a')                    # watched, so now m1 is the longest unused
    assert put(shelves, 'new', size=3 * KB)
    assert matches(shelves) == {'m0', 'm3', 'm4', 'new'}
    assert size(shelves) <= 10 * KB


def test_the_cap_holds_whatever_comes(shelves):
    for i in range(60):
        put(shelves, f'm{i % 7}', name=f'{i}-a', size=KB + 97 * i, used=1000 + i)
        assert size(shelves) <= 10 * KB


def test_an_older_match_never_pushes_out_a_newer_one(shelves):
    for i in range(5):
        put(shelves, f'm{i}', size=2 * KB, used=1000 + i)
    assert not shelves.fits(KB, used=999) and not put(shelves, 'old', used=999)
    # One in between only gets what the older ones take, and nothing goes for nothing.
    assert not shelves.fits(5 * KB, used=1002) and not put(shelves, 'mid', size=5 * KB, used=1002)
    assert matches(shelves) == {f'm{i}' for i in range(5)}
    assert shelves.fits(3 * KB, used=1002) and put(shelves, 'mid', size=3 * KB, used=1002)
    assert matches(shelves) == {'mid', 'm2', 'm3', 'm4'}


def test_a_match_never_makes_room_for_itself_by_leaving(shelves):
    for i in range(10):
        assert put(shelves, 'm1', name=f'{i}-a')
    assert not put(shelves, 'm1', name='10-a')
    assert len(list((shelves.root / fingerprint() / 'm1').iterdir())) == 10


def test_adding_an_old_match_does_not_make_it_look_used(shelves):
    put(shelves, 'old', used=1000)
    put(shelves, 'old', name='2-a', used=1000)
    put(shelves, 'new', used=2000)
    assert put(shelves, 'big', size=9 * KB) and matches(shelves) == {'new', 'big'}


def test_a_full_disk_is_left_alone(shelves, monkeypatch):
    disk = namedtuple('usage', 'total used free')
    monkeypatch.setattr(replay_library.shutil, 'disk_usage', lambda path: disk(100, 0, 50 * KB))
    shelves._free = 49 * KB
    assert shelves.fits(KB, NOW) and put(shelves, 'm1')
    shelves._free = 50 * KB
    assert not shelves.fits(KB, NOW) and not put(shelves, 'm2')
    assert shelves.has('m1', '1-a')             # what is there stays


def test_a_library_of_nothing_keeps_nothing(tmp_path):
    shelves = Library(tmp_path / 'videos', cap=0, free=0)
    assert not put(shelves, 'm1') and shelves.get('m1', '1-a') is None


# --- starting ---------------------------------------------------------------

def test_starting_clears_out_other_versions_and_unfinished_work(shelves):
    put(shelves, 'm1')
    put(shelves, 'm2', used=1000)
    (shelves.root / 'otherversion' / 'm1').mkdir(parents=True)
    (shelves.root / WORK / 'tmp1' / 'shooty-replay-x').mkdir(parents=True)
    again = Library(shelves.root, cap=KB, free=0)       # and with less room than before
    assert again.has('m1', '1-a') and not again.has('m2', '1-a')
    assert [p.name for p in shelves.root.iterdir()] == [fingerprint()]


def test_videos_with_names_nobody_uses_any_more_go(shelves):
    for name in ('1-a', '1-b', '2-a'):
        put(shelves, 'm1', name=name, used=1000)
    shelves.keep_only('m1', ['1-b', '2-a', '3-a'])
    assert [shelves.has('m1', n) for n in ('1-a', '1-b', '2-a')] == [False, True, True]
    assert (shelves.root / fingerprint() / 'm1').stat().st_mtime == 1000
    shelves.keep_only('gone', ['1-a'])

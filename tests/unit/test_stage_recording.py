"""A match as its replay file has it."""

import math

import numpy as np
import pytest

import config
import stage_recording
from round_replay import Cast, build, tell
from stage_recording import Recorded, Recordings, slim
from tests.replays import raw_match, spot
from tests.stages import SHIFT, fake_vrfkit, floors, view

MATCH = '1a2b3c4d-0000-4000-8000-00000000abcd'
ROUNDS = [('red', (5, 'red0', 'blue0'), (9, 'blue1', 'red1')), ('blue', (4, 'blue2', 'red2'))]
FLAT = floors()


def recorded(number=1, rounds=ROUNDS, made=None, **how):
    replay = build(raw_match(*rounds))
    cast = Cast(replay, {'red0': 'Ming'})
    facts, ways = slim(made or view(rounds, **how))
    facts['ways'] = {int(name[1:]): way for name, way in ways.items()}
    return Recorded(facts, tell(replay, number, cast), cast, FLAT)


def test_everybody_is_where_they_were_on_the_matchs_own_clock():
    motion = recorded()
    assert motion.exact and motion.start < -20_000          # also while people still bought
    states = motion.at(1000)
    assert set(states) == set(range(10))
    for i, state in states.items():
        where = spot(('red', 'blue')[i // 5] + str(i % 5))
        assert state.at == pytest.approx((where['x'], where['y'], 0), abs=.1) and state.crouch == 0
    # The file's clock is a little off, and the kills tell by how much.
    assert [d.t for d in motion.deaths] == pytest.approx([5000, 9000])
    assert [(d.who, d.by) for d in motion.deaths] == [(5, 0), (1, 6)]
    assert SHIFT > 0 and [f.t for f in motion.fires] == pytest.approx([4800, 4900, 5000, 8800, 8900, 9000])


def test_whoever_shoots_looks_at_who_they_shoot():
    motion = recorded()
    shooter = motion.at(4900)[0]
    assert shooter.yaw == pytest.approx(math.pi / 2, abs=.01) and shooter.pitch == pytest.approx(-math.radians(2), abs=.001)
    assert motion.fires[0].way == pytest.approx((math.pi / 2, 0)) and motion.fires[0].gun == 'Vandal'


def test_a_crouch_and_a_jump_are_told_from_the_height():
    states = recorded(crouched=['red3'], jumping=['red4']).at(1000)
    assert states[3].crouch == pytest.approx(1) and states[3].at[2] == pytest.approx(0, abs=.1)
    assert states[4].crouch == -1 and states[4].at[2] == pytest.approx(79.7, abs=.1)


def test_the_dead_are_gone_until_they_are_revived():
    motion = recorded()
    assert 5 in motion.at(4990) and 5 not in motion.at(5010) and 5 not in motion.at(20_000)
    made = view(ROUNDS)
    fell = next(e['t'] for e in made['events'] if e['kind'] == 'kill')
    made['events'].append({'kind': 'revive', 't': fell + 3000, 'p': 105, 'caster': 108})
    track = next(t for t in made['tracks'] if t['p'] == 105)
    x, y = spot('blue0').values()
    track['samples'] = [n for k in range(0, len(track['samples']), 6) if track['samples'][k] < fell + 1
                        for n in track['samples'][k:k + 6]]
    track['samples'] += [n for t in range(fell + 3000, fell + 9000, 50) for n in (t, x, y, 100.3, 0, 0)]
    motion = recorded(made=made)
    assert 5 not in motion.at(7000) and 5 in motion.at(8100)


def test_health_and_guns():
    motion = recorded()
    assert motion.health(0, 1000) == (100, 50) and motion.health(5, 5001)[0] == 0
    assert motion.gun(0, motion.start + 1) == 'Classic' and motion.gun(0, 0) == 'Vandal'


def test_a_step_is_filled_in_but_a_teleport_is_not():
    made = view(ROUNDS)
    way = made['tracks'][0]['samples']
    at = next(k for k in range(0, len(way), 6) if way[k] == 32_000)
    way[at + 7], way[at + 13] = way[at + 1] + 20, way[at + 1] + 3000
    motion = recorded(made=made)
    x = spot('red0')['x']
    zero = 30_000 + SHIFT
    assert motion.at(32_025 - zero)[0].at[0] == pytest.approx(x + 10, abs=.2)
    assert motion.at(32_060 - zero)[0].at[0] == pytest.approx(x + 20, abs=.2)
    assert motion.at(32_090 - zero)[0].at[0] == pytest.approx(x + 3000, abs=.2)


def test_between_two_samples_nothing_jolts_and_whoever_stands_still_does():
    made = view(ROUNDS)
    way, x, zero = made['tracks'][0]['samples'], spot('red0')['x'], 30_000 + SHIFT
    at = next(k for k in range(0, len(way), 6) if way[k] == 32_000)
    for n in range(1, len(way[at:]) // 6):              # off they go, for a second
        way[at + n * 6 + 1] = x + 150 - 150 * math.cos(math.pi * min(n, 20) / 20)
    motion = recorded(made=made)
    here = np.array([motion.at(t - zero)[0].at[0] for t in range(31_900, 33_200, 5)])
    speed = np.diff(here) / .5                          # m a second
    assert speed.max() == pytest.approx(4.7, abs=.2) and speed.min() > -.05
    assert np.abs(np.diff(speed)).max() < .25           # a line from one to the next has corners of 0.7
    assert np.ptp(here[:20]) < .11 and np.ptp(here[-30:]) < .11


def test_the_file_of_another_match_is_refused():
    others = view(ROUNDS)
    others['players'][0]['agent'] = 'Iris'
    with pytest.raises(ValueError, match='other players'):
        recorded(made=others)
    with pytest.raises(ValueError, match='fewer rounds'):
        recorded(2, made=view(ROUNDS[:1]))


def test_a_file_is_read_and_kept_small(tmp_path, monkeypatch):
    monkeypatch.setattr(config, 'DATA_DIR', str(tmp_path))
    fake_vrfkit(tmp_path / 'vrfkit', MATCH, view(ROUNDS))
    (tmp_path / 'match.vrf').write_bytes(b'a replay')
    (tmp_path / 'broken.vrf').write_bytes(b'something else')
    kept = Recordings()
    assert not kept.has(MATCH) and kept.load(MATCH) is None
    with pytest.raises(ValueError, match='this is no replay'):
        kept.keep(str(tmp_path / 'broken.vrf'))
    assert kept.keep(str(tmp_path / 'match.vrf')) == MATCH and kept.has(MATCH)
    assert [p.name for p in kept.folder.iterdir()] == [f'{MATCH}.npz']
    facts = kept.load(MATCH)
    assert facts['build'].endswith('13.11') and len(facts['ways']) == 10 and kept.load(MATCH) is facts
    assert facts['ways'][100].dtype == np.int32
    kept.path(MATCH).write_bytes(b'damaged')
    assert kept.load(MATCH) is None and kept.has(MATCH)


def test_only_the_newest_are_kept(tmp_path, monkeypatch):
    monkeypatch.setattr(config, 'DATA_DIR', str(tmp_path))
    monkeypatch.setattr(stage_recording, 'MOST_KEPT', 2)
    kept, ids = Recordings(), [f'{n:08d}-0000-0000-0000-000000000000' for n in range(4)]
    (tmp_path / 'match.vrf').write_bytes(b'a replay')
    for match_id in ids:
        fake_vrfkit(tmp_path / 'vrfkit', match_id, view(ROUNDS[:1]))
        kept.keep(str(tmp_path / 'match.vrf'))
    assert [kept.has(match_id) for match_id in ids] == [False, False, True, True]


@pytest.mark.parametrize('name', ['', None, '../x', 'match-1', MATCH + '/..'])
def test_nothing_but_a_match_id_becomes_a_path(name):
    assert not Recordings('/nowhere').has(name)

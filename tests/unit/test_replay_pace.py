"""A video stands still on every kill and runs faster where nothing happens."""

import pytest

from replay_pace import (AFTER_MS, BEFORE_MS, FAST, KILL_MS, LONGEST_MS, OTHER_MS, RESULT_MS,
                         Pace)
from round_replay import Cast, build, tell
from tests.replays import raw_match


def pace(*events):
    replay = build(raw_match(('red', *events)))
    return Pace(tell(replay, 1, Cast(replay, {})))


def test_the_clock_stands_still_on_a_kill_with_normal_speed_around_it():
    p = pace((10, 'red0', 'blue0'), (25, 'red0', 'blue1'))
    for i, t in enumerate((10_000, 25_000)):
        at = p.beats[i]
        for held in (0, KILL_MS / 2, KILL_MS - 1):
            assert p.at(at + held) == (t, i) and p.speed(at + held) == 0
        assert p.at(at - 100) == (pytest.approx(t - 100), i - 1) and p.speed(at - 100) == 1
        assert p.at(at + KILL_MS + 100) == (pytest.approx(t + 100), i)
    assert p.speed(1_000) == p.speed(p.beats[1] - 2_000) == FAST


def test_kills_at_the_same_instant_are_shown_one_after_the_other():
    p = pace((10, 'red0', 'blue0'), (10, 'red1', 'blue1'), (10.2, 'red2', 'blue2'))
    first, second, third = p.beats
    assert second - first == KILL_MS and third - second == pytest.approx(KILL_MS + 200)
    assert p.ends == [v + KILL_MS for v in p.beats]
    assert [p.at(v + 10)[1] for v in p.beats] == [0, 1, 2]


def test_a_wait_is_sped_up_and_a_long_one_takes_only_so_long():
    p = pace((9, 'red0', 'blue0'), (90, 'red0', 'blue1'))
    lead = 9_000 - BEFORE_MS
    assert p.beats[0] == pytest.approx(lead / FAST + BEFORE_MS)
    assert p.beats[1] - p.beats[0] == pytest.approx(KILL_MS + AFTER_MS + LONGEST_MS + BEFORE_MS)
    assert p.speed(p.beats[1] - 2_000) == pytest.approx(
        (81_000 - AFTER_MS - BEFORE_MS) / LONGEST_MS)
    assert p.result == p.beats[1] + KILL_MS and p.length == p.result + RESULT_MS


def test_a_video_can_start_before_the_barriers_drop():
    replay = build(raw_match(('red', (3, 'red0', 'blue0'))))
    told = tell(replay, 1, Cast(replay, {}))
    early, normal = Pace(told, -5_000), Pace(told)
    assert early.at(0) == (-5_000, -1) and early.speed(0) == FAST
    assert early.beats[0] == pytest.approx(normal.beats[0] + 5_000 / FAST)
    seen = [early.at(v)[0] for v in range(0, int(early.length), 40)]
    assert seen == sorted(seen) and early.at(early.when(1_000))[0] == pytest.approx(1_000)


def test_a_short_wait_keeps_its_speed():
    p = pace((1, 'red0', 'blue0'), (3, 'red0', 'blue1'))
    assert p.beats == [1_000, 3_000 + KILL_MS]


def test_time_only_runs_forwards_and_reaches_the_end():
    p = pace((4, 'red0', 'blue0'), (30, 'plant', 'red0'), (60, 'blue1', 'red1'),
             (74, 'defuse', 'blue1'))
    seen = [p.at(v) for v in range(0, int(p.length), 40)]
    assert seen == sorted(seen) and seen[0] == (0, -1) and seen[-1][1] == 3
    assert p.result == p.beats[3] + OTHER_MS
    assert p.at(p.length)[0] == pytest.approx(74_000 + RESULT_MS)


def test_a_time_in_the_round_is_found_in_the_video():
    p = pace((10, 'red0', 'blue0'), (10, 'red1', 'blue1'), (60, 'red2', 'blue2'))
    assert p.when(10_000) == p.beats[0] and p.when(60_000) == p.beats[2]
    for t in (0, 3_000, 10_050, 30_000, 59_900):
        assert p.at(p.when(t))[0] == pytest.approx(t)
    assert p.when(10 ** 9) == p.length

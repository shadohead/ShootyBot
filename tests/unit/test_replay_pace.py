"""A video runs in real time around what happened and faster in between."""

import pytest

from replay_pace import AFTER_MS, BEFORE_MS, FAST, LONGEST_MS, RESULT_MS, Pace
from round_replay import Cast, build, tell
from tests.replays import raw_match


def pace(*events):
    replay = build(raw_match(('red', *events)))
    return Pace(tell(replay, 1, Cast(replay, {})))


def test_everything_that_happened_plays_at_normal_speed():
    p = pace((10, 'red0', 'blue0'), (28, 'red0', 'blue1'), (29, 'red0', 'blue2'))
    for t in (10_000, 28_000, 29_000):
        for near in (t - BEFORE_MS, t, t + AFTER_MS - 1):
            assert p.speed(near) == 1
        assert p.to_video(t + 500) - p.to_video(t) == pytest.approx(500)
    assert p.speed(5_000) == p.speed(20_000) == FAST


def test_a_wait_is_sped_up_and_a_long_one_takes_only_so_long():
    p = pace((9, 'red0', 'blue0'), (90, 'red0', 'blue1'))
    assert p.to_video(8_000) == pytest.approx(8_000 / FAST)
    start, end = 9_000 + AFTER_MS, 90_000 - BEFORE_MS
    assert p.to_video(end) - p.to_video(start) == pytest.approx(LONGEST_MS)
    assert p.speed(50_000) == pytest.approx((end - start) / LONGEST_MS)
    assert p.length == pytest.approx(8_000 / FAST + BEFORE_MS + AFTER_MS + LONGEST_MS
                                     + BEFORE_MS + RESULT_MS)


def test_a_short_wait_keeps_its_speed():
    p = pace((1, 'red0', 'blue0'), (4.5, 'red0', 'blue1'))      # 1 s between the two
    assert p.length == 4_500 + RESULT_MS and p.to_video(3_000) == 3_000


def test_both_clocks_only_run_forwards_and_agree():
    p = pace((4, 'red0', 'blue0'), (30, 'plant', 'red0'), (60, 'blue1', 'red1'),
             (74, 'defuse', 'blue1'))
    times = [p.to_round(v) for v in range(0, int(p.length), 40)]
    assert times == sorted(times) and times[0] == 0
    assert p.to_round(p.length) == pytest.approx(74_000 + RESULT_MS)
    for t in range(0, 77_000, 500):
        assert p.to_round(p.to_video(t)) == pytest.approx(t)

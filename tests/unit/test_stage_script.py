"""Through whose eyes a round is seen in 3D, and what is heard."""

import pytest

import replay_sound
from round_replay import Cast, build, tell
from stage_motion import Death, Fire, State
from stage_script import JOIN_MS, LEAD_MS, LEAST_MS, RESULT_MS, TAIL_MS, Script, Take
from stage_sound import FAINTEST, OTHERS, heard, in_turn
from tests.replays import raw_match


def told(*events, winner='red', number=1):
    replay = build(raw_match((winner, *events)))
    cast = Cast(replay, {'red0': 'Ming', 'red1': 'Alex'})
    return tell(replay, number, cast), cast


def test_it_is_always_one_of_ours_that_is_followed():
    story, cast = told((5, 'red0', 'blue0'), (15, 'blue1', 'red1'), (25, 'blue2', 'blue3'), (35, 'plant', 'red2'),
                       (45, 'defuse', 'blue4'))
    takes = Script(story, cast, -5000).takes
    # Their own accident and their defuse are nobody's of us.
    assert [t.who for t in takes] == [0, 1, 2]
    assert takes[0] == Take(0, 5000 - LEAD_MS, 5000 + TAIL_MS)


def test_two_moments_of_one_player_become_one_take():
    story, cast = told((5, 'red0', 'blue0'), (6, 'red0', 'blue1'), (20, 'red0', 'blue2'))
    takes = Script(story, cast, 0).takes
    assert takes == [Take(0, 5000 - LEAD_MS, 6000 + TAIL_MS), Take(0, 20000 - LEAD_MS, 20000 + TAIL_MS)]
    assert takes[1].start - takes[0].end >= JOIN_MS


def test_somebody_elses_moment_right_after_goes_back_a_little():
    story, cast = told((5, 'red0', 'blue0'), (5.2, 'red1', 'blue1'))
    first, second = Script(story, cast, 0).takes
    assert second.start == 5200 - LEAST_MS < first.end


def test_it_does_not_begin_before_anybody_is_there():
    story, cast = told((1, 'red0', 'blue0'))
    assert Script(story, cast, -500).takes[0].start == -500


def test_the_result_comes_after_the_last_take():
    story, cast = told((5, 'red0', 'blue0'), (15, 'red1', 'blue1'))
    script = Script(story, cast, 0)
    assert script.begins == [0, LEAD_MS + TAIL_MS] and script.result == 2 * (LEAD_MS + TAIL_MS)
    assert script.length == script.result + RESULT_MS


def test_a_round_without_a_moment_of_ours_has_no_takes():
    story, cast = told((5, 'blue2', 'blue3'))
    script = Script(story, cast, 0)
    assert not script.takes and not script.length


def test_a_clip_has_only_its_moments_through_the_eyes_of_its_star():
    story, cast = told((5, 'red0', 'blue0'), (15, 'blue1', 'red1'), (25, 'red0', 'blue1'), (40, 'blue2', 'red0'),
                       (50, 'red2', 'blue2'))
    script = Script(story, cast, 0, only=(1, 2, 4), star=0, result_ms=0)
    # Alex's death is seen by the star, and what comes after the star fell by whoever did it.
    assert [t.who for t in script.takes] == [0, 0, 2] and script.length == script.result


# --- the sound ---------------------------------------------------------------

class Motion:
    """Everybody stands 10 m apart in a row."""

    def __init__(self, *fires):
        self.fires = [Fire(t, who, 'Vandal', None, (0, 0)) for t, who in fires]
        self.deaths = [Death(9000, 1, State((1000, 0, 0), 0, 0), 5)]

    def at(self, t):
        return {i: State((1000 * i, 0, 0), 0, 0) for i in range(10)}


def test_every_shot_that_is_seen_is_heard_where_it_is():
    story, cast = told((5, 'red0', 'blue0'))
    script = Script(story, cast, 0)
    shots = [c for c in heard(story, cast, Motion((100, 0), (4900, 0), (5000, 0), (5005, 0), (5100, 1), (5200, 9)), script)
             if c.sound == 'vandal']
    begin = 5000 - LEAD_MS
    # The first is before the take, and the one 5 ms after another is the same.
    assert [c.at for c in shots] == [4900 - begin, 5000 - begin, 5100 - begin, 5200 - begin]
    own, _, near, far = (c.level for c in shots)
    assert own == 0 and near == pytest.approx(OTHERS - 1.9, abs=.1) and FAINTEST <= far < near


def test_the_spike_beeps_with_the_rounds_own_clock_across_a_cut():
    story, cast = told((5, 'plant', 'red0'), (20, 'red1', 'blue1'))
    script = Script(story, cast, 0)
    beeps = [c.at for c in heard(story, cast, Motion(), script) if c.sound == 'beep']
    begin, take = script.begins[1], script.takes[1]
    assert beeps and all((at - begin + take.start - 5000) % 1000 == 0 for at in beeps if at >= begin)


def test_the_verdict_comes_with_the_result_and_only_once():
    story, cast = told(*((5 + 8 * k, 'red0', f'blue{k}') for k in range(5)))
    script = Script(story, cast, 0)
    cues = heard(story, cast, Motion(), script)
    ace, = (c for c in cues if c.sound == 'ace')
    assert ace.at == script.result + replay_sound.LINE_MS
    assert [c.sound for c in cues if c.sound.startswith('kill')] == [f'kill {k}' for k in range(1, 6)]


def test_the_announcer_never_talks_over_himself():
    line = replay_sound.LINES['last player standing'].length * 1000
    cues = [replay_sound.Cue(at, 'last player standing', 0) for at in (0, 500, 9000)]
    cues += [replay_sound.Cue(600, 'beep', 0)]
    said = [c.at for c in in_turn(sorted(cues)) if c.sound != 'beep']
    assert said == [0, line, 9000]
    late = [replay_sound.Cue(at, 'last player standing', 0) for at in (0, 1, 2)]
    assert len(in_turn(late)) == 2              # too late to still be about it

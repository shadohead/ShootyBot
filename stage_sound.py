"""What a 3D replay sounds like: ``replay_sound``'s sounds, but as they were in the round.

A video on the map only has one shot per kill. Here every shot that is seen is heard, the
farther away the fainter. The spike beeps with the round's own clock, also across a cut.
"""

import math
from typing import List

from replay_sound import GUN, GUNS, LINE_MS, LINES, PATIENCE_MS, Cue, cues, gun_sound
from round_replay import Cast, Story
from stage_script import Script

NEAR = 8                        # metres; somebody else's gun this close is as loud as it gets,
OTHERS = -5                     # dB, which is this much below one's own
FAINTEST = -24
SAME_MS = 15                    # pellets, or two bullets that hit at once, are one shot


class _Clock:
    """The round in real time from start to end, as a ``replay_pace.Pace``."""

    def __init__(self, story: Story) -> None:
        self.beats = self.ends = [beat.t for beat in story.beats]
        self.result = story.end

    def when(self, t: float) -> float:
        return min(t, self.result)

    def at(self, video: float):
        return video, -1


def _shots(motion, who: int, start: float, end: float) -> List[Cue]:
    """The guns heard by somebody. A cue's time is still the round's."""
    found, last = [], {}
    for fire in motion.fires:
        if not start <= fire.t < end or not fire.gun or fire.t - last.get(fire.who, -math.inf) < SAME_MS:
            continue
        last[fire.who] = fire.t
        level = GUN
        if fire.who != who:
            here = motion.at(fire.t)
            ear = here.get(who) or next((d.state for d in motion.deaths if d.who == who), None)
            if not ear or fire.who not in here:
                continue
            metres = math.dist(ear.at, here[fire.who].at) / 100
            level = max(FAINTEST, OTHERS - 20 * math.log10(max(1, metres / NEAR)))
        found.append(Cue(fire.t, gun_sound(fire.gun), level))
    return found


def heard(story: Story, cast: Cast, motion, script: Script) -> List[Cue]:
    """Everything heard in the video, in order."""
    round_ = [c for c in cues(story, cast, _Clock(story)) if c.sound not in GUNS]
    after = [c for c in round_ if c.at >= story.end and (c.sound in LINES or c.sound == "explosion")]
    found = [c._replace(at=script.result + c.at - story.end) for c in after]
    said = set()
    for begin, take in zip(script.begins, script.takes):
        for cue in round_ + _shots(motion, take.who, take.start, take.end):
            if cue in after or cue in said or not take.start <= cue.at < take.end:
                continue
            if cue.sound in LINES:              # said once, though a take may go back to it
                said.add(cue)
            found.append(cue._replace(at=begin + cue.at - take.start))
    return in_turn(sorted(found, key=lambda c: c.at))


def in_turn(found: List[Cue]) -> List[Cue]:
    """One voice at a time: a cut can bring two lines of the announcer together."""
    free, kept = 0.0, []
    for cue in found:
        if cue.sound in LINES:
            at = max(cue.at, free)
            if at - cue.at > PATIENCE_MS + LINE_MS:
                continue
            cue, free = cue._replace(at=at), at + LINES[cue.sound].length * 1000
        kept.append(cue)
    return kept

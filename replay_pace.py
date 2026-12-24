"""How fast a round's video runs: a pause on every kill, faster in between.

Most of a round is walking, and the rest can be over in a second. So each kill
stops the clock, on the positions that were really recorded, for long enough to
see who got whom, even when several fall at once. The moments around it play at
normal speed, and the stretches between are sped up, just not so much that a
reposition can't be followed.

So a time in the video is not a time in the round. ``Pace`` converts between
them: the picture's clock is the round's, the scrub bar and the times a card
lists beside a video are the video's.
"""

from typing import List, NamedTuple, Tuple

from round_replay import Story

BEFORE_MS = 700                 # at normal speed on the way into something
AFTER_MS = 400                  # and out of it
KILL_MS = 1_000                 # the clock stands still on a kill
OTHER_MS = 500                  # and on a plant or defuse
RESULT_MS = 3_000               # how long the result stays up after the round
FAST = 4                        # times normal speed in between
LONGEST_MS = 5_000              # on screen; a longer wait runs faster still
SHORTEST_MS = 1_500             # of the round; less is not worth changing speed for


class Stretch(NamedTuple):
    """A part of the video at one speed. Times are ms."""
    video: float
    round: float
    speed: float
    beat: int                   # the latest one, -1 before any


class Pace:
    """``start`` is the time in the round at which the video begins, before 0
    when people are already moving while the buy phase runs out."""

    def __init__(self, story: Story, start: float = 0) -> None:
        self.over = max([story.end] + [b.t for b in story.beats])
        self.beats: List[float] = []        # when each one comes up in the video
        self.ends: List[float] = []         # and when the clock runs on after it
        self._parts: List[Stretch] = []
        self._video, self._round = 0.0, start       # where the last stretch ended
        for beat in story.beats:
            self._reach(beat.t)
            self.beats.append(self._video)
            hold = KILL_MS if beat.kind == "kill" else OTHER_MS
            self._parts.append(Stretch(self._video, beat.t, 0, len(self.beats) - 1))
            self._video += hold
            self.ends.append(self._video)
        self._reach(self.over)
        self.result = self._video           # when it is over and the result shows
        self._run(self.over + RESULT_MS, 1)
        self.length = self._video

    def _run(self, to: float, speed: float) -> None:
        if to > self._round:
            self._parts.append(
                Stretch(self._video, self._round, speed, len(self.beats) - 1))
            self._video += (to - self._round) / speed
            self._round = to

    def _reach(self, t: float) -> None:
        """Play on from the last beat to ``t``, skipping quickly through a wait."""
        calm = self._round + (AFTER_MS if self.beats else 0)
        wait = t - BEFORE_MS - calm
        if wait >= SHORTEST_MS:
            self._run(calm, 1)
            self._run(t - BEFORE_MS, max(FAST, wait / LONGEST_MS))
        self._run(t, 1)

    def _at(self, video: float) -> Stretch:
        return next((p for p in reversed(self._parts) if p.video <= video), self._parts[0])

    def at(self, video: float) -> Tuple[float, int]:
        """The time in the round and the latest beat at ``video`` ms."""
        part = self._at(video)
        return part.round + (video - part.video) * part.speed, part.beat

    def when(self, t: float) -> float:
        """The video time at which the round's clock first shows ``t``."""
        found = 0.0
        for part in self._parts:
            if part.round > t:
                break
            if part.speed == 0:
                if part.round == t:
                    return part.video
                continue
            found = part.video + (t - part.round) / part.speed
        return min(found, self.length)

    def speed(self, video: float) -> float:
        """Times normal speed; 0 while the clock stands still."""
        return self._at(video).speed

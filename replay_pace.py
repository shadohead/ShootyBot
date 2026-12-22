"""How fast a round's video runs: real time around what happened, faster between.

Most of a round is walking. Every kill, plant and defuse plays at normal speed
with a moment before and after it, and the stretches between are sped up, just
not so much that a reposition can't be followed.

So a time in the video is not a time in the round. ``Pace`` converts between
them: the picture's clock is the round's, the scrub bar and the times a card
lists beside a video are the video's.
"""

from typing import List, NamedTuple

from round_replay import Story

BEFORE_MS = 1_000               # at normal speed on the way into something
AFTER_MS = 1_500                # and out of it, long enough to read a kill
RESULT_MS = 3_000               # how long the result stays up after the round
FAST = 4                        # times normal speed in between
LONGEST_MS = 5_000              # on screen; a longer wait runs faster still
SHORTEST_MS = 1_500             # of the round; less is not worth changing speed for


class Stretch(NamedTuple):
    """A part of the round played at one speed, in ms."""
    round: float
    video: float
    speed: float


class Pace:
    def __init__(self, story: Story) -> None:
        self.over = max([story.end] + [b.t for b in story.beats])
        stops = sorted({b.t for b in story.beats} | {self.over})
        self._parts: List[Stretch] = []
        at = video = 0.0        # both clocks, where the last stretch ended
        for stop in stops:
            start = max(at, stop - BEFORE_MS)
            wait = start - at
            if wait >= SHORTEST_MS:
                speed = max(FAST, wait / LONGEST_MS)
                self._parts.append(Stretch(at, video, speed))
                video += wait / speed
                at = start
            end = max(at, stop + (RESULT_MS if stop == self.over else AFTER_MS))
            self._parts.append(Stretch(at, video, 1))
            video += end - at
            at = end
        self.length = video     # of the video

    def _part(self, value: float, clock: str) -> Stretch:
        return next((p for p in reversed(self._parts) if getattr(p, clock) <= value),
                    self._parts[0])

    def to_round(self, video: float) -> float:
        part = self._part(video, "video")
        return part.round + (video - part.video) * part.speed

    def to_video(self, t: float) -> float:
        part = self._part(t, "round")
        return part.video + (t - part.round) / part.speed

    def speed(self, t: float) -> float:
        """Times normal speed at ``t`` in the round."""
        return self._part(t, "round").speed

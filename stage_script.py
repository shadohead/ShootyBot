"""Through whose eyes a round is seen, and when: the cuts of a 3D replay.

Always one of ours: whoever makes a kill, or falls to one, or plants or defuses. Each
moment is shown in real time, from a little before it to a little after, and what lies
between is left out. When two people's moments are so close that one would hide the
other, the second goes back a little to show its own.

A clip for a night's reel is made the same way from only some of the moments.
"""

from typing import Collection, List, NamedTuple, Optional

from round_replay import SPIKE, Beat, Cast, Story

LEAD_MS = 2_600                 # shown before a moment
LEAST_MS = 1_300                # of that, however close the one before was
TAIL_MS = 900                   # and after it
JOIN_MS = 1_500                 # a shorter gap in the same eyes is not worth a cut
RESULT_MS = 2_600               # how long the result stays up


class Take(NamedTuple):
    """A stretch without a cut. ``start`` and ``end`` are ms in the round."""
    who: int
    start: float
    end: float


def eyes(beat: Beat, cast: Cast) -> Optional[int]:
    """Who of us to see a moment through, or None when it is none of ours."""
    if beat.kind != "kill":
        return beat.actor if cast.ours(beat.actor) else None
    if cast.ours(beat.actor) and beat.actor != beat.victim:
        return beat.actor
    return beat.victim if cast.ours(beat.victim) and beat.weapon != SPIKE else None


class Script:
    """``takes`` one after the other, and when each of them ``begins`` in the video."""

    def __init__(self, story: Story, cast: Cast, start: float, only: Optional[Collection[int]] = None,
                 star: Optional[int] = None, result_ms: float = RESULT_MS) -> None:
        """``start`` is the earliest time there is. ``only`` these beats are shown, through
        the eyes of ``star`` as long as they live."""
        self.takes: List[Take] = []
        for n, beat in enumerate(story.beats):
            if beat.t > story.end or only is not None and n not in only:
                continue
            fallen = story.beats[n - 1].fallen if n else frozenset()
            who = eyes(beat, cast) if star is None or star in fallen else star
            if who is not None:
                self._add(who, beat.t, start)
        self.begins: List[float] = []
        at = 0.0
        for take in self.takes:
            self.begins.append(at)
            at += take.end - take.start
        self.result = at                            # when the result shows
        self.length = at + result_ms if self.takes else 0

    def _add(self, who: int, t: float, start: float) -> None:
        last = self.takes[-1] if self.takes else None
        begin = max(start, t - LEAD_MS)
        if last and last.who == who and begin - last.end < JOIN_MS:
            self.takes[-1] = last._replace(end=max(last.end, t + TAIL_MS))
            return
        if last:
            begin = max(begin, min(last.end, t - LEAST_MS))
        self.takes.append(Take(who, begin, t + TAIL_MS))

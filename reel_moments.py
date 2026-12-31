"""Which moments of a night are worth a clip, and how fast each of them runs.

``find`` reads them out of a match's rounds: aces, rounds with many kills,
clutches, a spike defused in the last moment, and what went wrong in a way worth
laughing about. ``worth`` says how good one is, and nothing else does: what it is
comes first, and how much it turned the round (``win_chance``) sorts those of a kind.
``choose`` picks the ones for a reel and puts them in order.

A clip is a part of the round's own video (``replay_pace``). Even that is long: an
ace takes half a minute. So ``parts`` keeps what the moment is about at the speed it
has there and hurries through everything between.

No Discord, network, database or drawing here.
"""

from collections import Counter
from typing import Hashable, List, Mapping, NamedTuple, Optional, Sequence, Tuple

from match_facts import Facts
from replay_pace import Pace
from round_replay import SPIKE_MS, Beat, Cast, Story, stories
from win_chance import plays

MANY = 3                        # kills in a round that make a moment by themselves
QUICK_MS = 15_000               # it is said how long they took, when it wasn't longer
CLOSE_MS = 3_000                # on the spike when it was defused
WIPED_MS = 8_000                # in which all of us fell, once in ten matches

GREAT = 85                      # one like this is worth a reel by itself,
ENOUGH = 3                      # and so are this many that are only good
CLIPS = 6
LONGEST_MS = 60_000             # of a reel
AGAIN = 10                      # how much better the second of the same player has to be

TITLE_MS = 1_400                # each clip starts with a card that says who and what
LIVELY = 1.25                   # times the speed of the round's own video
LEAD_MS = 1_800                 # of that video before the first thing that matters,
BEFORE_MS = 500                 # before each of the others,
AFTER_MS = 300                  # and after them
OVER_MS = 2_000                 # or how long the result is seen, when that ended the round
WAIT_MS = 1_000                 # what is shown of the time between two of them, at the most


class Moment(NamedTuple):
    """Something that happened in one round. Players are indexes into the replay."""
    match: str
    story: Story
    cast: Cast
    kind: str                   # "feat", "wiped" or "alone"
    player: int                 # whose it is
    who: Hashable               # the same person in every match
    beats: Tuple[int, ...]      # what has to be seen of the round, in order
    kills: int = 0
    took: int = 0               # ms from the first of them to the last
    against: int = 0            # enemies left when they were the last of us, 0 if they weren't
    left: Optional[int] = None  # ms on the spike when they defused it, if that was close
    turned: float = 0           # what it added to the chance of winning, 0 in a lost round

    @property
    def funny(self) -> bool:
        return self.kind != "feat"

    @property
    def named(self) -> bool:
        """Whether it is one player's, or everyone's."""
        return self.kind != "wiped"


LEAST = 60                      # that a moment has to be worth
# By the number of kills: what they are worth, how much more when they turned the round,
# and how much more the closer together they were.
_SEVERAL = {3: (47, 20, 8), 4: (56, 20, 6), 5: (96, 8, 4)}


def worth(moment: Moment) -> float:
    """How much somebody wants to see it, on the scale of the tags in
    ``round_replay``. Below ``LEAST`` it isn't shown at all."""
    if moment.funny:
        return 66
    # Kills are easy when the others are nearly beaten, whatever their number.
    hard, several = min(moment.turned, 1), 0.0
    if moment.kills >= MANY:
        base, by_far, quick = _SEVERAL[min(moment.kills, 5)]
        several = base + by_far * hard + quick * max(0, 1 - moment.took / QUICK_MS)
    stand = 0.0
    if moment.against:
        # One that the clock or the spike won has less to see.
        done = moment.kills + (moment.story.ending == "Spike defused")
        stand = 68 + 5 * moment.against + 12 * hard - 6 * max(0, moment.against - done)
    late = 0.0 if moment.left is None else 72 + 12 * (1 - moment.left / CLOSE_MS) + 6 * hard
    best, *others = sorted((several, stand, late), reverse=True)
    return best + 6 * sum(other > 0 for other in others) - 6 * (moment.story.won is False)


# ---------------------------------------------------------------------------
# Finding them
# ---------------------------------------------------------------------------

def _alone(story: Story, cast: Cast) -> Optional[Tuple[int, int, int]]:
    """Who was the last of us in the end: since which beat, who, and against how
    many. A revive ends it, as in ``round_replay.tell``."""
    found = None
    for n, beat in enumerate(story.beats):
        if beat.t > story.end:
            break
        if beat.us > 1:
            found = None
        elif beat.us == 1 and beat.them:
            who = next((i for i in range(len(cast.team))
                        if cast.ours(i) and i not in beat.fallen), None)
            if found is None or found[1] != who:
                found = n, who, beat.them
    return found


def _killed(beat: Beat, cast: Cast) -> bool:
    """Whether one of us killed one of them."""
    return beat.kind == "kill" and cast.ours(beat.actor) and not cast.ours(beat.victim)


def _feat(match: str, story: Story, cast: Cast, player: int, who: Hashable,
          live: Sequence[int], alone) -> Optional[Moment]:
    """What a player did in a round, if it is anything."""
    beats, planted = story.beats, next((b.t for b in story.beats if b.kind == "plant"), None)
    kills = [n for n in live if beats[n].actor == player and _killed(beats[n], cast)]
    since = against = 0
    if alone and alone[1] == player and alone[2] > 1 and story.won:
        since, _, against = alone
    left = next((planted + SPIKE_MS - beats[n].t for n in live if beats[n].kind == "defuse"
                 and beats[n].actor == player and planted is not None), None)
    if left is not None and not 0 < left <= CLOSE_MS:
        left = None
    if len(kills) < MANY and not against and left is None:
        return None
    if against and len(kills) <= MANY:      # it starts when they are on their own
        kills = [n for n in kills if n > since]
    seen = set(kills) | ({since} if against else set())
    if against or left is not None:
        seen |= {n for n in live if beats[n].kind == "defuse" and beats[n].actor == player}
    took = beats[kills[-1]].t - beats[kills[0]].t if kills else 0
    return Moment(match, story, cast, "feat", player, who, tuple(sorted(seen)), len(kills), took,
                  against, left)


def _funny(match: str, story: Story, cast: Cast, squad: Mapping[int, Hashable],
           live: Sequence[int]) -> List[Moment]:
    """All of us gone in no time, and dying with no enemy involved."""
    beats, found = story.beats, []

    def add(kind: str, seen: Sequence[int], took: int = 0) -> None:
        fell = [beats[n].victim for n in seen if beats[n].victim in squad]
        if fell:
            found.append(Moment(match, story, cast, kind, fell[-1], squad[fell[-1]], tuple(seen),
                                took=took))
    ours = [n for n in live if beats[n].kind == "kill" and cast.ours(beats[n].victim)]
    took = beats[ours[-1]].t - beats[ours[0]].t if ours else 0
    if len(ours) == cast.team.count(cast.us) == 5 and took <= WIPED_MS:
        add("wiped", ours, took)
    for n in ours:
        # The explosion of the spike is no accident, and after the last enemy it isn't funny.
        if beats[n].actor in (None, beats[n].victim) and not beats[n].weapon and beats[n].them:
            add("alone", (n,))
    return found


def find(match: str, replay: dict, cast: Cast, squad: Mapping[int, Hashable]) -> List[Moment]:
    """The best moment of every round of a match that has one. Only those of the
    ``squad`` count, as somebody we were matched with means nothing to anyone. It says
    who a player is, for telling a night's matches together."""
    found = []
    turned = {(play.round, play.player): play.worth for play in plays(Facts(replay), cast.us)}
    for story in stories(replay, cast):
        live = [n for n, beat in enumerate(story.beats) if beat.t <= story.end]
        alone = _alone(story, cast)
        feats = (_feat(match, story, cast, i, who, live, alone) for i, who in squad.items())
        here = [m._replace(turned=turned.get((story.number, m.player), 0)) for m in feats if m]
        here = [m for m in (*here, *_funny(match, story, cast, squad, live))
                if worth(m) >= LEAST]
        if here:
            found.append(max(here, key=worth))
    return found


def _seconds(ms: float) -> str:
    seconds = max(1, round(ms / 1000))
    return f"in {seconds} second{'s' * (seconds > 1)}"


def said(moment: Moment) -> Tuple[str, str]:
    """What a moment is, in as few words as can be, and what else there is to it."""
    if moment.kind == "wiped":
        return "All five gone", _seconds(moment.took)
    if moment.kind == "alone":
        return "Own goal", "No enemy needed"
    several = "Ace" if moment.kills >= 5 else f"{moment.kills} kills"
    late = f"{moment.left / 1000:.1f} s left" if moment.left is not None else ""
    if moment.kills >= 5:
        return several, (f"and a 1v{moment.against}" if moment.against else
                         _seconds(moment.took) if moment.took <= QUICK_MS else "")
    if moment.against:
        return f"1v{moment.against}", (f"defused with {late}" if late else
                                       f"with {several}" if moment.kills >= 4 else "")
    if late:
        return late, "on the defuse"
    return several, _seconds(moment.took) if moment.took <= QUICK_MS else ""


def in_words(moment: Moment, map_name: str) -> str:
    """For who can't watch the reel."""
    name = f"{moment.cast.short(moment.player)}: " if moment.named else ""
    return " ".join(filter(None, (name + said(moment)[0], said(moment)[1], "on", map_name)))


# ---------------------------------------------------------------------------
# How a clip runs
# ---------------------------------------------------------------------------

class Part(NamedTuple):
    """From where to where in the round's video, and how many times as fast."""
    start: float
    end: float
    rate: float

    @property
    def length(self) -> float:
        return (self.end - self.start) / self.rate

    @property
    def hurried(self) -> bool:
        return self.rate > LIVELY


def shows_end(moment: Moment, waits: float) -> bool:
    """Whether a clip goes on to how the round ended, ``waits`` ms after its last beat.

    That belongs to a clutch, to whatever ended it, and to an ace: with a revive it goes on
    after that, and the clip would stop with an enemy still standing."""
    return bool(moment.against) or moment.kills >= 5 or waits <= WAIT_MS


def parts(moment: Moment, pace: Pace) -> List[Part]:
    """The clip of a moment, as parts of its round's video that follow each other."""
    first, last = moment.beats[0], moment.beats[-1]
    stops = [(pace.beats[n] - BEFORE_MS, pace.ends[n] + AFTER_MS) for n in moment.beats]
    stops[0] = max(0, pace.beats[first] - LEAD_MS), stops[0][1]
    if shows_end(moment, pace.result - pace.ends[last]):
        stops.append((pace.result, pace.result + OVER_MS))
    found = [Part(*stops[0], LIVELY)]
    for start, end in stops[1:]:
        gap = start - found[-1].end
        if gap > 0:
            found.append(Part(found[-1].end, start, max(LIVELY, gap / WAIT_MS)))
        found.append(Part(found[-1].end, end, LIVELY))
    return found


def length(moment: Moment) -> float:
    """How long its clip takes with its title, in ms. One that starts right with the round
    can take half a second more, as where people set off isn't known here."""
    return TITLE_MS + sum(part.length for part in parts(moment, Pace(moment.story)))


# ---------------------------------------------------------------------------
# Which ones, and in which order
# ---------------------------------------------------------------------------

def choose(found: Sequence[Moment]) -> List[Moment]:
    """The moments of a night's reel in the order it shows them, or none when nothing
    that night is worth one. ``found`` has them as they happened.

    Nobody gets a third clip before everyone with a good moment has one, and one thing
    to laugh about is enough."""
    left, picked, had, room = list(found), [], Counter(), LONGEST_MS

    def wanted(moment: Moment) -> Tuple[bool, float]:
        already = had[moment.who]
        return already < 2 or moment.funny, worth(moment) - AGAIN * already
    while left and len(picked) < CLIPS:
        best = max(left, key=wanted)
        left.remove(best)
        takes = length(best)
        if takes > room or best.funny and any(m.funny for m in picked):
            continue
        picked.append(best)
        had[best.who] += not best.funny
        room -= takes
    if len(picked) < ENOUGH and not any(worth(m) >= GREAT for m in picked):
        return []
    # It starts strong and ends with the best. What lies between is told as it happened.
    ranked = sorted((m for m in picked if not m.funny), key=worth, reverse=True)
    ends = ranked[1:2], ranked[:1]
    return [*ends[0], *(m for m in found if m in picked and m not in ranked[:2]), *ends[1]]

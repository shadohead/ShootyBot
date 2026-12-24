"""The last word on a face-off: one cheeky line, in the tone of the accolades.

A line may tease, but it has to be true of the numbers it stands under. One that is only true
of some of them has a condition, and one about the loser is only used when a single player
came last. The same face-off always gets the same line, so it doesn't change when the picture
is drawn again, and another one most likely gets a different line.
"""

from typing import Callable, Dict, List, NamedTuple, Optional, Sequence, Tuple
from zlib import crc32

from faceoff import places

ROOM = 16                       # characters of a name
FITS = 52                       # ...and of a line that surely fits the picture


class Line(NamedTuple):
    text: str                                   # with {winner}, {loser} or {everyone}
    when: Callable[[float, float], bool] = lambda best, worst: True


EVERYTHING = "all"
# By what was compared, for the numbers of the best and the worst. In a face-off about
# everything those are how many stats they won.
LINES: Dict[str, Tuple[Line, ...]] = {
    EVERYTHING: (
        Line("Somebody check on {loser}", lambda best, worst: worst == 0),
        Line("{loser} should ask for a refund", lambda best, worst: worst == 0),
        Line("{winner} left {loser} nothing, not even the snacks", lambda best, worst: worst == 0),
        Line("{loser} came for the company", lambda best, worst: worst == 0),
        Line("{winner} drives, {loser} holds the map", lambda best, worst: best - worst > 2),
        Line("{loser} carried the bags", lambda best, worst: best - worst > 2),
        Line("{winner} sends {loser} back to the range", lambda best, worst: best - worst > 2),
        Line("{loser} is still warming up", lambda best, worst: best - worst > 2),
        Line("{winner} gets the front seat, {loser} the trunk", lambda best, worst: best - worst > 2),
        Line("{winner} by a whisker", lambda best, worst: best - worst < 3),
        Line("{loser} wants a recount", lambda best, worst: best - worst < 3),
        Line("Must have been {loser}'s chair", lambda best, worst: best - worst < 3),
        Line("{loser} demands a rematch", lambda best, worst: best - worst < 3),
        Line("Dinner is on {loser}"),
        Line("{winner} picks {loser}'s next agent"),
        Line("{winner} is allowed to brag now"),
        # When several came last there is only the winner to talk about.
        Line("{winner} won't shut up about this"),
        Line("{winner} gets the aux cord"),
        Line("{winner} runs this lobby"),
        Line("Please clap for {winner}"),
        Line("All hail {winner}"),
        Line("Autographs from {winner} after the game"),
        Line("{winner} was built different"),
    ),
    "acs": (
        Line("{winner} did the heavy lifting"),
        Line("{winner} is the main character"),
        Line("{loser} got a supporting role"),
        Line("{loser} was also there"),
        Line("{winner} ate, {loser} did the dishes"),
        Line("{winner} had the scoreboard framed"),
    ),
    "kd": (
        Line("{winner} takes more than they give", lambda best, worst: best > 1),
        Line("{loser} is a generous donor", lambda best, worst: worst < 1),
        Line("{loser} inspects a lot of floors", lambda best, worst: worst < 1),
        Line("{loser} has the best view of {winner}'s screen"),
        Line("{winner} forgot how to die", lambda best, worst: best >= 1.5),
        Line("{winner} trades up"),
        Line("{winner} is hard to get rid of"),
        Line("{loser} should try hiding"),
    ),
    "adr": (
        Line("{winner} is a wrecking ball"),
        Line("{loser} shoots foam darts"),
        Line("{loser} tickles, {winner} hurts"),
        Line("{winner} hits like a truck, {loser} like a scooter"),
        Line("{winner} left the bigger dents"),
        Line("{winner} doesn't do gentle"),
        Line("{loser} is a pacifist at heart"),
    ),
    "hs": (
        Line("{loser} needs glasses"),
        Line("{winner} gives free haircuts"),
        Line("{loser} is allergic to heads", lambda best, worst: worst < 15),
        Line("{loser} politely avoids faces", lambda best, worst: worst < 25),
        Line("{loser} aims for the belly", lambda best, worst: worst < 25),
        Line("{winner} is bad news for helmets"),
        Line("{winner} never looks at shoes"),
        Line("{winner} aims, {loser} hopes"),
        Line("{loser} should look up"),
    ),
    "kast": (
        Line("{winner} shows up, {loser} calls in sick"),
        Line("{loser} works from home"),
        Line("{winner} is employee of the month"),
        Line("{loser} takes long coffee breaks"),
        Line("{winner} always brings something"),
        Line("{winner} pulls their weight"),
        Line("{loser} is mostly decoration", lambda best, worst: worst < 60),
    ),
    "duel": (
        Line("{winner} kicks the door in"),
        Line("{winner} rings, {loser} gets the bill"),
        Line("{loser} checks corners face first", lambda best, worst: worst < 50),
        Line("{loser} is the crash test dummy", lambda best, worst: worst < 50),
        Line("{winner} says hello first"),
        Line("{winner} doesn't knock"),
        Line("{loser} should let {winner} go first"),
    ),
    "multi": (
        Line("{winner} buys in bulk"),
        Line("{winner} goes back for seconds"),
        Line("{loser} takes them one at a time"),
        Line("{winner} never stops at one"),
        Line("{loser} believes in sharing"),
        Line("Two for one at {winner}'s"),
    ),
    "clutch": (
        Line("{winner} has ice in their veins"),
        Line("Leave it to {winner}"),
        Line("{winner} does it better alone"),
        Line("{loser} needs adult supervision"),
        Line("{loser} is just lonely", lambda best, worst: worst == 0),
        Line("{loser} shouldn't be left alone"),
    ),
    "assists": (
        Line("{winner} is everybody's best friend"),
        Line("{winner} sets the table, others eat"),
        Line("{loser} works alone"),
        Line("{loser} skipped the group project"),
        Line("{winner} is a born wingman"),
        Line("{winner} helps, {loser} watches"),
    ),
}
EVEN = ("Nobody gets to brag", "Same score, different chairs", "One more to settle it",
        "Even the scoreboard shrugged", "Shake hands and queue again")
SHARED = ("{everyone} share the crown", "{everyone} have to share the trophy")


def listed(names: Sequence[str]) -> str:
    return ", ".join(names[:-1]) + " and " + names[-1] if len(names) > 1 else "".join(names)


def _short(name: str) -> str:
    return name if len(name) <= ROOM else name[:ROOM - 1].rstrip() + "…"


def _of(place: int, found: Sequence[int], names: Sequence[str]) -> List[str]:
    return [_short(name) for name, own in zip(names, found) if own == place]


def verdict(key: str, names: Sequence[str], values: Sequence[Optional[float]], seed: str) -> str:
    """What to say about these numbers. ``seed`` is what makes one face-off another one."""
    found = places(values)
    first, last = _of(1, found, names), _of(max(found), found, names)
    if len(first) == len(names):
        lines: Sequence[str] = EVEN
    elif len(first) > 1:
        lines = SHARED
    else:
        known = [value for value in values if value is not None]
        # Somebody without a number is last, but there is nothing to say about them.
        alone = len(last) == 1 and None not in values
        lines = [line.text for line in LINES[key] if (alone or "{loser}" not in line.text)
                 and line.when(max(known), min(known))]
    said = [line.format(winner=first[0], loser=last[0], everyone=listed(first)) for line in lines]
    said = [line for line in said if len(line) <= FITS] or [min(said, key=len)]
    return said[crc32(seed.encode()) % len(said)]

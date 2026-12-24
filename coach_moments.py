"""The rounds of a match one player should watch again, and what to ask of them.

Pure: it reads a saved replay (``round_replay``) and says what happened with a
question beside it, never why. The replay knows kills, times and places. It
does not know aim, sound or when utility was used, so those are asked about
instead of judged.
"""

from typing import Any, Dict, Iterable, List, NamedTuple, Optional, Tuple

from match_facts import Facts
from round_replay import Cast, Story, stories
from win_chance import Course, courses

MOMENTS = 3
NEAR = 10                       # metres to a teammate who counts as close by
HELD_MS = 8_000                 # a kill and then their own death within this
LEAD = 2
STANDOUT = 60                   # weight at which a round is shown to anyone


class Moment(NamedTuple):
    round: int
    t: int                      # round time, in ms
    kind: str
    what: str
    ask: str
    good: bool
    won: Optional[bool]
    weight: int
    swing: float = 0            # what it did to the chance of winning the round, which
                                # tells rounds apart that are the same otherwise


# What to look for when a stat is the goal, or was far below usual.
KINDS: Dict[str, Tuple[str, ...]] = {
    'hs': ('aim',),
    'fdr': ('first',),
    'mk2': ('held',),
    'adr': ('quiet', 'held'),
    'apr': ('unhelped',),
    'kd': ('ahead', 'untraded'),
    'dd': ('ahead', 'untraded'),
    'kast': ('quiet', 'untraded'),
    'surv': ('ahead', 'untraded', 'first'),
}


def _count(number: int, noun: str) -> str:
    return f"{number} {noun}{'' if number == 1 else 's'}"


def _seconds(ms: int) -> str:
    return "a second" if ms < 1_500 else f"{round(ms / 1000)} seconds"


def moments(replay: Dict[str, Any], puuids: Iterable[str]) -> List[Moment]:
    """Everything worth a second look for whichever of ``puuids`` played."""
    index = {p[0]: i for i, p in enumerate(replay['players'])}
    puuid = next((p for p in puuids if p in index), None)
    if puuid is None:
        return []
    cast = Cast(replay, {puuid: 'You'})         # told from this player's side
    chances = courses(Facts(replay), cast.us)
    return [m for story in stories(replay, cast)
            for m in _round(story, replay['rounds'][story.number - 1]['e'], index[puuid],
                            chances.get(story.number))]


def _round(story: Story, events: List[Dict[str, Any]], me: int, told: Optional[Course]
           ) -> List[Moment]:
    found: List[Moment] = []
    steps = told.steps if told else ()
    gained = sum(max(step.after - step.before, 0) for step in steps if step.player == me)
    dropped = next((step.before - step.after for step in steps if step.victim == me), 0)
    # Once a round is decided, what still happens in it says nothing.
    beats = [(i, b) for i, b in enumerate(story.beats) if b.t <= story.end]

    def add(kind, step, what, ask, weight, good=False):
        found.append(Moment(story.number, story.beats[step].t, kind, what, ask, good,
                            story.won, weight + (0 if good or story.won else 5),
                            gained if good else dropped))

    kills = [(i, b) for i, b in beats if b.kind == 'kill' and b.actor == me and b.good]
    death = next(((i, b) for i, b in beats if b.kind == 'kill' and b.victim == me), None)
    helped = [b for _, b in beats if me in b.assists]

    if len(kills) >= 3:
        took = kills[-1][1].t - kills[0][1].t
        what = ("An ace" if len(kills) >= 5 else f"{len(kills)} kills")
        add('multi', kills[0][0], f"{what} in {_seconds(took)}" if took < 20_000 else what,
            "What set it up, and can it be done again?", 50 + 12 * len(kills), good=True)

    last = next(((i, b) for i, b in beats if b.us == 1 and b.them and me not in b.fallen), None)
    if last and story.won is not None and all(b.us <= 1 for i, b in beats if i > last[0]):
        step, size = last[0], last[1].them
        if story.won:
            add('clutch', step, f"Won the 1v{size}", "How was the time used?",
                76 + 4 * size, good=True)
        elif size <= 2:
            add('lost clutch', step, f"The 1v{size} got away",
                "Where could they have been?", 70 - 6 * size)

    hits = [events[i]['h'] for i, _ in kills if events[i].get('h')]
    head, total = sum(h[0] for h in hits), sum(sum(h) for h in hits)
    if total >= 4 and head <= total / 5:
        add('aim', kills[0][0], f"{_count(len(hits), 'kill')} with {total} hits, "
            + (f"{head} to the head" if head else "none to the head"),
            "Where was the crosshair before they appeared?", 40 + total)

    others = [b for _, b in beats if b.kind == 'kill' and b.good and b.actor != me]
    if len(others) >= 3 and not helped:
        add('unhelped', max((i for i, b in beats if b in others), default=0),
            f"{len(others)} kills by teammates, no assist",
            "Whose fight could utility have joined?", 40 + 3 * len(others) - 6 * len(kills))

    if death is None:
        return found
    i, b = death
    keys = {tag.key for tag in b.tags}
    away = f", nearest teammate {b.helper[1]} m away" if b.helper else ""
    alone = bool(b.helper and b.helper[1] > NEAR)
    untraded = 'untraded' in keys
    if 'first' in keys:
        ask = ("Was there utility left to use first?" if not untraded else
               "What was the nearest teammate watching?" if not alone else
               "Could a teammate have held it too?" if story.side == 'defense' else
               "Could a teammate have gone in too?")
        add('first', i, "Died first, " + (f"not traded{away}" if untraded else "but got traded"),
            ask, 50 + 12 * untraded + 6 * (untraded and alone))
    elif untraded:
        add('untraded', i, f"Died and nobody traded it{away}",
            "Could the fight have been closer to a teammate?" if alone else
            "Did the nearest teammate know about the fight?", 44 + 6 * alone)
    if b.us + 1 - b.them >= LEAD and story.won is False:
        add('ahead', i, f"Died while {b.us + 1}v{b.them} up, and the round got away",
            "Was that fight needed?", 66 + b.us + 1 - b.them)
    if len(kills) == 1 and 0 <= b.t - kills[0][1].t <= HELD_MS and not story.won:
        add('held', kills[0][0], f"One kill, then down {_seconds(b.t - kills[0][1].t)} later",
            "Was there a move after the kill?", 58 - round((b.t - kills[0][1].t) / 1000))
    if not kills and not helped and 'first' not in keys and story.won is False:
        add('quiet', i, "No kill or assist this round",
            "Whose fight could be joined earlier?", 40 + min(b.t // 10_000, 10))
    return found


def choose(found: List[Moment], goal: Optional[str] = None,
           focus: Optional[str] = None) -> List[Moment]:
    """At most three rounds, in playing order: one for the goal, one for what
    went worst, one that went well, then whatever else stands out."""
    picked: List[Moment] = []

    def take(wanted) -> None:
        rounds = {m.round for m in picked}
        fits = [m for m in found if m.round not in rounds and wanted(m)]
        if fits and len(picked) < MOMENTS:
            picked.append(max(fits, key=lambda m: (m.weight, m.swing, m.round)))

    for key in (goal, focus):
        for kind in KINDS.get(key or '', ()):
            before = len(picked)
            take(lambda m: m.kind == kind)
            if len(picked) > before:
                break
    take(lambda m: m.good)
    # Leave the smaller things to the stats that ask for them.
    while len(picked) < MOMENTS:
        before = len(picked)
        take(lambda m: m.weight >= STANDOUT and m.kind not in {p.kind for p in picked})
        if len(picked) == before:
            break
    return sorted(picked, key=lambda m: m.round)

"""Where everybody is at any moment of a round, in all three dimensions, and where they
look: what ``stage_video`` puts on the stage.

``Guessed`` makes it from what is known about every match: where everybody was and looked
at each kill, plant and defuse, and who hurt whom. Between them people take
``replay_ground``'s guess at the way, over the map's real floor, and move on it as people
in Valorant do, which ``stage_moves`` knows. Before a kill the two of them come into each
other's sight the way it happens in the game: one or both step out from behind something,
mostly sideways, stop, and shoot. ``stage_recording`` has the same from a replay file,
where all of it is exact.

Positions are the game's, in centimetres, with z on the floor. Angles are radians: yaw 0
looks along x and grows towards y, and pitch is up.
"""

import math
from bisect import bisect_right
from random import Random
from typing import Dict, List, NamedTuple, Optional, Tuple

import numpy as np

import stage_moves as moves
from replay_ground import Ground, Tracks, Walk
from round_replay import Cast, Story
from stage_floor import Floors
from stage_moves import Aim, Step, draw, short

EYE, LOW_EYE = 176, 140         # cm above the floor, standing and crouched
CHEST, HEAD = 130, 165          # where a shot goes that only hit the body, and one that hit the head
BURST_MS = 900                  # no longer than this is anybody shown shooting at someone
FAR = 2_000                     # cm; seeing this far ahead is far enough
AHEAD = 1_500                   # cm; how far away a thing is that somebody looks at, when nobody knows what it is
ASIDE = tuple(math.radians(20 * k * side) for k in range(7) for side in ((1, -1) if k else (1,)))
STAYS = math.radians(40)        # nobody looks elsewhere for something this close to what they look at
CALM = math.radians(-1)         # where people look who aren't shooting, a little down
TOO_FAST = .8                   # cm a ms; nobody runs that
SAME_SPOT = 60                  # cm; closer than this is no teleport
AFTER_MS = 5_000                # life goes on for as long after a round's last moment

# Two people coming into each other's sight, measured like the numbers in ``stage_moves``.
IN_SIGHT = (245, 350, 600, 1000, 1800)          # ms before the kill
MOVES_IN = (((True, True), 61), ((True, False), 19), ((False, True), 18))   # the killer, the victim
WIDE = (40, 70, 120, 190, 290)                  # cm that somebody steps out
RUN_UP = (20, 45, 90, 170, 300)                 # cm, from where on they speed up for it
MOST_OUT, LEAST_OUT = 450, 30                   # cm; a longer or shorter way out is no peek
SIDES = tuple(math.radians(side * turn) for turn in (90, 75, 105, 60, 120) for side in (1, -1))
PACES = ((moves.RUN, 5), (moves.SWING, 2), (moves.QUIET, 3))
STANDS = (30, 70, 140, 280, 520)                # ms that somebody stands before they are shot
STILL_MOVING = .4                               # how many are shot on the move
KILLER_OFF = (.3, .8, 2.2, 5.3, 9.9)            # degrees beside the other when they come into sight
HURT_OFF = (.2, .4, 1.6, 4, 8)                  # of a victim who hit back
VICTIM_OFF = (.7, 1.5, 5, 11, 19)               # and of one who did not, but knew
UNAWARE = .27                                   # how many of those look elsewhere altogether
READY = (300, 600, 1000, 1500, 2300)            # ms before that in which they aim there already
REACT = (170, 190, 220, 260, 310)               # ms until they correct it
LINGER = (60, 130, 250, 420, 650)               # ms after a kill before they go on
ON_THEM = (.1, .15, .3, .6, 1.1)                # degrees beside the other from then on, of whoever hits
AT_THEM = (.4, 1, 2.2, 4, 7)                    # and of whoever doesn't
CROUCHES = .15                                  # how many crouch as they shoot, are shot, or wait
BLIND = math.radians(55)                        # beside the middle of the view, nothing is seen

# Shots a second.
RATES = {"classic": 6.75, "shorty": 3.3, "frenzy": 13, "ghost": 6.75, "bandit": 5, "sheriff": 4,
         "stinger": 16, "spectre": 13.33, "bucky": 1.1, "judge": 3.5, "bulldog": 10, "guardian": 5.25,
         "phantom": 11, "vandal": 9.75, "marshal": 1.5, "outlaw": 2.75, "operator": .6,
         "ares": 13, "odin": 15.6, "warden": 5.25}
TURNED = 350                    # ms somebody needs to turn from one enemy to the next
A_HIT = 45                      # damage of a usual hit
RATE = 9                        # of a gun that is newer than this list
PELLETS = ("shorty", "bucky", "judge")          # each hit is one of many from the same shot
NO_GUN = ("", "melee", "spike")
KNIFE = "Knife"


class State(NamedTuple):
    at: Tuple[float, float, float]
    yaw: float
    pitch: float
    crouch: float = 0           # up to 1, or -1 in the air


class Fire(NamedTuple):
    """One shot. ``to`` is where it went, or None when only its way is known."""
    t: float
    who: int
    gun: Optional[str]
    to: Optional[Tuple[float, float, float]]
    way: Optional[Tuple[float, float]] = None   # yaw and pitch


class Death(NamedTuple):
    t: float
    who: int
    state: State
    by: Optional[int]


def look(a, b) -> Tuple[float, float]:
    """Yaw and pitch from one point to another."""
    flat = math.dist(a[:2], b[:2])
    return math.atan2(b[1] - a[1], b[0] - a[0]), math.atan2(b[2] - a[2], flat or 1)


def above(at, up: float) -> Tuple[float, float, float]:
    return at[0], at[1], at[2] + up


class Stretch:
    """A way somebody takes, and the time they have for it."""

    def __init__(self, way: Walk, start: float, end: float, go: float, ready: float, rest: float) -> None:
        self.way, self.start, self.end = way, start, end
        self.go, self.ready = go, ready         # they set off no sooner, and are there by then
        self.rest = rest                        # cm along the way: a wait there is out of sight
        self.last: Optional[Step] = None        # how it ends, when that is decided already
        self.fight = False                      # whether it ends in one


class Duel:
    """A kill by somebody who could see the victim."""

    def __init__(self, beat, hits: int, gap: float, hurt: bool, rng: Random) -> None:
        self.t, self.killer, self.victim = beat.t, beat.actor, beat.victim
        self.burst = (hits - 1) * gap           # ms from the first hit to the last
        self.hurt, self.rng = hurt, rng         # whether the victim hit the killer
        self.sight = self.t - max(draw(rng, IN_SIGHT), self.burst + 150)
        self.aware = hurt or rng.random() > UNAWARE


class Guessed:
    exact = False
    reloads = ()                # nobody knows

    def __init__(self, story: Story, cast: Cast, ground: Ground, tracks: Tracks, floors: Floors,
                 hurt: Optional[Dict[Tuple[int, int], int]] = None) -> None:
        """``hurt``: how much damage who did to whom, if that is known."""
        self.story, self.cast, self.ground, self.tracks, self.floors = story, cast, ground, tracks, floors
        self._hurt = hurt or {}
        self.kills = [b for b in story.beats if b.kind == "kill"]
        self.start = tracks.start
        end = max([story.end, *(points[-1].t for points in tracks.points.values())]) + AFTER_MS
        self._times = np.arange(self.start, end + moves.TICK, moves.TICK)
        self._spots: Dict[Tuple[int, float], Tuple[float, float, float]] = {}      # where who was recorded
        self._stretches = {i: self._ways(i) for i in tracks.points}
        self._lives = {i: self._life(i, end) for i in tracks.points}
        self._low: Dict[int, np.ndarray] = {i: np.zeros(len(self._times)) for i in tracks.points}
        self._blade: Dict[int, List[Tuple[float, float]]] = {}
        self._duels = [duel for duel in map(self._duel, self.kills) if duel]
        for duel in self._duels:
            # Whoever dies right after their own kill had no time to turn round.
            if any(other.killer == duel.victim and 0 <= duel.t - other.t < TURNED for other in self._duels):
                duel.aware = duel.hurt = False
            self._meet(duel)
            self._crouch(duel)
        self._at = {i: self._going(i) for i in tracks.points}
        self._view = {i: self._looking(i) for i in tracks.points}
        self.deaths: List[Death] = []
        self._fell()
        self.fires = self._shots()

    # --- the way there ------------------------------------------------------

    def _ways(self, i: int) -> List[Stretch]:
        """Everywhere somebody goes in the round, over the map's floor and in centimetres."""
        found: List[Stretch] = []
        for walk, start, end in self.tracks.walks(i):
            path: list = [self.ground.world(at) for at in walk.path]
            path[0], path[-1] = (self.floors.beside(*at) for at in (path[0], path[-1]))
            last = found[-1].way.path[-1] if found else None
            if last and math.dist(last[:2], path[0]) < SAME_SPOT:
                path[0] = last                  # it goes on where the one before led
            stops, opening = walk.stops, start == self.start
            go = next((t for t, far in reversed(stops) if not far), start) if opening else start
            ready = min(end, stops[-2][0]) if len(stops) > 3 and stops[-2][1] == walk.length else end
            way = Walk((self.floors.way(path) if walk.length else None) or self.floors.along(path))
            if way.length > (ready - go) * TOO_FAST:        # around by the stairs, and they took the rope
                straight = Walk(self.floors.along(path))
                way = min(way, straight, key=lambda walk: walk.length)
            rest = stops[-4][1] / (walk.length or 1) * way.length if len(stops) > 5 else way.length / 2
            found.append(Stretch(way, start, end, go, max(go, ready), rest))
            self._spots.setdefault((i, start), way.path[0])
            self._spots[i, end] = way.path[-1]
        for point in self.tracks.points[i]:
            if (i, point.t) not in self._spots:
                x, y = self.floors.beside(*self.ground.world(point.at))
                self._spots[i, point.t] = x, y, next(iter(self.floors.near(x, y)), 0.0)
        return found

    def _life(self, i: int, end: float) -> List[Tuple[float, float]]:
        """From when until when somebody is alive. Some come back."""
        lives, since = [], None
        for point in self.tracks.points[i]:
            since = point.t if since is None else since
            if point.died:
                lives.append((since, point.t))
                since = None
        return lives + ([(since, end)] if since is not None else [])

    # --- meeting an enemy ---------------------------------------------------

    @staticmethod
    def _shot(beat) -> bool:
        """Whether a death was somebody's shot at an enemy."""
        return (beat.actor is not None and beat.actor != beat.victim
                and (beat.weapon or "").lower() not in NO_GUN)

    def _burst(self, beat) -> Tuple[int, float]:
        """How many shots are shown for a kill, and how many ms apart: as many as hit, at
        the pace of the gun."""
        gun = beat.weapon.lower()
        gap = 1000 / RATES.get(gun, RATE)
        return 1 if gun in PELLETS else max(1, min(beat.hits or 1, int(BURST_MS / gap) + 1)), gap

    def _duel(self, beat) -> Optional[Duel]:
        if not self._shot(beat) or not {(beat.actor, beat.t), (beat.victim, beat.t)} <= set(self._spots):
            return None
        return Duel(beat, *self._burst(beat), bool(self._hurt.get((beat.victim, beat.actor))),
                    Random(beat.t * 31 + beat.actor * 7 + beat.victim))

    def _seen(self, a, b) -> bool:
        """Whether somebody at one spot sees somebody at another."""
        eye = above(a, EYE - 14)
        return self.floors.sees(eye, above(b, HEAD - 10)) or self.floors.sees(eye, above(b, 100))

    def _meet(self, duel: Duel) -> None:
        """Let the two of them come into each other's sight a moment before the kill."""
        rng, here, there = duel.rng, self._spots[duel.killer, duel.t], self._spots[duel.victim, duel.t]
        stretches = [next((s for s in self._stretches[i] if s.end == duel.t), None) for i in (duel.killer, duel.victim)]
        for stretch in stretches:
            if stretch:
                stretch.fight = True
        if not self._seen(here, there):         # through a wall or a corner of it
            return
        outs = [stretch and self._out(stretch, foe, rng, duel) for stretch, foe in zip(stretches, (there, here))]
        both, shares = zip(*MOVES_IN)
        who = rng.choices(both, shares)[0]
        if not any(out and moving for out, moving in zip(outs, who)):
            who = True, True                    # whoever can
        for n, (stretch, out, moving) in enumerate(zip(stretches, outs, who)):
            if not stretch:
                continue
            if moving and out:
                self._step_out(duel, stretch, *out, victim=n == 1)
            else:                               # in place before the other one comes
                far = duel.sight - rng.uniform(150, 900)
                if stretch.go + stretch.way.length / moves.RUN < far:
                    stretch.ready = min(stretch.ready, far)

    def _out(self, stretch: Stretch, foe, rng: Random, duel: Duel) -> Optional[Tuple[Walk, float]]:
        """The way out from behind something to where a stretch ends, and how far along it the
        enemy comes into sight: on the way they came, or else with a step to the side."""
        way = stretch.way
        spot, hidden = way.along(way.length), None
        for far in range(25, int(min(MOST_OUT, way.length)) + 1, 25):
            if not self._seen(way.along(way.length - far), foe):
                hidden = far
                break
        if hidden and hidden >= LEAST_OUT and hidden < 300:
            return way, way.length - hidden
        aside = self._aside(spot, foe, draw(rng, WIDE))
        if aside:
            cover, edge = aside
            path = self.floors.way([*way.path[::8], cover]) if way.length > moves.ENOUGH else None
            if path is None or math.dist(way.path[0][:2], cover[:2]) < 60:
                path = [way.path[0], cover]
            new = Walk([*path, spot])
            if (new.length / moves.RUN + 250 < duel.t - stretch.go
                    and (len(path) > 2 or self.floors.straight(path[0], cover))):
                return new, new.length - edge
        return (way, way.length - hidden) if hidden else None

    def _aside(self, spot, foe, want: float) -> Optional[Tuple[Tuple[float, float, float], float]]:
        """A place out of an enemy's sight one or a few steps to the side, and how far from
        ``spot`` that begins."""
        toward, best = math.atan2(foe[1] - spot[1], foe[0] - spot[0]), None
        for k, turn in enumerate(SIDES):
            dx, dy = math.cos(toward + turn), math.sin(toward + turn)

            def place(far: float):
                x, y = spot[0] + dx * far, spot[1] + dy * far
                there = x, y, self.floors.level(x, y, spot[2])
                return there if self.floors.under(x, y) and self.floors.straight(spot, there) else None
            for far in range(40, 361, 40):
                there = place(far)
                if not there:
                    break
                if not self._seen(there, foe):
                    cost = abs(far - want) + 12 * (k // 2)
                    if best is None or cost < best[0]:
                        best = cost, place(far + 50) or place(far + 25) or there, far - 20
                    break
        return best and best[1:]

    def _step_out(self, duel: Duel, stretch: Stretch, way: Walk, edge: float, victim: bool) -> None:
        """End a stretch with the way out, so that the enemy is in sight when they should be."""
        rng, out = duel.rng, way.length - edge
        paces, shares = zip(*PACES)
        pace = rng.choices(paces, shares)[0] * rng.uniform(.94, 1.03)
        sight = duel.sight + (duel.t - duel.sight) * rng.uniform(-.2, .25) if victim else duel.sight
        least = min(draw(rng, STANDS), 260) if victim else duel.burst * .8 + 40
        moving = victim and rng.random() < STILL_MOVING
        stands = 0.0 if moving else max(least, duel.t - sight - out / pace - moves.FALL / 2)
        begin = max(0.0, edge - draw(rng, RUN_UP))
        rolling = begin > 100 and rng.random() < .8
        time = (way.length - begin) / pace + (0 if rolling else moves.RISE / 2) + (0 if moving else moves.FALL / 2)
        room = duel.t - stands - time - stretch.go
        if room < begin / moves.KNIFE:          # there is no time for all that
            begin, rolling = 0.0, False
            time = way.length / moves.RUN + 200
            stands = min(stands, max(0.0, duel.t - stretch.go - time))
            time = min(time, duel.t - stretch.go - stands)
        stretch.way, stretch.rest = way, begin
        stretch.last = Step(duel.t - stands - time, duel.t - stands, way, begin, way.length, (rolling, moving))

    def _down(self, i: int, start: float, end: float) -> None:
        low = np.interp(self._times, (start - moves.DOWN_MS, start, end, end + moves.DOWN_MS), (0, 1, 1, 0))
        self._low[i] = np.maximum(self._low[i], low)

    def _crouch(self, duel: Duel) -> None:
        """Some go down as they shoot. The longer it takes, the more."""
        for i, share, stop in ((duel.killer, CROUCHES * (.6 + duel.burst / 250), 250), (duel.victim, CROUCHES, 0)):
            if duel.rng.random() < share:
                self._down(i, duel.t - max(120, duel.burst * duel.rng.uniform(.6, 1)), duel.t + stop)

    # --- from one place to the next -------------------------------------------

    def _going(self, i: int) -> np.ndarray:
        """Where somebody is at every tick."""
        rng, steps = Random(i * 7_919 + int(self.start)), []
        times, stretches = self._times, self._stretches[i]
        for n, stretch in enumerate(stretches):
            go = stretch.go
            if n and stretches[n - 1].fight:
                go = min(go + draw(rng, LINGER), max(go, stretch.ready - stretch.way.length / moves.RUN - 100))
            before = bool(steps) and steps[-1].end >= go - 30 and steps[-1].rolling[1]
            last = stretch.last
            onward = last.rolling[0] if last else not stretch.fight and stretch.ready == stretch.end
            self._travel(i, steps, rng, go, last.start if last else stretch.ready, stretch, last.a if last else stretch.way.length,
                         (before, onward))
            if last:
                steps.append(last)
            elif stretch.ready < stretch.end - 600:
                self._hold(i, steps, rng, stretch.ready, stretch.end, stretch.way.along(stretch.way.length))
        first = self._spots[i, self.tracks.points[i][0].t]
        if not self.tracks.points[i][-1].died:
            end = stretches[-1].way.along(stretches[-1].way.length) if stretches else first
            begin = self.tracks.points[i][-1].t + draw(rng, LINGER) + 150
            self._hold(i, steps, rng, begin, self._times[-1], end)
        steps.sort(key=lambda step: step.start)
        jumps = [int(np.searchsorted(times, b.start)) for a, b in zip(stretches, stretches[1:])
                 if math.dist(a.way.path[-1][:2], b.way.path[0][:2]) > SAME_SPOT]
        at = moves.rounded(moves.places(steps, stretches[0].way.path[0] if stretches else first, times), jumps)
        fights = [d.t for d in self._duels if i in (d.killer, d.victim)]
        for step in steps:
            if (step.b - step.a) / max(1, step.end - step.start) > moves.RUN * 1.06 and step.end - step.start > 1200:
                self._blade.setdefault(i, []).append((step.start + 150, step.end - 250))
                self._jump(i, rng, step, at, fights)
        return at

    def _travel(self, i: int, steps: List[Step], rng: Random, start: float, end: float, stretch: Stretch, length: float,
                rolling: Tuple[bool, bool]) -> None:
        """The first ``length`` of a stretch, at a pace the game knows, and what time is left
        is spent where no enemy looks."""
        way, time = stretch.way, end - start
        if time <= 0:
            return
        if length < moves.ENOUGH:
            if time > 500:
                self._hold(i, steps, rng, start, end, way.along(length))
            return
        need, run = length / time, moves.RUN * rng.uniform(.96, 1.02)
        pace = run if need > moves.QUIET * .9 or rng.random() < .55 else moves.QUIET * rng.uniform(.95, 1.08)
        spare = time - length / pace - moves.RISE
        if need > run * .8 or spare < 400:
            steps.append(Step(start, end, way, 0, length, rolling))
            return
        # Whoever has the time runs ahead with the knife out, and saves some more.
        knife = length > 900 and rng.random() < .85
        stops = [min(max(stretch.rest, 0.0), length)]
        if spare > 2_500 and stops[0] > 900:
            stops.insert(0, stops[0] * rng.uniform(.3, .65))
        shares = [rng.uniform(.6, 1.4) for _ in stops]
        t, here = start, 0.0
        for n, stop in enumerate([*stops, length]):
            far = stop - here
            if far > moves.ENOUGH:
                fast = moves.KNIFE * .98 if knife and not n and far > 700 else pace
                if n < len(stops):
                    then = t + far / fast + (moves.RISE + moves.FALL) / 2
                    steps.append(Step(t, min(then, end), way, here, stop, (rolling[0] and not n, False)))
                else:
                    then = end
                    t = max(t, min(t, end - far / pace - moves.RISE))
                    steps.append(Step(t, end, way, here, stop, (False, rolling[1])))
                t = min(then, end)
            if n < len(stops):
                after = sum(max(0.0, b - a) for a, b in zip([stop, *stops[n + 1:]], [*stops[n + 1:], length])) / pace
                left = max(0.0, end - t - after - moves.RISE)
                wait = left * shares[n] / sum(shares[n:])
                self._hold(i, steps, rng, t, t + wait, way.along(stop))
                t, here = t + wait, stop

    def _hold(self, i: int, steps: List[Step], rng: Random, start: float, end: float, spot) -> None:
        """Hold a place with steps to the side, in nobody's sight who isn't there already."""
        if end - start < 400:
            return
        foes = [at for j in self.tracks.points if self.cast.team[j] != self.cast.team[i]
                for at in (self._known(j, end),) if at and math.dist(at[:2], spot[:2]) < 4500]
        safe = [foe for foe in foes if not self._seen(spot, foe)]
        foe = min(foes, key=lambda at: math.dist(at, spot), default=None)
        side = math.pi / 2 + (math.atan2(foe[1] - spot[1], foe[0] - spot[0]) if foe else rng.uniform(-math.pi, math.pi))

        def free(at):
            there = *at, self.floors.level(*at, spot[2])
            if not self.floors.under(*at) or not self.floors.straight(spot, there):
                return None
            return None if any(self._seen(there, foe) for foe in safe) else there
        if end - start > 1_500 and rng.random() < CROUCHES * 1.5:
            wait = rng.uniform(500, min(1_800, end - start - 700))
            begin = rng.uniform(start + 300, end - wait - 300)
            self._down(i, begin, begin + wait)
            steps += moves.holding(rng, start, begin - 200, spot, side, free)
            start = begin + wait + 200
        steps += moves.holding(rng, start, end, spot, side, free)

    def _known(self, i: int, t: float) -> Optional[Tuple[float, float, float]]:
        """Where somebody is next recorded, if they live till then."""
        points = self.tracks.points[i]
        n = bisect_right([p.t for p in points], t - 1)
        if n == len(points):
            return None if points[-1].died else self._spots[i, points[-1].t]
        return None if n and points[n - 1].died else self._spots[i, points[n].t]

    def _jump(self, i: int, rng: Random, step: Step, at: np.ndarray, fights: List[float]) -> None:
        """People jump as they run, where there is room for it and no fight."""
        t = step.start + rng.uniform(200, 1_800)
        while t + moves.JUMP_MS + 200 < step.end:
            k, n = (int(np.searchsorted(self._times, t + more)) for more in (0, moves.JUMP_MS))
            if (not any(-2_000 < t - fight < 1_200 for fight in fights) and n < len(at)
                    and all(self.floors.sees(above(at[m], 20), above(at[m], EYE + moves.JUMP_CM + 30)) for m in (k, (k + n) // 2, n))):
                part = np.linspace(0, 1, n - k + 1)
                at[k:n + 1, 2] += 4 * moves.JUMP_CM * part * (1 - part)
                self._low[i][k + 1:n] = -1
            t += rng.uniform(900, 3_600)

    # --- looking ------------------------------------------------------------

    def _tick(self, t: float) -> int:
        return min(max(int(round((t - self.start) / moves.TICK)), 0), len(self._times) - 1)

    def _alive(self, i: int, t: float) -> bool:
        return any(start <= t <= end for start, end in self._lives[i])

    def _first_sight(self, duel: Duel) -> float:
        """Since when the two of a kill are in each other's sight, now that both have moved."""
        here, there, found, gap = self._at[duel.killer], self._at[duel.victim], None, 0
        for k in range(self._tick(duel.t), max(0, self._tick(duel.t - 3_000)), -2):
            if self._seen(here[k], there[k]):
                found, gap = self._times[k], 0
            else:
                gap += 1
                if found is not None and gap > 4:
                    break
        return min(duel.sight if found is None or gap <= 4 else found, duel.t - duel.burst - 60)

    def _open(self, at, yaw: float) -> float:
        """The nearest direction to one in which there is something to see. Nobody looks at
        a wall for long."""
        best = -math.inf, yaw
        for aside in ASIDE:
            less = abs(aside) / math.radians(150)
            if 1 - less <= best[0]:             # not even a free view is better
                break
            best = max(best, (self._free(at, yaw + aside) - less, yaw + aside))
        return best[1]

    def _free(self, at, yaw: float) -> float:
        """How much of the way ahead somebody sees in a direction."""
        eye = above(at, EYE)
        return self.floors.reach(eye, (eye[0] + math.cos(yaw) * FAR, eye[1] + math.sin(yaw) * FAR, eye[2]))

    @staticmethod
    def _yaw(angle: Optional[float]) -> Optional[float]:
        """A direction on the map's picture as the game's own angle."""
        return None if angle is None else math.atan2(math.cos(angle), -math.sin(angle))

    def _toward(self, i: int, j: int, up: float):
        """Where somebody has to look at any time to look at somebody else."""
        def at(t: float):
            k = self._tick(t)
            return look(self._eye(i, k), above(self._at[j][k], up))
        return at

    def _eye(self, i: int, k: int) -> Tuple[float, float, float]:
        return above(self._at[i][k], EYE - (EYE - LOW_EYE) * max(0, self._low[i][k]))

    def _watch(self, i: int, spot, aside: float = 0, up: float = 0):
        """Where somebody has to look at any time to keep their eyes on a place, or a bit
        beside it."""
        def at(t: float):
            yaw, pitch = look(self._eye(i, self._tick(t)), spot)
            return yaw + aside, pitch + up
        return at

    def _aims(self, i: int) -> List[Aim]:
        """Everything somebody surely looks at, one after the other."""
        aims: List[Aim] = []
        busy = []
        for duel in self._duels:
            if i not in (duel.killer, duel.victim):
                continue
            rng, victim = Random(duel.t * 13 + i), i == duel.victim
            if victim and not duel.aware:
                continue
            sight, up = self._first_sight(duel), HEAD - (0 if victim or duel.rng.random() < .7 else 20)
            at = self._toward(i, duel.killer if victim else duel.victim, up)
            off = [math.radians(rng.choice((-1, 1)) * draw(rng, marks)) for marks in (
                (HURT_OFF if duel.hurt else VICTIM_OFF) if victim else KILLER_OFF, AT_THEM if victim and not duel.hurt else ON_THEM)]
            react = draw(rng, REACT)
            hits = duel.t - duel.burst          # by then it has to be on them
            turned = min(sight + react + 110, hits - (0 if victim else 25))
            if victim and duel.t - sight < 330:         # too late
                turned = duel.t + 1
            react = max(sight, min(sight + react, turned - 60))
            begin = sight - draw(rng, READY)
            # However quick the kill was, they aimed there before it, and corrected that in time.
            there = min(sight, hits - moves.turn_ms(off[0] - off[1]) - 20)
            begin = min(begin, there - 100)
            spot = above(self._at[duel.killer if victim else duel.victim][self._tick(sight)], up)
            before = Aim(begin, max(react, there), at=self._watch(i, spot, off[0], off[0] * rng.uniform(-.35, .35)), sure=(there, there))
            aims.append(before)
            end = duel.t + (0 if victim else rng.uniform(140, 320))
            if turned < duel.t:
                def follow(t, at=at, off=off[1], stop=duel.t):
                    yaw, pitch = at(min(t, stop))
                    return yaw + off, pitch
                aims.append(Aim(turned, end, at=follow, sure=(min(hits, duel.t), duel.t), enemy=True))
            else:
                aims[-1] = before._replace(end=end, sure=(there, duel.t))
            busy.append((begin, sight, end))
        for point in self.tracks.points[i]:
            yaw = self._yaw(point.angle)
            if yaw is None or point.died or any(sight - 60 <= point.t <= end + 60 for _, sight, end in busy):
                continue
            rng = Random(point.t * 17 + i)
            eye, pitch = self._eye(i, self._tick(point.t)), CALM + math.radians(rng.gauss(0, 2))
            spot = eye[0] + AHEAD * math.cos(yaw), eye[1] + AHEAD * math.sin(yaw), eye[2] + AHEAD * math.tan(pitch)
            aims.append(Aim(point.t - rng.uniform(60, 700), point.t + rng.uniform(60, 600), at=self._watch(i, spot),
                            sure=(point.t, point.t)))
        return moves.in_turn(aims)

    def _down_the_way(self, i: int, k: int) -> Optional[moves.Glance]:
        """As far along their own way as somebody sees it."""
        at = self._at[i]
        eye, best = above(at[k], EYE - 14), None
        for ms in (400, 800, 1_300, 2_000, 3_000, 4_500):
            ahead = at[min(k + ms // moves.TICK, len(at) - 1)]
            if math.dist(ahead[:2], at[k][:2]) > 5_000 or not self.floors.sees(eye, above(ahead, HEAD - 10)):
                break
            best = ahead
        if best is None or math.dist(best[:2], at[k][:2]) < 170:
            return None
        yaw, pitch = look(above(at[k], EYE), above(best, HEAD - 8))
        return moves.Glance((yaw, max(-.35, min(.35, pitch))), tuple(best[:2]))

    def _to(self, i: int, k: int, yaw: float) -> moves.Glance:
        """Where there is something to see in about that direction."""
        at = self._at[i][k]
        yaw = self._open(at, yaw)
        return moves.Glance((yaw, 0.0), (at[0] + AHEAD * math.cos(yaw), at[1] + AHEAD * math.sin(yaw)))

    def _wish(self, i: int, rng: Random):
        """Where somebody looks who sees no enemy: down their way as far as they see it, or
        to where one could come from. They stay with that for a while, and their view only
        wanders around it."""
        at, until, last, foe, glance = self._at[i], -math.inf, -10_000, False, moves.Glance((0.0, 0.0))
        beside = up = aside = 0.0
        foes = [j for j in self._at if self.cast.team[j] != self.cast.team[i]]
        missed = [(duel.t, duel.killer) for duel in self._duels if duel.victim == i and not duel.aware]

        def wish(t: float) -> moves.Glance:
            nonlocal until, last, foe, glance, beside, up, aside
            k = self._tick(t)
            step = at[min(k + 5, len(at) - 1)] - at[max(0, k - 5)]
            speed, heading = math.hypot(*step[:2]) / (10 * moves.TICK), math.atan2(step[1], step[0])
            fresh = t >= until
            if fresh:
                foe = rng.random() < (.3 if speed > .45 else .5 if speed > .2 else .75)
                until, last = t + rng.uniform(1_200, 5_000), -10_000
                aside, up = math.radians(rng.gauss(0, 9)), math.radians(draw(rng, moves.PITCH))
            if (k - last) * moves.TICK > 350:
                # Whoever is about to be shot by somebody they don't see looks for the others.
                there = {j: self._at[j][k] - at[k] for j in foes if self._alive(j, t)}
                blind = {j for when, j in missed if when - 3_000 < t <= when}
                known = [way for j, way in there.items() if j not in blind]
                found = None if foe and known else self._down_the_way(i, k)
                if not found:
                    near = min(known, key=lambda way: math.hypot(*way[:2]), default=None)
                    yaw = rng.uniform(-math.pi, math.pi) if near is None else math.atan2(near[1], near[0])
                    if speed > .25 and abs(short(yaw - heading)) > math.radians(100):       # nobody runs backwards
                        yaw = heading + math.copysign(math.radians(rng.uniform(20, 95)), short(yaw - heading))
                    found = self._to(i, k, yaw + aside)
                    if not fresh and glance.point:              # what they look at is as good as ever
                        same = math.atan2(glance.point[1] - at[k][1], glance.point[0] - at[k][0])
                        if abs(short(found.look[0] - same)) < STAYS and self._free(at[k], same) > .7 * self._free(at[k], found.look[0]):
                            found = moves.Glance((same, glance.look[1]), glance.point)
                # Two who look at each other would shoot, and that would be known.
                for j, way in there.items():
                    off = short(found.look[0] - math.atan2(way[1], way[0]))
                    if abs(off) < BLIND and math.hypot(*way[:2]) < 5_000 and self._seen(at[k], self._at[j][k]):
                        found = self._to(i, k, found.look[0] + math.copysign(BLIND * 1.25 - abs(off), off))
                last, glance = k, found
            # It wanders by as much as measured, and mostly back to what they look at.
            by = math.radians(draw(rng, moves.JITTER))
            beside += by if (beside < 0) == (rng.random() < .75) else -by
            (yaw, pitch), point = glance
            return moves.Glance((yaw + beside, pitch + up + .15 * by * rng.choice((-1, 1))),
                                point if rng.random() < moves.FOLLOWS else None)
        return wish

    def _looking(self, i: int) -> np.ndarray:
        rng = Random(i * 104_729 + int(self.start))
        return moves.views(rng, self._times, self._at[i], self._aims(i), self._wish(i, rng))

    # --- any instant ----------------------------------------------------------

    def _state(self, i: int, t: float) -> State:
        far = min(max((t - self.start) / moves.TICK, 0), len(self._times) - 1.001)
        k, part = int(far), far - int(far)
        a, b = self._at[i][k], self._at[i][k + 1]
        if math.dist(a[:2], b[:2]) > 100:       # a teleport
            a = b = b if part >= .5 else a
        yaw, pitch = self._view[i][k] + (self._view[i][k + 1] - self._view[i][k]) * part
        return State(tuple((a + (b - a) * part).tolist()), float(yaw), float(pitch), float(self._low[i][k]))

    def at(self, t: float) -> Dict[int, State]:
        """Everybody who is alive."""
        return {i: self._state(i, t) for i in self._at if self._alive(i, t)}

    def _fell(self) -> None:
        for beat in self.kills:
            if beat.victim in self._at and self._alive(beat.victim, beat.t):
                self.deaths.append(Death(beat.t, beat.victim, self._state(beat.victim, beat.t),
                                         beat.actor if beat.actor != beat.victim else None))

    def _shots(self) -> List[Fire]:
        """The shots behind each kill, and the last one is the kill itself. A victim who had
        hit the killer shoots back."""
        fires = []
        for beat in self.kills:
            if not self._shot(beat) or beat.victim not in self._at or beat.actor not in self._at:
                continue
            count, gap = self._burst(beat)
            for k in range(count):
                x, y, z = self._state(beat.victim, beat.t - k * gap).at
                fires.append(Fire(beat.t - k * gap, beat.actor, beat.weapon,
                                  (x, y, z + (HEAD if beat.headshot and not k else CHEST))))
        for duel in self._duels:
            gun = self.gun(duel.victim, duel.t) if duel.hurt else None
            if not gun or gun == KNIFE:
                continue
            damage, gap = self._hurt[duel.victim, duel.killer], 1000 / RATES.get(gun.lower(), RATE)
            last, first = duel.t - duel.rng.uniform(40, 160), self._first_sight(duel) + 150
            for k in range(1 if gun.lower() in PELLETS else max(1, min(3, round(damage / A_HIT)))):
                if last - k * gap >= first:
                    x, y, z = self._state(duel.killer, last - k * gap).at
                    fires.append(Fire(last - k * gap, duel.victim, gun, (x, y, z + CHEST)))
        return sorted(fires)

    def gun(self, i: int, t: float) -> Optional[str]:
        """What somebody holds: what they kill with next, or killed with last, or bought, and
        a knife on a long run."""
        if any(start <= t < end for start, end in self._blade.get(i, ())):
            return KNIFE
        used = [(b.t, b.weapon) for b in self.kills if b.actor == i and self._shot(b)]
        later = next((gun for when, gun in used if when >= t), None)
        bought = self.story.buys and self.story.buys[i] and self.story.buys[i][2]
        return later or (used[-1][1] if used else None) or bought or "Classic"

    def health(self, i: int, t: float) -> Optional[Tuple[int, int]]:
        return None                     # nobody knows

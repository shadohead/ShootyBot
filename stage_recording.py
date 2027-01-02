"""A match exactly as it was played, from the replay file that Valorant saves.

Nothing on Riot's or anybody's servers says where players are between kills, but the
game's own replay files do, twenty times a second. When somebody sends in a match's file
(``replay_inbox``), ``vrfkit`` reads it, and what a round needs of it is kept in
``DATA_DIR/recordings``, a few MB per match. The file itself, some 85 MB, is not.

``Recorded`` then takes the place of ``stage_motion.Guessed``.

The format changes with the game. ``vrfkit`` (github.com/yakisoba0728/vrfkit) follows it,
and a file it can't read only means that the match keeps its guessed videos.

``python3 stage_recording.py <file> <folder>`` keeps a file. That is a process of its own,
as it is busy for a few seconds and needs some hundred MB of memory.
"""

import json
import logging
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
from bisect import bisect_right
from pathlib import Path
from statistics import median
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

import config
from round_replay import Cast, Story
from stage_floor import Floors
from stage_motion import Death, Fire, State

VERSION = 1
HERTZ = 20
TIMEOUT = 180
CENTRE, LOW = 100.3, 80.3       # cm; from the floor to the middle of a player, and of one who crouches
JUMPING = 8                     # cm higher than that is off the ground
FAR = 400                       # cm between two samples: a teleport
FINE = 10                       # positions are kept to a tenth of a cm, angles to a tenth of a mrad
CLOSE_MS = 6_000                # how far apart the two clocks can be for the same kill
MOST_KEPT = 300                 # matches, of 3 MB each
MATCH_ID = re.compile(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}")

# What the game calls its agents inside.
CODENAMES = {
    "Rift": "Astra", "Breach": "Breach", "Sarge": "Brimstone", "Deadeye": "Chamber", "Smonk": "Clove",
    "Gumshoe": "Cypher", "Cable": "Deadlock", "BountyHunter": "Fade", "AggroBot": "Gekko",
    "Mage": "Harbor", "Sequoia": "Iso", "Wushu": "Jett", "Grenadier": "KAY/O", "Killjoy": "Killjoy",
    "Iris": "Miks", "Sprinter": "Neon", "Wraith": "Omen", "Phoenix": "Phoenix", "Clay": "Raze",
    "Vampire": "Reyna", "Thorne": "Sage", "Guide": "Skye", "Hunter": "Sova", "Cashew": "Tejo",
    "Pine": "Veto", "Pandemic": "Viper", "Nox": "Vyse", "Terra": "Waylay", "Stealth": "Yoru",
}


# ---------------------------------------------------------------------------
# Reading and keeping a file
# ---------------------------------------------------------------------------

def tool() -> Optional[str]:
    """vrfkit, which has to be built for the machine: see CLAUDE.md."""
    own = Path(config.DATA_DIR) / "vrfkit"
    return str(own.resolve()) if os.access(own, os.X_OK) else shutil.which("vrfkit")


def _run(*command: str) -> bytes:
    done = subprocess.run([tool() or "vrfkit", *command], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, timeout=TIMEOUT)
    if done.returncode:
        raise ValueError(f"vrfkit {command[0]}: {done.stderr.decode(errors='replace').strip()[-300:]}")
    return done.stdout


def match_of(path: str) -> str:
    """The id of the match a file is of, the same as Henrik's."""
    info = json.loads(_run("inspect", "--json", path))
    name = str((info.get("replay_info") or {}).get("friendly_name", "")).lower()
    if not MATCH_ID.fullmatch(name):
        raise ValueError("this file doesn't say which match it is of")
    return name


def slim(view: Dict[str, Any]) -> Tuple[Dict[str, Any], Dict[str, np.ndarray]]:
    """What a round needs of all vrfkit found: facts, and every player's way as rows of
    ms, x, y, z, yaw and pitch."""
    events, states = view["events"], view["states"]

    def rows(kind: str, *fields: str) -> List[list]:
        return [[e.get(f) for f in fields] for e in events if e["kind"] == kind and e.get(fields[1]) is not None]

    def changes(field: str) -> List[list]:
        return [[s["t"], s["p"], s[field]] for s in states if field in s]
    facts = {
        "v": VERSION, "build": view["provenance"].get("build"), "map": view["map"]["name"],
        "players": [[p["id"], p["team"], CODENAMES.get(p["agent"], p["agent"])] for p in view["players"]],
        "rounds": [[r["start"], r["live"], r["end"]] for r in view["rounds"]],
        "kills": rows("kill", "t", "target", "p"), "revives": rows("revive", "t", "p"),
        "shots": [[e["t"], e["p"], e.get("weapon"), *(round(v, 4) for v in e["vector"])]
                  for e in events if e["kind"] == "shot" and e.get("vector") and e.get("p") is not None],
        "hp": changes("hp"), "armor": changes("armor"), "weapon": changes("weapon"),
        "reloading": [[t, p] for t, p, yes in changes("reloading") if yes],
    }
    ways = {}
    for track in view["tracks"]:
        way = np.asarray(track["samples"], dtype=float).reshape(-1, 6)
        way[:, 4:] = np.radians((way[:, 4:] + 180) % 360 - 180) * 1000
        way[:, 1:] *= FINE
        ways[f"p{track['p']}"] = np.round(way).astype(np.int32)
    return facts, ways


class Recordings:
    def __init__(self, folder=None) -> None:
        self._folder = folder
        self._last: Tuple[Optional[tuple], Any] = (None, None)

    @property
    def folder(self) -> Path:
        return Path(self._folder or Path(config.DATA_DIR) / "recordings")

    def path(self, match_id: str) -> Path:
        if not MATCH_ID.fullmatch(match_id or ""):
            raise ValueError("not a match id")
        return self.folder / f"{match_id}.npz"

    def has(self, match_id: Optional[str]) -> bool:
        try:
            return self.path(match_id or "").exists()
        except ValueError:
            return False

    def keep(self, file: str) -> str:
        """Read a replay file and keep what matters. Gives the match it is of."""
        match_id = match_of(file)
        with tempfile.TemporaryDirectory(prefix="shooty-replay-") as folder:
            out = os.path.join(folder, "view.json")
            _run("vrfview", file, "--sample-hz", str(HERTZ), "--out", out)
            with open(out, encoding="utf-8") as view:
                facts, ways = slim(json.load(view))
        if not facts["rounds"] or not ways:
            raise ValueError("there is nothing in this file")
        path = self.path(match_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        handle, partial = tempfile.mkstemp(dir=path.parent, prefix=".part-", suffix=".npz")
        try:
            with os.fdopen(handle, "wb") as target:
                np.savez_compressed(target, facts=np.frombuffer(json.dumps(facts).encode(), np.uint8), **ways)
            os.replace(partial, path)
        finally:
            if os.path.exists(partial):
                os.unlink(partial)
        old = sorted(self.folder.glob("*.npz"), key=lambda p: p.stat().st_mtime_ns, reverse=True)[MOST_KEPT:]
        for left in old:
            left.unlink()
        return match_id

    def load(self, match_id: Optional[str]) -> Optional[dict]:
        """What is kept of a match, or None. The last one stays in memory, as a match's
        rounds are drawn one after the other."""
        if not self.has(match_id):
            return None
        path = self.path(match_id)
        key = (path, path.stat().st_mtime_ns)
        if self._last[0] != key:
            try:
                with np.load(path, allow_pickle=False) as file:
                    facts = json.loads(file["facts"].tobytes())
                    if facts.get("v") != VERSION:
                        return None
                    facts["ways"] = {int(name[1:]): file[name] for name in file.files if name != "facts"}
                self._last = key, facts
            except Exception:
                logging.exception("Could not read a kept replay")
                return None
        return self._last[1]


# ---------------------------------------------------------------------------
# One round of it
# ---------------------------------------------------------------------------

def _step(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """From one sample to the next: x, y, z, yaw and pitch. None at all when it is a teleport."""
    step = b[1:] - a[1:]
    step[3:] = (step[3:] + math.pi) % (2 * math.pi) - math.pi
    return step * 0 if math.dist(a[1:4], b[1:4]) > FAR else step


def _curve(before: np.ndarray, step: np.ndarray, after: np.ndarray, part: float) -> np.ndarray:
    """How far along ``step`` somebody is, without a jolt at either end of it. It never
    goes beyond where they were seen, so whoever stands still does."""
    def ease(one, other):
        return np.where(one * other > 0, 2 * one * other / np.where(one + other == 0, 1, one + other), 0)
    begin, end = ease(before, step), ease(step, after)
    return part * (begin + part * (3 * step - 2 * begin - end + part * (begin + end - 2 * step)))

class Recorded:
    """The same as ``stage_motion.Guessed``, but as it was."""
    exact = True

    def __init__(self, facts: dict, story: Story, cast: Cast, floors: Floors) -> None:
        """Raises ValueError when the recording doesn't fit the match."""
        self.floors, self._facts = floors, facts
        self._id = self._players(facts, cast)
        self._of = {p: i for i, p in self._id.items()}
        if story.number > len(facts["rounds"]):
            raise ValueError("the recording has fewer rounds")
        self._begin, live, self._end = facts["rounds"][story.number - 1]
        self._zero = self._clock(story, live)
        self.start = self._begin - self._zero + 1
        self._ways = {i: self._cut(facts["ways"][p]) for i, p in self._id.items() if p in facts["ways"]}
        self._down = self._lives()
        self._held, self._hp, self._armor = (self._changes(k) for k in ("weapon", "hp", "armor"))
        self.reloads = [(t - self._zero, self._of[p]) for t, p in facts["reloading"]
                        if p in self._of and self._begin <= t < self._end]
        self.deaths = self._deaths()
        self.fires = sorted((Fire(t - self._zero, self._of[p], gun, None, (math.atan2(y, x), math.asin(max(-1, min(1, z)))))
                             for t, p, gun, x, y, z in facts["shots"]
                             if p in self._of and self._begin <= t < self._end), key=lambda f: f.t)

    # --- fitting it to the match --------------------------------------------

    @staticmethod
    def _players(facts: dict, cast: Cast) -> Dict[int, int]:
        """Which of the recording's players is which of the match's. There is only one of
        an agent in a team."""
        here = {(team.lower(), agent.lower()): p for p, team, agent in facts["players"]}
        found = {i: here.get((str(cast.team[i]).lower(), cast.agent[i].lower())) for i in range(len(cast.team))}
        if len(set(found.values()) - {None}) < len(cast.team):
            raise ValueError("the recording has other players")
        return found                            # type: ignore[return-value]

    def _clock(self, story: Story, live: int) -> float:
        """The recording's time at which the match's round begins. Both have the kills,
        and that fits them to a few ms."""
        kills = [(t, self._of.get(killer), self._of.get(victim)) for t, victim, killer in self._facts["kills"]
                 if self._begin <= t < self._end]
        gaps = []
        for beat in story.beats:
            near = [t - beat.t for t, killer, victim in kills
                    if beat.kind == "kill" and victim == beat.victim and abs(t - beat.t - live) < CLOSE_MS]
            gaps += [min(near, key=lambda gap: abs(gap - live))] if near else []
        return median(gaps) if gaps else live

    # --- this round ----------------------------------------------------------

    def _cut(self, way: np.ndarray) -> np.ndarray:
        times = way[:, 0]
        way = way[np.searchsorted(times, self._begin):np.searchsorted(times, self._end)].astype(float)
        way[:, 0] -= self._zero
        way[:, 1:4] /= FINE
        way[:, 4:] /= 1000 * FINE
        return way

    def _changes(self, name: str) -> Dict[int, Tuple[List[float], list]]:
        """What somebody has from when on, starting with what they had as the round began."""
        found: Dict[int, Tuple[List[float], list]] = {}
        for t, p, value in self._facts[name]:
            if p in self._of and t < self._end:
                times, values = found.setdefault(self._of[p], ([], []))
                times.append(t - self._zero)
                values.append(value)
        return found

    @staticmethod
    def _now(changes, i: int, t: float):
        times, values = changes.get(i, ((), ()))
        n = bisect_right(times, t) - 1
        return values[n] if n >= 0 else None

    def _lives(self) -> Dict[int, List[Tuple[float, float]]]:
        """When each player lay dead."""
        down: Dict[int, List[Tuple[float, float]]] = {}
        back = [(t - self._zero, self._of.get(p)) for t, p in self._facts["revives"]]
        for t, victim, _ in self._facts["kills"]:
            if self._begin <= t < self._end and victim in self._of:
                i, t = self._of[victim], t - self._zero
                down.setdefault(i, []).append((t, next((b for b, j in back if j == i and b > t), math.inf)))
        return down

    def _deaths(self) -> List[Death]:
        deaths = []
        for t, victim, killer in self._facts["kills"]:
            if self._begin <= t < self._end and victim in self._of:
                i, when = self._of[victim], t - self._zero
                state = self._state(i, when - 1)
                if state:
                    by = self._of.get(killer)
                    deaths.append(Death(when, i, state, None if by == i else by))
        return deaths

    def _state(self, i: int, t: float) -> Optional[State]:
        way = self._ways.get(i)
        if way is None or not len(way):
            return None
        n = int(np.searchsorted(way[:, 0], t))
        before, a, b, after = (way[min(max(k, 0), len(way) - 1)] for k in range(n - 2, n + 2))
        part = 0.0 if b[0] <= a[0] else min(1.0, max(0.0, (t - a[0]) / (b[0] - a[0])))
        if math.dist(a[1:4], b[1:4]) > FAR:
            before = a = b = after = b if part >= .5 else a
        x, y, z, yaw, pitch = a[1:] + _curve(*(_step(p, q) for p, q in ((before, a), (a, b), (b, after))), part)
        # The floor tells a crouch and a jump apart from a slope.
        floor = min(self.floors.under(x, y), key=lambda h: abs(z - CENTRE - h), default=None)
        up = CENTRE if floor is None else z - floor
        if LOW - 5 < up < CENTRE - 2:
            return State((x, y, floor), yaw, pitch, min(1.0, (CENTRE - up) / (CENTRE - LOW)))
        return State((x, y, z - CENTRE), yaw, pitch, -1.0 if CENTRE + JUMPING < up < 10 * CENTRE else 0.0)

    def at(self, t: float) -> Dict[int, State]:
        states = {i: self._state(i, t) for i in self._ways
                  if not any(fell <= t < back for fell, back in self._down.get(i, ()))}
        return {i: state for i, state in states.items() if state}

    def gun(self, i: int, t: float) -> Optional[str]:
        """What somebody holds, or None for an ability or the spike."""
        return self._now(self._held, i, t)

    def health(self, i: int, t: float) -> Optional[Tuple[int, int]]:
        hp = self._now(self._hp, i, t)
        return None if hp is None else (max(0, math.ceil(hp)), max(0, math.ceil(self._now(self._armor, i, t) or 0)))


recordings = Recordings()

if __name__ == "__main__":
    print(Recordings(sys.argv[2]).keep(sys.argv[1]))

"""What everybody's ranked games say about a map, from vstats.gg.

The site counts millions of games and puts the results in small files, by act, map
and rank. Only a few are any use to a squad: how often a plant on each spot of a site
is won, how often each agent wins, how many abilities get used, and two kinds of heat
maps of the first seconds of a round: where people fall, and from where they win
their fights.

It is somebody's hobby and has no API, so the bot is a careful guest: only files
for maps that are being played, one after another, and one that doesn't come isn't
asked for again that day. The numbers hardly move even from one act to the next, so
a file is good for a week, and what was read last stays good when the site is gone.
Only what was read is kept, all in ``DATA_DIR/vstats.json``. ``VSTATS=0`` turns the
asking off.

What comes from there is data from a stranger: it is checked, cut down to numbers,
and never shown as text.
"""

import base64
import json
import logging
import os
import re
import tempfile
import threading
import time
import zlib
from collections import defaultdict
from io import BytesIO
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, NamedTuple, Optional, Tuple
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import config

SITE = "https://www.vstats.gg"
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; stats-reader/1.0)"}
SECONDS = 10                    # to wait for a file
PAUSE = 1.0                     # between two files
MAX_BYTES, MAX_UNPACKED = 2_000_000, 20_000_000
DAY = 86_400                    # before asking again for what didn't come
FRESH = 7 * DAY                 # how long a file is good
RENEWED = 8                     # things to know that are only old, in one go
GIVE_UP = 3                     # after so many things in a row that came to nothing
VERSION = 1

# How the heat maps group the ranks, and the numbers the files give those ranks.
TIERS = {"low": (4, 7, 10), "mid": (13, 16, 19), "high": (22, 25, 27)}
_TIER = {rank: tier for tier, ranks in TIERS.items() for rank in ranks}
_RANKS = {rank: tier for tier, ranks in (("low", ("Iron", "Bronze", "Silver")),
                                         ("mid", ("Gold", "Platinum", "Diamond")),
                                         ("high", ("Ascendant", "Immortal", "Radiant")))
          for rank in ranks}
SIDES = {"attack": "Attacker", "defense": "Defender"}

MIN_PLANTS, MIN_ROUNDS, MIN_GAMES = 5_000, 20_000, 2_000    # what a number has to rest on
CELLS = 256                     # a heat map, across and down
BLUR, WARM = 2, .03             # what belongs to a spot of one, in cells and in its values
MIN_HOLD, HOLDS = .05, 6        # its share of all the good ones, and how many are kept
MIN_MAPS = 5                    # with spots to plant on, or the page has changed


def tier_of(rank: Optional[str]) -> Optional[str]:
    """The group of a rank such as "Gold 2"."""
    return _RANKS.get((rank or "").partition(" ")[0])


# ---------------------------------------------------------------------------
# Reading the files
# ---------------------------------------------------------------------------

def _rows(data: bytes) -> Iterable[Tuple[str, Dict[str, Any]]]:
    """The rows of a file whose rank counts, and in which tier."""
    unpack = zlib.decompressobj(wbits=31)
    rows = json.loads(unpack.decompress(data, MAX_UNPACKED))
    return [(_TIER[row["r"]], row) for row in rows if row["r"] in _TIER]


def _enough(found: Dict[str, Any]) -> Dict[str, Any]:
    if not found:
        raise ValueError("too few games in it")
    return found


def read_maps(data: bytes) -> Dict[str, Dict[str, float]]:
    """How often attackers win a round, by tier and map."""
    rounds, won = defaultdict(float), defaultdict(float)
    for tier, row in _rows(data):
        at = tier, code_of(row["m"])
        rounds[at] += row["ro"]
        won[at] += row["ro"] * row["a_wr"] / 100
    found: Dict[str, Dict[str, float]] = defaultdict(dict)
    for (tier, code), n in rounds.items():
        if n >= MIN_ROUNDS:
            found[tier][code] = won[tier, code] / n
    return _enough(dict(found))


def read_plants(data: bytes) -> Dict[str, Dict[str, List[Any]]]:
    """By tier and site: its share of the plants, how often attackers win after one, and
    the same for its usual spots, by number, of the plants on the site."""
    plants, won = defaultdict(float), defaultdict(float)
    for tier, row in _rows(data):
        if row["s"] in ("A", "B", "C"):
            for spot in {None, int(row["p"])}:
                plants[tier, row["s"], spot] += row["ro"]
                won[tier, row["s"], spot] += row["ro"] * row["a_wr"] / 100
    found = {}
    for tier in TIERS:
        sites = {site: plants[at, site, spot] for at, site, spot in sorted(plants, key=str)
                 if at == tier and spot is None}
        if sum(sites.values()) >= MIN_PLANTS and all(sites.values()):
            found[tier] = {site: [n / sum(sites.values()), won[tier, site, None] / n, {
                str(spot): [plants[tier, site, spot] / n,
                            won[tier, site, spot] / plants[tier, site, spot]]
                for at, where, spot in sorted(plants, key=str)
                if (at, where) == (tier, site) and spot is not None and spot >= 0
                and plants[tier, site, spot]}] for site, n in sites.items()}
    return _enough(found)


def read_spots(page: bytes) -> Dict[str, Dict[str, List[float]]]:
    """By map: where the usual spots are, such as "A0", in the units of the game. They
    aren't in any file but in the script of the site's page about plants."""
    number = r"-?[\d.]+(?:e\d+)?"
    found = {}
    for code, spots in re.findall(
            rf"(\w+):\{{((?:[A-C]\d:\[{number},{number}\],?)+)\}}", page.decode()):
        found[code] = {name: [float(x), float(y)] for name, x, y in re.findall(
            rf"([A-C]\d):\[({number}),({number})\]", spots)}
    if len(found) < MIN_MAPS:
        raise ValueError("the spots aren't in there")
    return found


def find_spots(get: Callable[[str], bytes]) -> Dict[str, Dict[str, List[float]]]:
    """The script has another name whenever the site changes, so it takes two steps."""
    path = "/"
    for script in (r"/assets/index-[\w-]+\.js", r"assets/PlantsTierlist-[\w-]+\.js"):
        named = re.search(script, get(path).decode())
        if named is None:
            raise ValueError(f"no script of the site is called {script}")
        path = f"/{named[0].lstrip('/')}"
    return read_spots(get(path))


def _agents(data: bytes) -> Dict[Tuple[str, str], List[float]]:
    """Games, those against a team without the agent, how many of these were won,
    and the rounds of all."""
    found: Dict[Tuple[str, str], List[float]] = defaultdict(lambda: [0., 0., 0., 0.])
    for tier, row in _rows(data):
        if row["nm"]:
            add = row["m"], row["nm"], row["nm"] * row["nwr"] / 100, row["ro"] / row["nm"] * row["m"]
            at = found[tier, str(row["a"]).lower()]
            at[:] = [a + b for a, b in zip(at, add)]
    return found


def read_agents(data: bytes) -> Dict[str, Dict[str, List[float]]]:
    """By tier and agent id: how often they win against a team without them, and in
    how many of the teams they are."""
    every, found = _agents(data), {}
    for tier in TIERS:
        teams = sum(n[0] for (at, _), n in every.items() if at == tier) / 5
        agents = {agent: [won / apart, games / teams]
                  for (at, agent), (games, apart, won, _) in every.items()
                  if at == tier and apart >= MIN_GAMES}
        if agents:
            found[tier] = agents
    return _enough(found)


def read_casts(agents: bytes, abilities: bytes) -> Dict[str, Dict[str, float]]:
    """By tier and agent id: how many abilities get used in a round."""
    casts = defaultdict(float)
    for tier, row in _rows(abilities):
        casts[tier, str(row["a"]).lower()] += row["c"]
    found: Dict[str, Dict[str, float]] = defaultdict(dict)
    for (tier, agent), (_, _, _, rounds) in _agents(agents).items():
        if rounds >= MIN_ROUNDS and casts[tier, agent]:
            found[tier][agent] = casts[tier, agent] / rounds
    return _enough(dict(found))


def _heat(data: bytes, art):
    """A heat map and the minimap it is drawn on, the one everyone uses, in cells, and
    which of these are floor."""
    import numpy as np
    from PIL import Image
    shown = Image.open(BytesIO(data))
    if shown.size != art.size:
        raise ValueError("a heat map of another size than the map")
    picture, ground = (np.asarray(p.convert("RGBA").resize((CELLS, CELLS), Image.BOX), dtype=float)
                       for p in (shown, art))
    return picture, ground, ground[..., 3] > 128


def read_falls(data: bytes, art) -> str:
    """Where people fall, as a small grey picture in base64: the lighter the more often.

    The site draws them in the "jet" colours and more solid the higher the value is. So
    a value can be found again from its colour. Anything that doesn't add up isn't one
    of those pictures and raises a ValueError."""
    import numpy as np
    from matplotlib import colormaps
    from PIL import Image
    picture, ground, floor = _heat(data, art)

    def colourful(pixels):
        return pixels[..., :3].max(-1) - pixels[..., :3].min(-1)
    hot = (floor & (np.abs(picture - ground)[..., :3].max(-1) > 12)
           & (colourful(picture) > 25) & (colourful(picture) > colourful(ground) + 15))
    values = np.arange(256)
    jet = colormaps["jet"](values / 255)[:, :3] * 255
    solid = np.clip(.2 + .0089 * values, 0, 1)[:, None]
    # What each value would look like on each of the hot cells
    looks = jet[None] * solid[None] + ground[hot][:, None, :3] * (1 - solid[None])
    off = np.sqrt(((looks - picture[hot][:, None, :3]) ** 2).sum(-1))
    share = hot.sum() / max(1, floor.sum())
    if not .005 < share < .5 or np.median(off.min(1)) > 25:
        raise ValueError("not a heat map as they were")
    heat = np.zeros((CELLS, CELLS), dtype=np.uint8)
    heat[hot] = np.where(off.min(1) < 40, off.argmin(1), 0)
    out = BytesIO()
    Image.fromarray(heat).save(out, "PNG")
    return base64.b64encode(out.getvalue()).decode()


def smooth(grid, reach: int):
    """With each cell's value spread over the cells around it."""
    import numpy as np
    across = np.arange(-3 * reach, 3 * reach + 1)
    bell = np.exp(-across ** 2 / (2 * reach ** 2))
    for axis in (0, 1):
        grid = np.apply_along_axis(np.convolve, axis, grid, bell / bell.sum(), "same")
    return grid


def read_holds(data: bytes, art) -> List[List[Any]]:
    """The spots from which people win more early fights than they lose, the best
    first: their share of all there are, and their cells one after another.

    On that heat map red is more kills than deaths, blue is fewer, and the rest of the
    minimap is grey. How much more can't be told, only where."""
    import numpy as np
    picture, ground, floor = _heat(data, art)
    red = ((picture - ground)[..., 0] - (picture - ground)[..., 2]) / 255
    red[~floor | (np.abs(red) < .08)] = 0
    if not .0005 < (red != 0).sum() / max(1, floor.sum()) < .3 or not red.min() < 0 < red.max():
        raise ValueError("not a map of kills and deaths as they were")
    red = smooth(red, BLUR)
    every, spots = red[red > 0].sum(), []
    left = {(int(x), int(y)) for y, x in zip(*np.nonzero(red > WARM))}
    while left:
        spot, to_do = [], [left.pop()]
        while to_do:
            x, y = to_do.pop()
            spot.append((x, y))
            near = {(x + i, y + j) for i in (-1, 0, 1) for j in (-1, 0, 1)} & left
            left -= near
            to_do += near
        spots.append([float(sum(red[y, x] for x, y in spot) / every), sorted(spot)])
    return [[share, sum(map(list, cells), [])] for share, cells
            in sorted(spots, key=lambda s: -s[0])[:HOLDS] if share >= MIN_HOLD]


# ---------------------------------------------------------------------------
# Getting and keeping them
# ---------------------------------------------------------------------------

def _get(path: str) -> bytes:
    with urlopen(Request(SITE + path, headers=HEADERS), timeout=SECONDS) as response:
        data = response.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError("larger than expected")
    return data


def code_of(url: str) -> str:
    """What the game's files call a map, from where they are: "/Game/Maps/Rook/Rook"."""
    return str(url).rsplit("/", 1)[-1]


class Wanted(NamedTuple):
    """Something to know, and how to find it out with something that gets files. Their
    paths are within an act, or else start with a slash."""
    key: str
    ask: Callable[[Callable[[str], bytes]], Any]
    code: Optional[str] = None      # the map it is about


def about(code: str, tier: str, art: Callable[[], Any]) -> List[Wanted]:
    """Everything there is to know about one map. ``art`` gets its minimap, or None."""
    def heat(side, kind, read):
        def ask(get):
            ground = art()
            if ground is None:
                raise ValueError("no minimap to read it with")
            return read(get(f"{code}/heatmaps/kills_10_{SIDES[side]}_{tier}_{kind}.webp"), ground)
        return ask
    asks = {f"plants:{code}": lambda get: read_plants(get(f"{code}/map.json.gz")),
            **{f"holds:{code}:{side}:{tier}": heat(side, "KD", read_holds) for side in SIDES},
            **{f"falls:{code}:{side}:{tier}": heat(side, "Deaths", read_falls) for side in SIDES},
            f"agents:{code}": lambda get: read_agents(get(f"{code}/agent.json.gz"))}
    return [Wanted(key, ask, code) for key, ask in asks.items()]


GENERAL = [Wanted("spots", find_spots),
           Wanted("maps", lambda get: read_maps(get("maps.json.gz"))),
           Wanted("casts", lambda get: read_casts(get("ALL/agent.json.gz"),
                                                  get("ALL/abilities.json.gz")))]


def _refused(problem: Exception) -> bool:
    """Whether the site isn't there or doesn't want us, rather than one of its files."""
    if isinstance(problem, HTTPError):
        return problem.code != 404
    return isinstance(problem, OSError)


class Everyone:
    """The numbers of everybody else, as last read."""

    def __init__(self, path=None, get: Callable[[str], bytes] = _get,
                 sleep: Callable[[float], None] = time.sleep) -> None:
        self.path = Path(path or Path(config.DATA_DIR) / "vstats.json")
        self._get, self._sleep, self._lock = get, sleep, threading.Lock()
        # The act it is about, [when, value] by what it is, when what didn't come was
        # asked for, and until when the site is left alone.
        self._kept: Dict[str, Any] = {"version": VERSION, "act": None, "known": {}, "asked": {},
                                      "rest": 0}
        try:
            kept = json.loads(self.path.read_text())
            if kept["version"] == VERSION and set(kept) == set(self._kept):
                self._kept = kept
        except (OSError, ValueError, KeyError, TypeError):
            pass

    def _save(self) -> None:
        temporary = None
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile("w", dir=self.path.parent, prefix=".vstats-",
                                             delete=False) as out:
                temporary = out.name
                json.dump(self._kept, out, separators=(",", ":"))
            os.replace(temporary, self.path)
        except OSError as e:
            logging.warning(f"Couldn't keep what vstats.gg says: {e}")
            if temporary and os.path.exists(temporary):
                os.unlink(temporary)

    def _there(self, thing: Wanted) -> bool:
        """Whether the site has it: nothing on a map that isn't played in this act.
        As long as there is no list of those, it may have."""
        read, played = self._kept["known"].get("maps", [0, {}])
        return not (thing.code and read) or any(thing.code in maps for maps in played.values())

    def due(self, things: List[Wanted], renew: bool = True) -> List[Wanted]:
        """What to ask for now: what is missing, and with ``renew`` the oldest of what
        is old."""
        kept, now = self._kept, time.time()
        if not config.VSTATS or now < kept["rest"]:
            return []
        read = {w.key: kept["known"].get(w.key, [0])[0] for w in things}
        ask = [w for w in things if self._there(w) and now - read[w.key] > FRESH
               and now - kept["asked"].get(w.key, 0) > DAY]
        old = sorted((w for w in ask if read[w.key]), key=lambda w: read[w.key])
        return [w for w in ask if not read[w.key]] + (old[:RENEWED] if renew else [])

    def refresh(self, act: str, things: List[Wanted], renew: bool = True) -> int:
        """Ask for what is ``due``. Returns how many files that took. There is a
        second between them, so run it on a thread."""
        with self._lock:
            kept, files, problems, useless = self._kept, 0, [], 0

            def get(path):
                nonlocal files
                if files:
                    self._sleep(PAUSE)
                files += 1
                return self._get(path if path.startswith("/") else f"/statistics/{act}/ALL/{path}")
            if act != kept["act"]:              # with other maps
                kept["act"] = act
                kept["known"].get("maps", [0])[0] = 0
            for thing in self.due(things, renew):
                if not self._there(thing):      # says the list that has just come
                    continue
                try:
                    kept["known"][thing.key] = [time.time(), thing.ask(get)]
                    kept["asked"].pop(thing.key, None)
                    useless = 0
                except Exception as e:
                    kept["asked"][thing.key] = time.time()
                    problems.append(f"{thing.key} ({type(e).__name__}: {e})")
                    useless += 1
                    if _refused(e) or useless == GIVE_UP:
                        kept["rest"] = time.time() + DAY
                        problems.append("nothing more is asked for today")
                self._save()
                if time.time() < kept["rest"]:
                    break
            if problems:
                logging.warning(f"vstats.gg was no use for {', '.join(problems)}")
            return files

    # -- what is known -------------------------------------------------------

    def _known(self, key: str, tier: Optional[str] = None) -> Any:
        """None, or something empty, when it isn't."""
        value = self._kept["known"].get(key, [0, None])[1]
        return (value or {}).get(tier) if tier else value

    def attack(self, code: str, tier: str) -> Optional[float]:
        """How often attackers win a round there."""
        return (self._known("maps", tier) or {}).get(code)

    def plants(self, code: str, tier: str) -> Dict[str, List[Any]]:
        return self._known(f"plants:{code}", tier) or {}

    def spots(self, code: str) -> Dict[str, List[float]]:
        return (self._known("spots") or {}).get(code, {})

    def holds(self, code: str, side: str, tier: str) -> List[List[Any]]:
        return self._known(f"holds:{code}:{side}:{tier}") or []

    def agents(self, code: str, tier: str) -> Dict[str, List[float]]:
        return self._known(f"agents:{code}", tier) or {}

    def casts(self, tier: str) -> Dict[str, float]:
        return self._known("casts", tier) or {}

    def falls(self, code: str, side: str, tier: str) -> Optional[bytes]:
        """The heat map of early deaths on a side, as a PNG ``CELLS`` across."""
        found = self._known(f"falls:{code}:{side}:{tier}")
        return base64.b64decode(found) if found else None


everyone = Everyone()

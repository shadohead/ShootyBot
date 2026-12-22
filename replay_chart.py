"""Draws a round replay on the minimap: one moment, or the round in motion.

One picture serves the whole stack. Squad members are named in the strip at
the top, which also shows who is still standing, and nobody is singled out.

Positions are recorded only at kills, plants and defuses. ``render_moment``
draws one of those and is exact. ``render_round`` moves players between them
along the shortest walkable route, fades them while it does, and says on the
picture that those paths are estimated.

Uses Pillow, which matplotlib already brings. Blocking: run it on the replay
worker thread. Both renderers return ``None`` when they cannot draw.
"""

import heapq
import logging
import math
import os
from collections import OrderedDict
from functools import lru_cache
from io import BytesIO
from struct import pack
from typing import Dict, List, NamedTuple, Optional, Tuple

from positions import uv
from round_replay import UNITS_PER_METRE, Beat, Cast, Story, clock

SIZE = 720                      # the map, and so the picture's width
HEAD, FOOT = 176, 72
HEIGHT = HEAD + SIZE + FOOT
FPS = 8
KEY_HOLD, HOLD, LAST_HOLD = 1_800, 700, 2_500       # ms on each real snapshot
MAX_FRAMES = 170
MAX_SPEED = 8.0                 # metres a second; faster means a teleport

BG, FLOOR, SITE, EDGE = (26, 26, 25), (62, 62, 60), (84, 80, 58), (120, 119, 114)
INK, INK2, CHIP = (255, 255, 255), (195, 194, 183), (48, 48, 46)
US, THEM, SPIKE = (57, 135, 229), (230, 103, 103), (250, 178, 25)
TONES = {"good": (12, 176, 40), "bad": (235, 98, 99), "note": (195, 194, 183)}
DISC = 19                       # radius of a player on the map

_ART = 1024                     # map art is square, this many pixels
_CELL = 8                       # walking grid, in art pixels


# ---------------------------------------------------------------------------
# Text and small shapes
# ---------------------------------------------------------------------------

_fonts: Dict[Tuple[int, bool], object] = {}


def _font(size: int, bold: bool = False):
    if (size, bold) not in _fonts:
        import matplotlib
        from PIL import ImageFont
        name = "DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf"
        _fonts[size, bold] = ImageFont.truetype(
            os.path.join(matplotlib.get_data_path(), "fonts", "ttf", name), size)
    return _fonts[size, bold]


@lru_cache(maxsize=1)
def _characters() -> frozenset:
    from matplotlib import get_data_path
    from matplotlib.ft2font import FT2Font
    return frozenset(FT2Font(os.path.join(
        get_data_path(), "fonts", "ttf", "DejaVuSans-Bold.ttf")).get_charmap())


def drawable(text: str) -> bool:
    """Whether the bundled font has every character, so no name turns into boxes."""
    return bool(text.strip()) and all(ord(c) in _characters() for c in text)


def _fit(d, text: str, size: int, width: float, bold: bool = False, smallest: int = 15):
    """The text and font that fit ``width``: shrink first, then shorten."""
    while size > smallest and d.textlength(text, font=_font(size, bold)) > width:
        size -= 1
    font = _font(size, bold)
    if d.textlength(text, font=font) <= width:
        return text, font
    while text and d.textlength(text + "…", font=font) > width:
        text = text[:-1]
    return text.rstrip() + "…", font


def _cross(d, x, y, colour, r=8, width=4):
    for w, c in ((width + 4, BG), (width, colour)):
        d.line((x - r, y - r, x + r, y + r), fill=c, width=w)
        d.line((x - r, y + r, x + r, y - r), fill=c, width=w)


def _spike(d, x, y, r=10):
    d.polygon([(x, y - r - 1), (x + r, y + r - 2), (x - r, y + r - 2)], fill=SPIKE, outline=BG)


def _mark(d, x, y, tone):
    """A shape as well as a colour, so good and bad never rely on colour alone."""
    c = TONES[tone]
    if tone == "good":
        d.polygon([(x, y - 6), (x + 7, y + 6), (x - 7, y + 6)], fill=c)
    elif tone == "bad":
        d.polygon([(x, y + 6), (x + 7, y - 6), (x - 7, y - 6)], fill=c)
    else:
        d.ellipse((x - 5, y - 5, x + 5, y + 5), fill=c)


def _dashed(d, a, b, fill, width=2, dash=8):
    length = math.dist(a, b)
    if length < 1:
        return
    ux, uy = (b[0] - a[0]) / length, (b[1] - a[1]) / length
    at = 0.0
    while at < length:
        end = min(at + dash, length)
        d.line((a[0] + ux * at, a[1] + uy * at, a[0] + ux * end, a[1] + uy * end),
               fill=fill, width=width)
        at += dash * 2


# ---------------------------------------------------------------------------
# The map: art, and routes that stay on the floor
# ---------------------------------------------------------------------------

_NEIGHBOURS = [(1, 0), (-1, 0), (0, 1), (0, -1), (1, 1), (1, -1), (-1, 1), (-1, -1)]


class Ground:
    """One map's picture in our colours, and which parts can be walked."""

    def __init__(self, art) -> None:
        from PIL import Image, ImageChops
        image, self.transform = art.image, art.transform
        red, _, blue, alpha = image.split()
        light = red.point(lambda v: 255 if v > 190 else 0)
        sites = ImageChops.subtract(red, blue).point(lambda v: 255 if v > 15 else 0)
        # Riot shades raised floor slightly lighter; keep that relief.
        shade = Image.merge("RGB", [red.point(lambda v, c=c: min(255, v * c // 118))
                                    for c in FLOOR])
        shade.paste(SITE, (0, 0), sites)
        shade.paste(EDGE, (0, 0), light)
        picture = Image.new("RGB", image.size, BG)
        picture.paste(shade, (0, 0), alpha)
        self.picture = picture.resize((SIZE, SIZE), Image.LANCZOS)

        n = _ART // _CELL
        cells = alpha.point(lambda v: 255 if v > 40 else 0).resize((n, n), Image.BOX).load()
        self.walk = {(x, y) for x in range(n) for y in range(n) if cells[x, y] > 150}
        # Hugging a wall costs a little extra, which keeps routes in the open.
        self.cost = {(x, y): 1 + .25 * sum((x + i, y + j) not in self.walk
                                           for i, j in _NEIGHBOURS) for x, y in self.walk}
        self.metre = UNITS_PER_METRE * abs(self.transform["xMultiplier"]) * _ART
        self._routes: Dict[Tuple, Optional[List[Tuple[float, float]]]] = {}

    def place(self, x: float, y: float) -> Tuple[float, float]:
        """World units to art pixels."""
        u, v = uv({"x": x, "y": y}, self.transform)
        return u * _ART, v * _ART

    def clear(self, a, b) -> bool:
        steps = max(1, int(math.dist(a, b) / 3))
        return all((int((a[0] + (b[0] - a[0]) * i / steps) // _CELL),
                    int((a[1] + (b[1] - a[1]) * i / steps) // _CELL)) in self.walk
                   for i in range(steps + 1))

    def route(self, a, b) -> Optional[List[Tuple[float, float]]]:
        """The shortest walkable way between two spots, or None without one."""
        if self.clear(a, b):
            return [a, b]
        if not self.walk:
            return None
        start, goal = self._cell(a), self._cell(b)
        best, previous, queue = {start: 0.0}, {}, [(0.0, start)]
        while queue:
            _, here = heapq.heappop(queue)
            if here == goal:
                break
            for i, j in _NEIGHBOURS:
                there = (here[0] + i, here[1] + j)
                if there not in self.walk or (
                        i and j and ((there[0], here[1]) not in self.walk
                                     or (here[0], there[1]) not in self.walk)):
                    continue
                cost = best[here] + math.hypot(i, j) * self.cost[there]
                if cost < best.get(there, math.inf):
                    best[there], previous[there] = cost, here
                    heapq.heappush(queue, (cost + math.dist(there, goal), there))
        if goal not in best:
            return None
        cells = [goal]
        while cells[-1] != start:
            cells.append(previous[cells[-1]])
        points = [a] + [((x + .5) * _CELL, (y + .5) * _CELL) for x, y in reversed(cells)] + [b]
        path, i = [a], 0
        while i < len(points) - 1:      # pull the string tight
            j = len(points) - 1
            while j > i + 1 and not self.clear(points[i], points[j]):
                j -= 1
            path.append(points[j])
            i = j
        return path

    def _cell(self, p):
        c = (int(p[0] // _CELL), int(p[1] // _CELL))
        return c if c in self.walk else min(
            self.walk, key=lambda w: (w[0] - c[0]) ** 2 + (w[1] - c[1]) ** 2)


def _length(path) -> float:
    return sum(math.dist(a, b) for a, b in zip(path, path[1:]))


def _along(path, fraction: float):
    left = _length(path) * fraction
    for a, b in zip(path, path[1:]):
        step = math.dist(a, b)
        if step and left <= step:
            return a[0] + (b[0] - a[0]) * left / step, a[1] + (b[1] - a[1]) * left / step
        left -= step
    return path[-1]


_grounds: "OrderedDict[str, Ground]" = OrderedDict()


def ground_for(name: str, assets) -> Optional[Ground]:
    """The map's ground, keeping the last two maps in memory."""
    if name not in _grounds:
        art = assets.map_art(name)
        if art is None:
            return None
        _grounds[name] = Ground(art)
        while len(_grounds) > 2:
            _grounds.popitem(last=False)
    _grounds.move_to_end(name)
    return _grounds[name]


# ---------------------------------------------------------------------------
# Where everyone is
# ---------------------------------------------------------------------------

class Spot(NamedTuple):
    at: Tuple[float, float]     # art pixels
    angle: Optional[float]      # facing on the picture, radians
    guess: float                # ms to the nearest recorded position, 0 = recorded


class Tracks:
    """Every player's recorded positions in one round, and the ways between."""

    def __init__(self, events, ground: Ground) -> None:
        self.ground = ground
        self.points: Dict[int, List[Tuple[int, Tuple[float, float], Optional[float], bool]]] = {}
        self.deaths: List[Tuple[int, int, Tuple[float, float]]] = []
        for e in events:
            for i, x, y, facing in e["p"]:
                angle = None if facing is None else math.atan2(-math.cos(facing), math.sin(facing))
                self._add(i, e["t"], ground.place(x, y), angle, False)
            if e["k"] == "kill" and "at" in e:
                at = ground.place(*e["at"])
                self._add(e["v"], e["t"], at, None, True)
                self.deaths.append((e["t"], e["v"], at))
        self._legs: Dict[Tuple[int, int], Optional[List[Tuple[float, float]]]] = {}

    def _add(self, i, t, at, angle, died) -> None:
        points = self.points.setdefault(i, [])
        if points and points[-1][0] == t:
            if died:
                points[-1] = (t, at, points[-1][2], True)
            return
        points.append((t, at, angle, died))

    def at(self, t: float) -> Dict[int, Spot]:
        """Everyone on the map at ``t``, including anyone dying right then."""
        result = {}
        for i, points in self.points.items():
            before = after = None
            for n, point in enumerate(points):
                if point[0] <= t:
                    before = n
                elif after is None:
                    after = n
            if before is None:
                continue
            t0, at0, angle0, died = points[before]
            if t0 == t:
                result[i] = Spot(at0, angle0, 0)
            elif not died and after is not None:
                t1, at1, _, _ = points[after]
                result[i] = self._between(i, before, t, t0, at0, t1, at1)
        return result

    def _between(self, i, n, t, t0, at0, t1, at1) -> Spot:
        guess, part = min(t - t0, t1 - t), (t - t0) / (t1 - t0)
        if (i, n) not in self._legs:
            path = self.ground.route(at0, at1)
            if path and _length(path) / self.ground.metre / ((t1 - t0) / 1000) > MAX_SPEED:
                path = None
            self._legs[i, n] = path
        path = self._legs[i, n]
        if path is None:        # a teleport: show both ends, never a slide
            return Spot(at0 if part < .5 else at1, None, guess)
        here, ahead = _along(path, part), _along(path, min(1, part + .04))
        angle = (math.atan2(ahead[1] - here[1], ahead[0] - here[0])
                 if math.dist(here, ahead) > 1 else None)
        return Spot(here, angle, guess)


# ---------------------------------------------------------------------------
# The picture
# ---------------------------------------------------------------------------

class Painter:
    """Draws frames of one round. Fixed parts are drawn once and reused."""

    def __init__(self, replay, story: Story, cast: Cast, ground: Ground, assets) -> None:
        from PIL import Image
        self.Image = Image
        self.events = replay["rounds"][story.number - 1]["e"]
        self.story, self.cast, self.ground = story, cast, ground
        self.tracks = Tracks(self.events, ground)
        self.icons = {i: assets.agent_icon(a) for i, a in enumerate(cast.agent)}
        order = sorted(range(len(cast.team)), key=lambda i: (i not in cast.linked, i))
        self.ours = [i for i in order if cast.ours(i)]
        self.theirs = [i for i in order if not cast.ours(i)]
        self._sprites: Dict[Tuple, object] = {}
        self._heads: Dict[int, object] = {}

    def colour(self, i):
        return US if self.cast.ours(i) else THEM

    def point(self, at):
        return at[0] * SIZE / _ART, at[1] * SIZE / _ART

    # -- players ------------------------------------------------------------

    def face(self, i, size: int):
        """An agent's round portrait, or their initial when the art is missing."""
        from PIL import ImageDraw
        key = ("face", i, size)
        if key not in self._sprites:
            big = size * 4
            image = self.Image.new("RGBA", (big, big), (0, 0, 0, 0))
            d = ImageDraw.Draw(image)
            d.ellipse((0, 0, big - 1, big - 1), fill=(38, 40, 44))
            icon = self.icons.get(i)
            if icon is None:
                d.text((big / 2, big / 2), self.cast.agent[i][:1], font=_font(big // 2, True),
                       fill=INK, anchor="mm")
            else:
                mask = self.Image.new("L", (big, big), 0)
                ImageDraw.Draw(mask).ellipse((0, 0, big - 1, big - 1), fill=255)
                art = self.Image.new("RGBA", (big, big), (0, 0, 0, 0))
                art.alpha_composite(icon.resize((big, big), self.Image.LANCZOS))
                image.paste(self.Image.alpha_composite(image, art), (0, 0), mask)
            self._sprites[key] = image.resize((size, size), self.Image.LANCZOS)
        return self._sprites[key]

    def disc(self, i, angle, strength: float, ringed: bool):
        """A player on the map: portrait, team ring and a pointer for facing."""
        from PIL import ImageDraw
        turn = None if angle is None else round(angle * 12)
        key = ("disc", i, turn, round(strength * 5), ringed)
        if key not in self._sprites:
            z, box = 4, 76
            image = self.Image.new("RGBA", (box * z, box * z), (0, 0, 0, 0))
            d = ImageDraw.Draw(image)
            c, r = box * z / 2, DISC * z

            def circle(radius, fill):
                d.ellipse((c - radius, c - radius, c + radius, c + radius), fill=fill)
            if turn is not None:
                a, tip = turn / 12, r + 13 * z
                d.polygon([(c + tip * math.cos(a), c + tip * math.sin(a))]
                          + [(c + r * math.cos(a + o), c + r * math.sin(a + o))
                             for o in (.5, -.5)], fill=self.colour(i))
            if ringed:
                circle(r + 5 * z, INK)
            circle(r + z, BG)
            circle(r, self.colour(i))
            image = image.resize((box, box), self.Image.LANCZOS)
            face = self.face(i, 2 * (DISC - 3))
            image.alpha_composite(face, (box // 2 - DISC + 3, box // 2 - DISC + 3))
            if strength < 1:
                image.putalpha(image.getchannel("A").point(lambda v: int(v * strength)))
            self._sprites[key] = image
        return self._sprites[key]

    # -- header, map, footer --------------------------------------------------

    def head(self, n: int):
        """Title, who is standing, what just happened and why it matters."""
        from PIL import ImageDraw
        if n in self._heads:
            return self._heads[n]
        story, beat = self.story, self.story.beats[n]
        image = self.Image.new("RGB", (SIZE, HEAD), BG)
        d = ImageDraw.Draw(image)

        x = SIZE - 20
        for count, colour in ((beat.them, THEM), (beat.us, US)):
            d.text((x, 24), str(count), font=_font(26, True), fill=INK, anchor="rm")
            x -= d.textlength(str(count), font=_font(26, True)) + 8
            d.ellipse((x - 12, 18, x, 30), fill=colour)
            x -= 20
            if colour == THEM:
                d.text((x, 24), "v", font=_font(18), fill=INK2, anchor="rm")
                x -= 20
        title = f"Round {story.number}" + (f", {story.side}" if story.side else "")
        text, font = _fit(d, f"{title}: {story.headlines[0]}", 23, x - 30, True)
        d.text((20, 24), text, font=font, fill=INK, anchor="lm")

        fallen = beat.fallen
        # Our five get room for names; the other team is agents only.
        for team, left, step in ((self.ours, 20, 92), (self.theirs, SIZE - 20 - 5 * 42, 42)):
            for slot, i in enumerate(team[:5]):
                cx = left + step * slot + step / 2
                face, dead = self.face(i, 34), i in fallen
                d.ellipse((cx - 19, 45, cx + 19, 83), fill=CHIP if dead else self.colour(i))
                if dead:
                    face = self.Image.blend(face, self.Image.new("RGBA", face.size, BG + (0,)), .6)
                image.paste(face, (int(cx - 17), 47), face)
                if dead:
                    _cross(d, cx, 64, INK2, 9, 3)
                if team is self.ours:
                    name, font = _fit(d, self.cast.short(i), 15, step - 6, smallest=13)
                    d.text((cx, 96), name, font=font, fill=INK2 if dead else INK, anchor="mm")

        time = clock(beat.t)
        d.text((20, 124), time, font=_font(21, True), fill=INK, anchor="lm")
        x = 32 + d.textlength(time, font=_font(21, True))
        text, font = _fit(d, beat.text, 19, SIZE - 20 - x)
        d.text((x, 124), text, font=font, fill=INK, anchor="lm")

        x = 20
        for tag in beat.tags:
            width = d.textlength(tag.text, font=_font(16, True)) + 40
            if x + width > SIZE - 20:
                break
            d.rounded_rectangle((x, 142, x + width, 169), 13, fill=CHIP)
            _mark(d, x + 16, 156, tag.tone)
            d.text((x + 29, 156), tag.text, font=_font(16, True), fill=INK, anchor="lm")
            x += width + 8
        self._heads[n] = image
        return image

    def frame(self, t: float, n: int, exact: bool):
        """The round at ``t``, with beat ``n`` the latest to have happened."""
        from PIL import ImageDraw
        story, beat, event = self.story, self.story.beats[n], self.events[n]
        ground = self.ground.picture.copy()
        d = ImageDraw.Draw(ground)
        spots = self.tracks.at(t)
        places = {i: self.point(s.at) for i, s in spots.items()}

        for died, i, at in self.tracks.deaths:
            if died <= t and not (exact and died == t and i == beat.victim):
                _cross(d, *self.point(at), self.colour(i))
        for e in self.events:
            if e["k"] == "plant" and e["t"] <= t and "at" in e:
                _spike(d, *self.point(self.ground.place(*e["at"])))

        fight = exact and beat.kind == "kill"
        fell = places.get(beat.victim) if fight else None
        help_at = None          # where the nearest teammate to an untraded death was
        if fell:
            if beat.helper and any(tag.key == "untraded" for tag in beat.tags):
                help_at = places.get(beat.helper[0])
            if help_at:
                _dashed(d, fell, help_at, INK, 3)
            if beat.actor in places and beat.actor != beat.victim:
                d.line((*places[beat.actor], *fell), fill=INK, width=3)
            if beat.avenged is not None:
                spot = next((self.point(at) for died, i, at in reversed(self.tracks.deaths)
                             if i == beat.avenged and died < t), None)
                if spot:
                    d.ellipse((spot[0] - 17, spot[1] - 17, spot[0] + 17, spot[1] + 17),
                              outline=INK, width=3)

        duel = beat.us == 1 and beat.them == 1
        fallen = beat.fallen
        for i in sorted(spots, key=lambda i: (i not in fallen, not self.cast.ours(i), i)):
            spot = spots[i]
            strength = 1 if exact else max(.6, 1 - spot.guess / 8000)
            sprite = self.disc(i, spot.angle, strength, duel and i not in fallen)
            x, y = places[i]
            ground.paste(sprite, (int(x - 38), int(y - 38)), sprite)
        busy = [(x - 11, y - 11, x + 11, y + 11) for x, y in
                (self.point(self.ground.place(*e["at"])) for e in self.events
                 if e["k"] == "plant" and e["t"] <= t and "at" in e)]
        if fell:
            _cross(d, *fell, INK, 13)
            if help_at and math.dist(fell, help_at) > 90:
                x, y = (fell[0] + help_at[0]) / 2, (fell[1] + help_at[1]) / 2
                d.text((x, y), f"{beat.helper[1]} m", font=_font(17, True), fill=INK,
                       anchor="mm", stroke_width=4, stroke_fill=BG)
                busy.append((x - 28, y - 13, x + 28, y + 13))
        if exact:               # names would jump about while everyone moves
            self._names(d, places, busy)

        image = self.Image.new("RGB", (SIZE, HEIGHT), BG)
        image.paste(self.head(n), (0, 0))
        image.paste(ground, (0, HEAD))
        self._foot(ImageDraw.Draw(image), t, n, exact)
        return image

    def _names(self, d, places, busy) -> None:
        """Squad names beside their portraits, wherever one fits cleanly."""
        font, taken = _font(15, True), list(busy)
        discs = [(x - 21, y - 21, x + 21, y + 21) for x, y in places.values()]
        for i in self.ours:
            if i not in places or i not in self.cast.linked:
                continue
            x, y = places[i]
            text, _ = _fit(d, self.cast.linked[i], 15, 170, True)
            half = d.textlength(text, font=font) / 2 + 3
            inside = min(max(x, half + 3), SIZE - half - 3)     # slide in from the edge
            for cx, cy in ((inside, y - 32), (inside, y + 33),
                           (x + 27 + half, y), (x - 27 - half, y)):
                box = (cx - half, cy - 10, cx + half, cy + 10)
                if (box[0] < 2 or box[1] < 2 or box[2] > SIZE - 2 or box[3] > SIZE - 2
                        or any(_overlap(box, other) for other in discs + taken)):
                    continue
                d.text((cx, cy), text, font=font, fill=INK, anchor="mm",
                       stroke_width=3, stroke_fill=BG)
                taken.append(box)
                break

    def _foot(self, d, t, n, exact) -> None:
        """The round's flow: who got each kill, when, and where we are in it."""
        beats, y = self.story.beats, HEAD + SIZE + 20
        left, right = 76, SIZE - 76
        last = max(beats[-1].t, 1)

        def across(ms):
            return left + (right - left) * min(ms / last, 1)
        d.line((left, y, right, y), fill=EDGE, width=2)
        d.line((left, y, across(t), y), fill=INK2, width=4)
        d.text((left - 18, y), "0:00", font=_font(15), fill=INK2, anchor="rm")
        d.text((right + 18, y), clock(last), font=_font(15), fill=INK2, anchor="lm")
        for i, beat in sorted(enumerate(beats), key=lambda b: b[0] == n):   # current on top
            x, r = across(beat.t), 8 if beat.key else 5
            if i == n:
                d.ellipse((x - r - 4, y - r - 4, x + r + 4, y + r + 4), fill=INK)
            if beat.kind == "plant":
                _spike(d, x, y, 8)
                continue
            fill = US if beat.good else THEM if beat.good is False else INK2
            d.ellipse((x - r - 2, y - r - 2, x + r + 2, y + r + 2), fill=BG)
            d.ellipse((x - r, y - r, x + r, y + r), fill=fill)

        x, y = 20, HEAD + SIZE + 54
        for shape, text in ((US, "Us"), (THEM, "Them"), ("cross", "Died here"),
                            ("spike", "Spike")):
            if shape == "cross":
                _cross(d, x + 6, y, INK2, 5, 3)
            elif shape == "spike":
                _spike(d, x + 6, y, 7)
            else:
                d.ellipse((x, y - 6, x + 12, y + 6), fill=shape)
            d.text((x + 19, y), text, font=_font(15), fill=INK2, anchor="lm")
            x += 37 + d.textlength(text, font=_font(15))
        d.text((SIZE - 20, y), "Exact positions" if exact else "Faded = estimated path",
               font=_font(15), fill=INK2, anchor="rm")


def _overlap(a, b) -> bool:
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


# ---------------------------------------------------------------------------
# Renderers
# ---------------------------------------------------------------------------

def _painter(replay, story, cast, assets) -> Optional[Painter]:
    if not story.beats:
        return None
    ground = ground_for(replay["map"], assets)
    return Painter(replay, story, cast, ground, assets) if ground else None


def _palette(pictures, colours: int):
    """A palette taken from up to four pictures, with every colour that carries
    meaning in it exactly, so the spike or a team never drifts to another hue."""
    from PIL import Image
    exact = [US, THEM, SPIKE, BG, FLOOR, SITE, EDGE, INK, INK2, CHIP, *TONES.values()]
    half = (SIZE // 2, HEIGHT // 2)     # plenty for picking colours
    sheet = Image.new("RGB", (half[0] * 4, half[1]), BG)
    for k, picture in enumerate(pictures):
        sheet.paste(picture.resize(half, Image.NEAREST), (k * half[0], 0))
    mixed = sheet.quantize(colours - len(exact)).getpalette()[:3 * (colours - len(exact))]
    palette = Image.new("P", (1, 1))
    palette.putpalette([v for colour in exact for v in colour] + mixed)
    return palette


class _Gif:
    """Writes a looping GIF frame by frame.

    Pillow's own writer keeps every frame until the end, about 70 MB for a
    long round. This keeps one, and stores only the pixels that changed.
    """

    SAME = 255                  # palette index meaning "as in the last frame"

    def __init__(self, palette) -> None:
        colours = bytes(palette.getpalette()).ljust(768, b"\0")[:768]
        self.out = BytesIO()
        self.out.write(b"GIF89a" + pack("<HHBBB", SIZE, HEIGHT, 0xF7, 0, 0) + colours
                       + b"!\xff\x0bNETSCAPE2.0\x03\x01\0\0\0")
        self.palette, self.last = palette, None

    def add(self, image, ms: int) -> None:
        from PIL import Image, ImageChops
        from PIL.GifImagePlugin import getdata
        frame = image.quantize(palette=self.palette, dither=Image.Dither.NONE)
        index = Image.frombytes("L", frame.size, frame.tobytes())
        offset, options = (0, 0), {}
        if self.last is not None:
            changed = ImageChops.difference(index, self.last)
            box = changed.getbbox() or (0, 0, 1, 1)
            same = changed.crop(box).point(lambda v: 0 if v else 255)
            frame = frame.crop(box)
            frame.paste(self.SAME, (0, 0), same)
            offset, options = box[:2], {"transparency": self.SAME}
        self.last = index
        for part in getdata(frame, offset, duration=ms, disposal=1, **options):
            self.out.write(part)

    def finish(self) -> BytesIO:
        self.out.write(b";")
        self.out.seek(0)
        return self.out


def render_moment(replay, story: Story, cast: Cast, step: int, assets) -> Optional[BytesIO]:
    """One recorded moment as a PNG."""
    try:
        from PIL import Image
        painter = _painter(replay, story, cast, assets)
        if painter is None:
            return None
        image = painter.frame(story.beats[step].t, step, True)
        out = BytesIO()
        image.quantize(palette=_palette([image], 200), dither=Image.Dither.NONE).save(
            out, "PNG", optimize=True)
        out.seek(0)
        return out
    except Exception:
        logging.exception("Drawing a replay moment failed")
        return None


def plan(beats: Tuple[Beat, ...]) -> List[Tuple[float, int, bool, int]]:
    """The animation as (round time, beat, exact, ms on screen).

    Every recorded moment is held, key ones longest. The time between them is
    squeezed, so a quiet minute does not play as one.
    """
    gaps = [max(3, int(min(1.8, max(.4, (b.t - a.t) / 1000 * .2)) * FPS))
            for a, b in zip(beats, beats[1:])]
    spare = MAX_FRAMES - len(beats)
    if sum(gaps) > spare:
        gaps = [max(2, g * spare // sum(gaps)) for g in gaps]
    frames = []
    for i, beat in enumerate(beats):
        hold = LAST_HOLD if i == len(beats) - 1 else KEY_HOLD if beat.key else HOLD
        frames.append((beat.t, i, True, hold))
        if i < len(gaps):
            step = (beats[i + 1].t - beat.t) / gaps[i]
            # Simultaneous events have nothing to move between.
            frames += [(beat.t + step * j, i, False, 1000 // FPS // 10 * 10)
                       for j in range(1, gaps[i]) if step > 0]
    return frames


def render_round(replay, story: Story, cast: Cast, assets) -> Optional[BytesIO]:
    """The whole round as a looping GIF."""
    try:
        painter = _painter(replay, story, cast, assets)
        if painter is None:
            return None
        frames = plan(story.beats)
        sample = sorted({0, len(frames) // 3, len(frames) * 2 // 3, len(frames) - 1})
        gif = _Gif(_palette((painter.frame(*frames[k][:3]) for k in sample), 160))
        for t, beat, exact, ms in frames:
            gif.add(painter.frame(t, beat, exact), ms)
        return gif.finish()
    except Exception:
        logging.exception("Drawing a round replay failed")
        return None

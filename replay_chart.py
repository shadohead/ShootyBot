"""Draws a round replay the way a broadcast shows one.

The minimap is in the middle, a card for every player on either side (what
they bought, who is down), the score, clock and buys above, and the key
moments and kill feed below the cards. One picture serves the whole stack:
squad members go by name and nobody is singled out.

``Painter.frame`` draws any instant of the round, and ``replay_video`` strings
them together. Nothing in it needs a legend: what a mark can't say by itself is
said in words.

Uses Pillow, which matplotlib already brings. Blocking and busy: it runs in
``replay_worker``.
"""

import math
import os
from functools import lru_cache
from typing import Dict, List, NamedTuple, Optional, Tuple

import palette
from palette import FAINT, GROUND, INK, RULE, SPIKE_INK, THEM, US
from replay_ground import SIZE, Ground, Tracks, ground_for
from replay_magnifier import GLASS, WIDE, Magnifiers
from replay_pace import Pace
from round_replay import (ROUND_MS, SPIKE, SPIKE_MS, Beat, Cast, Story, add_kill, buy_type, clock)

WIDTH, HEIGHT = 1280, 720
TOP = 76                        # score and clock, above the map
SIDE = (WIDTH - SIZE) // 2      # the columns beside the map
PAD = 16
CARD, CARD_STEP = 62, 68        # a player's card, and from one to the next
LIST_TOP = TOP + 8 + 5 * CARD_STEP + 12
FEED_ROW = 27
LIST_END = LIST_TOP + 15 + 8 * FEED_ROW     # room for eight kills in the feed
TIMELINE = HEIGHT - 22
GROW_MS = 200                   # how fast a shot's arrow reaches its victim
DISC = 15                       # radius of a player on the map
HALF = 40                       # half the box a player is drawn in, pointer included

TONES = {"good": palette.GOOD, "bad": palette.BAD, "note": FAINT}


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


def _fit(d, text: str, size: int, width: float, bold: bool = False, smallest: int = 14):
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
    for w, c in ((width + 4, GROUND), (width, colour)):
        d.line((x - r, y - r, x + r, y + r), fill=c, width=w)
        d.line((x - r, y + r, x + r, y - r), fill=c, width=w)


def _paste(image, sprite, x, y) -> None:
    """With its middle at a spot."""
    image.paste(sprite, (round(x - sprite.width / 2), round(y - sprite.height / 2)), sprite)


@lru_cache(maxsize=None)
def _spike(high: int, colour=SPIKE_INK):
    """The spike, point down in the ground, with a dark edge."""
    from PIL import Image, ImageDraw
    z, wide = 8, round(high * .72)
    image = Image.new("RGBA", ((wide + 4) * z, (high + 4) * z), (*GROUND, 0))
    d = ImageDraw.Draw(image)

    def at(*points):
        return [((2 + x * wide) * z, (2 + y * high) * z) for x, y in points]
    shape = at((.3, 0), (.7, 0), (1, .28), (.5, 1), (0, .28))
    d.line([*shape, *shape[:2]], fill=GROUND, width=4 * z, joint="curve")
    d.polygon(shape, fill=colour)
    d.polygon(at((.5, .16), (.66, .32), (.5, .66), (.34, .32)), fill=GROUND)
    return image.resize((wide + 4, high + 4), Image.LANCZOS)


def _mark(d, x, y, tone):
    """A shape as well as a colour, so good and bad never rely on colour alone."""
    c = TONES[tone]
    if tone == "good":
        d.polygon([(x, y - 6), (x + 7, y + 6), (x - 7, y + 6)], fill=c)
    elif tone == "bad":
        d.polygon([(x, y + 6), (x + 7, y - 6), (x - 7, y - 6)], fill=c)
    else:
        d.ellipse((x - 5, y - 5, x + 5, y + 5), fill=c)


def _plate(d, box, colour, cut: int, left: bool = False) -> None:
    """A box without its lower right corner, or without its lower ``left`` one."""
    x0, y0, x1, y1 = box
    d.polygon([(x0, y0), (x1, y0), (x1, y1), (x0 + cut, y1), (x0, y1 - cut)] if left else
              [(x0, y0), (x1, y0), (x1, y1 - cut), (x1 - cut, y1), (x0, y1)], fill=colour)


def _framed(d, box, frame, cut: int, width: int = 1, fill=GROUND) -> None:
    """One with an edge around it."""
    x0, y0, x1, y1 = box
    _plate(d, box, frame, cut)
    _plate(d, (x0 + width, y0 + width, x1 - width, y1 - width), fill, cut - width // 2)


@lru_cache(maxsize=1)
def _headshot():
    """A shot into somebody's head."""
    from PIL import Image, ImageDraw
    z = 8
    image = Image.new("RGBA", (24 * z, 20 * z), (*INK, 0))
    d = ImageDraw.Draw(image)

    def box(x, y, rx, ry):
        return (x - rx) * z, (y - ry) * z, (x + rx) * z, (y + ry) * z
    d.pieslice(box(16, 20, 8, 7), 180, 360, fill=INK)
    d.ellipse(box(16, 7, 5.8, 6.4), fill=(*INK, 0))
    d.ellipse(box(16, 7, 4.6, 5.2), fill=INK)
    d.polygon([(x * z, y * z) for x, y in ((0, 6), (7, 6), (7, 3.6), (10.6, 7), (7, 10.4),
                                          (7, 8), (0, 8))], fill=INK)
    return image.resize((24, 20), Image.LANCZOS)


def _wrap(d, text: str, font, width: float) -> List[str]:
    """Lines that fit ``width``, two of them parting at a comma if they can."""
    if d.textlength(text, font=font) > width and ", " in text:
        parts = text.rsplit(", ", 1)
        parts[0] += ","
        if all(d.textlength(part, font=font) <= width for part in parts):
            return parts
    lines = [""]
    for word in text.split():
        longer = f"{lines[-1]} {word}".strip()
        if lines[-1] and d.textlength(longer, font=font) > width:
            lines.append(word)
        else:
            lines[-1] = longer
    if len(lines) > 1 and " " not in lines[-1] and " " in lines[-2]:
        rest, word = lines[-2].rsplit(" ", 1)
        last = f"{word} {lines[-1]}"
        if d.textlength(last, font=font) <= width:      # no word alone on the last one
            lines[-2:] = [rest, last]
    return lines


class Moment(NamedTuple):
    """A line in the key moments list."""
    t: int
    tone: str
    text: str


def moments(story: Story, cast: Cast) -> List[Moment]:
    """The round's tags as lines that stand on their own.

    What gives the ending away waits for the end of the round.
    """
    result, ending = [], []
    for beat in story.beats:
        keys = {tag.key for tag in beat.tags}
        alone = "not traded" + (f", help {beat.helper[1]} m away" if beat.helper else "")
        for tag in beat.tags:
            text = tag.text
            if tag.key == "help" or (tag.key == "first" and "untraded" in keys):
                continue                    # said by the untraded line
            if tag.key == "swing":
                ending.append(Moment(max(story.end, story.beats[-1].t), tag.tone, text))
                continue
            if tag.key == "first":
                text = f"{text}: {cast.who(beat.victim if tag.tone == 'bad' else beat.actor)}"
            elif tag.key == "untraded":
                text = (f"First death: {cast.who(beat.victim)}, {alone}" if "first" in keys
                        else f"{cast.who(beat.victim, True)} {alone}")
            result.append(Moment(beat.t, tag.tone, text))
    return result + ending


# ---------------------------------------------------------------------------
# The picture
# ---------------------------------------------------------------------------

class Painter:
    """Draws instants of one round.

    Almost everything changes only when something happens, so that part is
    drawn once per event (``_scene``) and a frame adds the clock and the
    players on top.
    """

    def __init__(self, replay, story: Story, cast: Cast, ground: Ground, assets) -> None:
        from PIL import Image
        self.Image = Image
        self.events = replay["rounds"][story.number - 1]["e"]
        self.story, self.cast, self.ground, self.assets = story, cast, ground, assets
        sides = None
        if story.side:
            other = "defense" if story.side == "attack" else "attack"
            sides = [story.side if cast.ours(i) else other for i in range(len(cast.team))]
        self.tracks = Tracks(self.events, ground, sides)
        order = sorted(range(len(cast.team)), key=lambda i: (i not in cast.linked, i))
        self.ours = [i for i in order if cast.ours(i)][:5]
        self.theirs = [i for i in order if not cast.ours(i)][:5]
        self.moments = moments(story, cast)
        self.pace = Pace(story, self.tracks.start)
        self.magnifiers = Magnifiers(story, self.pace, self.tracks)
        self.view = WIDE                    # the map or a magnifier, whichever is being drawn
        self._last_close: Tuple = (None, None)
        self._sprites: Dict[Tuple, object] = {}
        self._last_scene: Tuple = (None, None)

    def colour(self, i):
        return US if self.cast.ours(i) else THEM

    def point(self, at):
        """Where a spot is on what is being drawn, the map or a magnifier."""
        x, y = self.ground.pixel(at)
        return (x - self.view.left) * self.view.zoom, (y - self.view.top) * self.view.zoom

    # -- icons ----------------------------------------------------------------

    def face(self, i, size: int, dead: bool = False):
        """An agent's round portrait, or their initial when the art is missing."""
        from PIL import ImageDraw
        key = ("face", self.cast.agent[i], size, dead)
        if key not in self._sprites:
            big = size * 4
            image = self.Image.new("RGBA", (big, big), (0, 0, 0, 0))
            d = ImageDraw.Draw(image)
            d.ellipse((0, 0, big - 1, big - 1), fill=RULE)
            icon = self.assets.agent_icon(self.cast.agent[i])
            if icon is None:
                d.text((big / 2, big / 2), self.cast.agent[i][:1], font=_font(big // 2, True),
                       fill=INK, anchor="mm")
            else:
                mask = self.Image.new("L", (big, big), 0)
                ImageDraw.Draw(mask).ellipse((0, 0, big - 1, big - 1), fill=255)
                art = self.Image.new("RGBA", (big, big), (0, 0, 0, 0))
                art.alpha_composite(icon.resize((big, big), self.Image.LANCZOS))
                image.paste(self.Image.alpha_composite(image, art), (0, 0), mask)
            image = image.resize((size, size), self.Image.LANCZOS)
            if dead:
                alpha = image.getchannel("A").point(lambda v: v * 2 // 5)
                image = image.convert("L").convert("RGBA")
                image.putalpha(alpha)
            self._sprites[key] = image
        return self._sprites[key]

    def icon(self, kind: str, name, width: int, height: int):
        """A weapon or piece of armour scaled to fit, or None without art."""
        key = (kind, name, width, height)
        if key not in self._sprites:
            art = name and getattr(self.assets, f"{kind}_icon")(name)
            if art:
                scale = min(width / art.width, height / art.height)
                art = art.resize((max(1, round(art.width * scale)),
                                  max(1, round(art.height * scale))), self.Image.LANCZOS)
            self._sprites[key] = art or None
        return self._sprites[key]

    def disc(self, i, angle, strength: float, ringed: bool, big: bool = False,
             down: bool = False):
        """A player on the map: portrait, team ring and a pointer for facing.
        ``big`` is the killer of the moment and ``down`` their victim."""
        from PIL import ImageDraw
        turn = None if angle is None else round(angle * 5) % 31
        size = DISC + 5 * big
        key = ("disc", i, turn, round(strength * 4), ringed, size, down)
        if key not in self._sprites:
            if len(self._sprites) > 600:        # they are quick to draw again
                self._sprites.clear()
            z, box = 4, 2 * HALF
            image = self.Image.new("RGBA", (box * z, box * z), (0, 0, 0, 0))
            d = ImageDraw.Draw(image)
            c, r = box * z / 2, size * z

            def circle(radius, fill):
                d.ellipse((c - radius, c - radius, c + radius, c + radius), fill=fill)
            if turn is not None:
                a, tip = turn / 5, r + 11 * z
                d.polygon([(c + tip * math.cos(a), c + tip * math.sin(a))]
                          + [(c + r * math.cos(a + o), c + r * math.sin(a + o))
                             for o in (.55, -.55)], fill=self.colour(i))
            if ringed:
                circle(r + 4 * z, INK)
            circle(r + z, GROUND)
            circle(r, self.colour(i))
            inner = size - 3
            if down:
                circle(inner * z, GROUND)
            image = image.resize((box, box), self.Image.LANCZOS)
            face = self.face(i, 2 * inner)
            if down:                # grey, though not as dark as on their card
                grey = face.convert("L").convert("RGBA")
                grey.putalpha(face.getchannel("A").point(lambda v: v * 3 // 4))
                face = grey
            image.alpha_composite(face, (box // 2 - inner,) * 2)
            if strength < 1:
                image.putalpha(image.getchannel("A").point(lambda v: int(v * strength)))
            self._sprites[key] = image
        return self._sprites[key]

    # -- what changes only when something happens --------------------------------

    def _scene(self, n: int, over: bool):
        from PIL import ImageDraw
        if self._last_scene[0] == (n, over):
            return self._last_scene[1]
        image = self.Image.new("RGB", (WIDTH, HEIGHT), GROUND)
        d = ImageDraw.Draw(image)
        done = self.story.beats[:n + 1]
        fallen = done[-1].fallen if done else frozenset()
        self._score(d, fallen, over)
        self._cards(image, d, done, fallen)
        self._moments(image, d, done[-1].t if done else 0, over)
        self._feed(image, d, done)
        self._line(d)
        self._last_scene = ((n, over), image)
        return image

    def _score(self, d, fallen, over) -> None:
        story = self.story
        us, them = story.score
        if over:
            us, them = us + (story.won is True), them + (story.won is False)
        other = {"attack": "defense", "defense": "attack"}.get(story.side)
        for team, label, side, colour, score, flip in (
                (self.ours, "Our team", story.side, US, us, False),
                (self.theirs, "Opponents", other, THEM, them, True)):
            def across(v):
                return WIDTH - v if flip else v
            anchor = "rm" if flip else "lm"
            d.rectangle(sorted((across(PAD), across(PAD + 5)))[:1] + [14]
                        + sorted((across(PAD), across(PAD + 5)))[1:] + [62], fill=colour)
            d.text((across(PAD + 16), 26), label + (f", {side}" if side else ""),
                   font=_font(20, True), fill=INK, anchor=anchor)
            if story.buys:
                total, kind = buy_type(story, team)
                d.text((across(PAD + 16), 52), f"{kind}, {total:,} loadout", font=_font(16),
                       fill=FAINT, anchor=anchor)
            d.text((across(524), 38), str(score), font=_font(40, True), fill=INK, anchor="mm")
            for k in range(len(team)):          # one pip per player, gone when they are
                x = across(470 - 20 * k)
                up = k < len(team) - sum(i in fallen for i in team)
                d.ellipse((x - 7, 31, x + 7, 45), fill=colour if up else None,
                          outline=colour if up else RULE, width=2)
        d.text((WIDTH / 2, 13), f"Round {story.number}", font=_font(14, True), fill=FAINT,
               anchor="mm")

    def _cards(self, image, d, done, fallen) -> None:
        story, team = self.story, self.cast.team
        tally = [list(t) for t in story.tally] if story.tally else None
        kills, died, traded, guns = {}, {}, set(), {}
        for beat in done:
            if beat.kind != "kill":
                continue
            died[beat.victim] = beat.t
            traded.discard(beat.victim)
            if beat.actor is not None and team[beat.actor] != team[beat.victim]:
                kills[beat.actor] = kills.get(beat.actor, 0) + 1
                if beat.weapon and beat.weapon != "Melee":
                    guns[beat.actor] = beat.weapon      # they may have picked one up
            if beat.avenged is not None:
                traded.add(beat.avenged)
            if tally:
                add_kill(tally, beat.actor, beat.victim, beat.weapon, beat.assists, team)
        for players, left, flip in ((self.ours, PAD, False),
                                    (self.theirs, SIDE + SIZE + PAD, True)):
            for k, i in enumerate(players):
                self._card(image, d, i, left, TOP + 8 + k * CARD_STEP, flip,
                           died.get(i) if i in fallen else None, i in traded,
                           kills.get(i, 0), tally and tally[i], guns.get(i))

    def _card(self, image, d, i, left, y, flip, died, traded, kills, tally, gun) -> None:
        """One player. ``flip`` mirrors it for the other side of the map."""
        wide, dead = SIDE - 2 * PAD, died is not None
        near, far = ("rm", "lm") if flip else ("lm", "rm")

        def across(v):
            return left + wide - v if flip else left + v

        def put(icon, v, middle):
            """Paste ``icon`` with its near edge at ``v``; returns where it ends."""
            image.paste(icon, (int(across(v) - (icon.width if flip else 0)),
                               int(middle - icon.height / 2)), icon)
            return v + icon.width
        _plate(d, (left, y, left + wide, y + CARD), palette.EMPTY if dead else palette.CARD, 12, flip)
        edge = sorted((across(0), across(5)))
        d.rectangle((edge[0], y, edge[1], y + CARD), fill=RULE if dead else self.colour(i))
        put(self.face(i, 46, dead), 13, y + CARD / 2)
        if dead:
            _cross(d, across(36), y + CARD / 2, FAINT, 10, 3)

        x, first, second = 70, y + 20, y + 43
        room = wide - x - 12
        if tally:
            text = "/".join(map(str, tally))
            d.text((across(wide - 12), first), text, font=_font(16), fill=FAINT, anchor=far)
            room -= d.textlength(text, font=_font(16)) + 10
        name, font = _fit(d, self.cast.short(i), 18, room, True, 15)
        d.text((across(x), first), name, font=font, fill=FAINT if dead else INK, anchor=near)
        if kills:
            d.text((across(wide - 12), second), f"{kills} kill{'s' * (kills > 1)}",
                   font=_font(15, True), fill=FAINT if dead else INK, anchor=far)
        buy = self.story.buys and self.story.buys[i]
        if dead:
            d.text((across(x), second), f"Died {clock(died)}" + (", traded" if traded else ""),
                   font=_font(15), fill=FAINT, anchor=near)
        elif buy:
            _, credits, weapon, armour = buy
            weapon = gun or weapon
            icon = self.icon("weapon", weapon, 78, 20)
            if icon:
                put(icon, x, second)
            elif weapon:
                d.text((across(x), second), weapon, font=_font(14), fill=INK, anchor=near)
            shield = self.icon("armour", armour, 20, 20)
            if shield:
                put(shield, x + 86, second)
            d.text((across(x + 114), second), f"{credits:,} cr", font=_font(14), fill=FAINT,
                   anchor=near)

    def _moments(self, image, d, now, over) -> None:
        x, y = PAD, LIST_TOP
        d.text((x, y), "Key moments", font=_font(15, True), fill=FAINT, anchor="lm")
        font, line, shown, room = _font(15), 20, [], LIST_END - y - 18
        told = [m for m in self.moments if m.t <= now or over]
        for m in reversed(told):                # the newest that fit
            lines = _wrap(d, m.text, font, SIDE - 2 * PAD - 66)
            room -= line * len(lines) + 5
            if room < 0:
                break
            shown.append((m, lines))
        y += 24
        for m, lines in reversed(shown):
            d.text((x, y), clock(m.t), font=_font(15, True), fill=FAINT, anchor="lm")
            if m.text == "Spike down":
                _paste(image, _spike(18), x + 52, y)
            else:
                _mark(d, x + 52, y, m.tone)
            for text in lines:
                d.text((x + 66, y), text, font=font, fill=INK, anchor="lm")
                y += line
            y += 5

    def _feed(self, image, d, done) -> None:
        left, right = SIDE + SIZE + PAD, WIDTH - PAD
        d.text((right, LIST_TOP), "Kill feed", font=_font(15, True), fill=FAINT, anchor="rm")
        rows = [b for b in done if b.kind == "kill"]
        rows = rows[-((LIST_END - LIST_TOP - 14) // FEED_ROW):]
        for k, beat in enumerate(rows):
            self._feed_row(image, d, beat, left, right, LIST_TOP + 26 + k * FEED_ROW,
                           k == len(rows) - 1)

    def _feed_row(self, image, d, beat: Beat, left, right, y, newest) -> None:
        """When, who, with what (and a headshot mark), whom. As in the game's
        own feed the killer's half is their team's colour and so is the victim's."""
        d.text((left, y), clock(beat.t), font=_font(15, True), fill=FAINT, anchor="lm")
        left += 42
        alone = beat.actor is None or beat.actor == beat.victim
        icon = self.icon("weapon", beat.weapon, 52, 16)
        helpers = () if alone else beat.assists[:2]
        word, small = "" if icon or alone or beat.weapon == SPIKE else "ability", _font(12)
        shape = icon.width if icon else d.textlength(word, font=small) if word else 18
        middle = 4 + shape + 28 * beat.headshot + 18 * len(helpers)
        room = right - left - 2 * 34 - middle - 12

        bold = _font(15, True)
        named = ([] if alone else [beat.actor]) + [beat.victim]
        need = {i: d.textlength(self.cast.short(i), font=bold) for i in named}
        # Both shrink alike. When that isn't enough only the longer one is cut.
        scale = max(12 / 15, min(1, room / sum(need.values())))
        want = {i: n * scale for i, n in need.items()}
        names = {i: _fit(d, self.cast.short(i), 15, 1 + min(want[i], max(
            room / len(want), room - sum(want.values()) + want[i])), True, 12) for i in named}

        x = left + 34
        if not alone:
            x += d.textlength(names[beat.actor][0], font=names[beat.actor][1]) + 6
        split = left if alone else x + middle + 6
        strength = .5 if newest else .26
        d.rectangle((left, y - 12, right, y + 12), fill=palette.tint(self.colour(beat.victim), strength))
        if not alone:
            d.rectangle((left, y - 12, split, y + 12), fill=palette.tint(self.colour(beat.actor), strength))
            d.rectangle((left, y - 12, left + 3, y + 12), fill=self.colour(beat.actor))
            face = self.face(beat.actor, 22)
            image.paste(face, (left + 6, y - 11), face)
            text, font = names[beat.actor]
            d.text((left + 34, y), text, font=font, fill=INK, anchor="lm")
        d.rectangle((right - 3, y - 12, right, y + 12), fill=self.colour(beat.victim))
        face = self.face(beat.victim, 22)
        image.paste(face, (right - 28, y - 11), face)
        text, font = names[beat.victim]
        d.text((right - 34, y), text, font=font, fill=INK, anchor="rm")

        for i in helpers:
            face = self.face(i, 16)
            image.paste(face, (int(x), y - 8), face)
            x += 18
        x += 4
        if icon:
            image.paste(icon, (int(x), int(y - icon.height / 2)), icon)
        elif word:
            d.text((x, y), word, font=small, fill=INK, anchor="lm")
        elif beat.weapon == SPIKE:
            _paste(image, _spike(18), x + 9, y)
        else:
            _cross(d, x + 9, y, FAINT, 5, 3)
        if beat.headshot:
            _paste(image, _headshot(), x + shape + 16, y)

    def _result(self, d, close) -> None:
        won = self.story.won
        title = "Round won" if won else "Round lost" if won is False else "Round over"
        wide = max(d.textlength(title, font=_font(24, True)),
                   d.textlength(self.story.ending, font=_font(16))) + 56
        # Away from where it ended.
        last = next((e["at"] for e in reversed(self.events) if "at" in e), None)
        low = not last or self.ground.pixel(self.ground.place(*last))[1] < SIZE / 2
        y = SIZE - 74 if low else 8
        x, y = SIDE + self._middle(close, y, 66), TOP + y
        _framed(d, (x - wide / 2, y, x + wide / 2, y + 66), RULE, 14)
        if won is not None:
            d.rectangle((x - wide / 2, y, x - wide / 2 + 7, y + 66), fill=US if won else THEM)
        d.text((x, y + (23 if self.story.ending else 33)), title, font=_font(24, True), fill=INK, anchor="mm")
        d.text((x, y + 49), self.story.ending, font=_font(16), fill=FAINT, anchor="mm")

    # -- the timeline, laid out like the video player's own bar --------------------

    def _across(self, video):
        return 40 + (WIDTH - 80) * min(max(video, 0) / self.pace.length, 1)

    def _line(self, d) -> None:
        """The line itself, with the time of what matters most and words for what
        happened to the spike, wherever they don't run into each other."""
        d.line((40, TIMELINE, WIDTH - 40, TIMELINE), fill=RULE, width=3)
        said = []
        for beat, at in zip(self.story.beats, self.pace.beats):
            if beat.key:
                said.append((-beat.tags[0].weight, self._across(at), clock(beat.t), FAINT))
            elif beat.kind != "kill":
                said.append((0, self._across(at), "Spike" if beat.kind == "plant" else "Defuse",
                             SPIKE_INK))
        taken: List[float] = []
        for _, x, text, ink in sorted(said, key=lambda one: one[0]):
            if all(abs(x - other) > 46 for other in taken):
                taken.append(x)
                d.text((x, TIMELINE - 19), text, font=_font(14), fill=ink, anchor="mm")

    def _ticks(self, image, d, video) -> None:
        y, here = TIMELINE, self._across(video)
        d.line((40, y, here, y), fill=FAINT, width=5)
        for beat, at in zip(self.story.beats, self.pace.beats):
            x, r = self._across(at), 7 if beat.key else 5
            if beat.kind == "plant":
                _paste(image, _spike(18), x, y)
                continue
            fill = US if beat.good else THEM if beat.good is False else FAINT
            d.ellipse((x - r - 2, y - r - 2, x + r + 2, y + r + 2), fill=GROUND)
            d.ellipse((x - r, y - r, x + r, y + r), fill=fill)
        d.rounded_rectangle((here - 3, y - 13, here + 3, y + 13), 3, fill=INK, outline=GROUND)

    # -- every frame ------------------------------------------------------------

    def _clock(self, image, d, t, n, speed) -> None:
        """Time into the round, how fast it is passing, and below them what
        the game itself was showing."""
        d.text((WIDTH / 2, 38), clock(t), font=_font(32, True), fill=INK, anchor="mm")
        if speed > 1:
            for x in (693, 701):
                d.polygon(((x, 23), (x + 8, 29), (x, 35)), fill=FAINT)
            d.text((701, 46), f"{speed:.0f}x", font=_font(14, True), fill=FAINT, anchor="mm")
        spike = {b.kind: b.t for b in self.story.beats[:n + 1] if b.kind != "kill"}
        now = min(t, self.story.end)
        if spike:
            left, defused = max(0, spike.get("plant", now) + SPIKE_MS - now), "defuse" in spike
            text = "Defused" if defused else f"Spike {math.ceil(left / 1000)}s"
            wide = d.textlength(text, font=_font(14))
            _paste(image, _spike(16, FAINT if defused else SPIKE_INK), WIDTH / 2 - wide / 2 - 8, 64)
            d.text((WIDTH / 2 + 8, 64), text, font=_font(14), fill=FAINT, anchor="mm")
        else:
            text = "Buy phase" if t < 0 else f"In game {clock(max(0, ROUND_MS - now) + 999)}"
            d.text((WIDTH / 2, 64), text, font=_font(14), fill=FAINT, anchor="mm")

    def _kill(self, image, d, beat: Beat, spots, grown: float) -> None:
        """Who got whom: the killer, larger and named in their team's solid
        colour, an arrow in that colour, and the victim greyed out under it."""
        if beat.victim not in spots:
            return
        fell = self.point(spots[beat.victim].at)
        sprite = self.disc(beat.victim, None, 1, False, down=True)
        image.paste(sprite, (round(fell[0]) - HALF, round(fell[1]) - HALF), sprite)
        killer = beat.actor if beat.actor in spots and beat.actor != beat.victim else None
        from_ = self.point(spots[killer].at) if killer is not None else None
        if from_:
            sprite = self.disc(killer, spots[killer].angle, 1, False, big=True)
            image.paste(sprite, (round(from_[0]) - HALF, round(from_[1]) - HALF), sprite)
        _cross(d, *fell, INK, 7, 3)
        if from_:
            self._arrow(image, from_, fell, self.colour(killer), grown)
            self._name(d, from_, killer, "trade" if beat.avenged is not None else "",
                       True, from_[1] <= fell[1])
        lost = any(tag.key == "untraded" for tag in beat.tags)
        self._name(d, fell, beat.victim, "not traded" if lost else "", False,
                   bool(from_) and from_[1] > fell[1])

    def _arrow(self, image, a, b, colour, grown: float) -> None:
        """From one player's edge to the other's. Shoulder to shoulder there is
        only room for its head, between them."""
        from PIL import ImageDraw
        length = math.dist(a, b)
        if length < 1:
            return
        ux, uy = (b[0] - a[0]) / length, (b[1] - a[1]) / length
        start, tip = DISC + 8, length - DISC - 2
        if tip - start < 14:
            start, tip = 0, (length + 14) / 2
        else:
            tip = start + 14 + (tip - start - 14) * grown
        z, pad = 2, 14                      # drawn double size for smooth edges
        left, top = min(a[0], b[0]) - pad, min(a[1], b[1]) - pad
        size = (int(abs(a[0] - b[0]) + 2 * pad), int(abs(a[1] - b[1]) + 2 * pad))
        layer = self.Image.new("RGBA", (size[0] * z, size[1] * z), (*colour, 0))
        d = ImageDraw.Draw(layer)

        def at(along, aside=0.0):
            return ((a[0] + ux * along - uy * aside - left) * z,
                    (a[1] + uy * along + ux * aside - top) * z)
        for edge, fill in ((3, GROUND), (0, colour)):       # a dark edge, then the arrow
            if start:
                d.polygon([at(start - edge, -3 - edge), at(tip - 10, -3 - edge),
                           at(tip - 10, 3 + edge), at(start - edge, 3 + edge)], fill=(*fill, 255))
            d.polygon([at(tip + 1.6 * edge), at(tip - 14 - edge, -9 - 1.6 * edge),
                       at(tip - 14 - edge, 9 + 1.6 * edge)], fill=(*fill, 255))
        layer = layer.resize(size, self.Image.LANCZOS)
        image.paste(layer, (round(left), round(top)), layer)

    def _name(self, d, at, i, note: str, solid: bool, above: bool) -> None:
        """A name tag over or under a player: solid for the killer, an outline
        for the victim."""
        side, small, note = self.view.side, _font(14), f" · {note}" if note else ""
        rest = d.textlength(note, font=small) + 16
        text, font = _fit(d, self.cast.short(i), 15, min(170, side - 8 - rest), True, 13)
        wide = d.textlength(text, font=font)
        full = wide + rest
        away = DISC + (24 if solid else 20)
        x = min(max(at[0] - full / 2, 4), side - 4 - full)
        y = min(max(at[1] + (-away if above else away), 15), side - 15)
        own = self.colour(i)
        frame, fill = (GROUND, own) if solid else (own, GROUND)
        _framed(d, (x, y - 11, x + full, y + 11), frame, 7, 2, fill)
        ink = GROUND if solid else INK
        d.text((x + 8, y), text, font=font, fill=ink, anchor="lm")
        d.text((x + 8 + wide, y), note, font=small, fill=ink, anchor="lm")

    @staticmethod
    def _middle(close, top: float, height: float) -> float:
        """The middle of the map, or of what a magnifier leaves free of it."""
        if not close or close.at[1] >= top + height or close.at[1] + GLASS <= top:
            return SIZE / 2
        return (SIZE + GLASS) / 2 if close.at[0] < SIZE / 2 else (SIZE - GLASS) / 2

    def _players(self, view, ground, t: float, n: int, over: bool, kill, grown: float):
        """``ground`` with everything on it. ``kill`` is the one to mark, if any."""
        from PIL import ImageDraw
        self.view = view
        image = ground.copy()
        d = ImageDraw.Draw(image)
        latest = self.story.beats[n] if n >= 0 else None
        fallen = latest.fallen if latest else frozenset()
        # Not where somebody fell who is back on their feet.
        for i, at in {i: at for died, i, at in self.tracks.deaths
                      if latest and died <= latest.t and i in fallen}.items():
            _cross(d, *self.point(at), self.colour(i), 6, 3)
        defused = any(e["k"] == "defuse" for e in self.events[:n + 1])
        for e in self.events[:n + 1]:
            if e["k"] == "plant" and "at" in e:
                _paste(image, _spike(24, FAINT if defused else SPIKE_INK),
                       *self.point(self.ground.place(*e["at"])))
        stand = latest and not over and min(latest.us, latest.them) == 1
        spots = self.tracks.at(t)
        for i in sorted(spots, key=lambda i: (not self.cast.ours(i), i)):
            if i in fallen or (kill and i == kill.actor):
                continue
            spot = spots[i]
            x, y = self.point(spot.at)
            alone = stand and (latest.us if self.cast.ours(i) else latest.them) == 1
            sprite = self.disc(i, spot.angle, spot.shown, alone)
            image.paste(sprite, (round(x) - HALF, round(y) - HALF), sprite)
        if kill:
            self._kill(image, d, kill, spots, grown)
        return image

    def _magnify(self, stage, close, strength: float, *moment) -> None:
        """The fight, larger, beside it, and a box around where it is."""
        from PIL import ImageDraw
        if self._last_close[0] is not close:
            self._last_close = (close, self.ground.view(*close.view))
        glass = self._players(close.view, self._last_close[1], *moment)
        before = stage.copy() if strength < 1 else None
        d = ImageDraw.Draw(stage)
        left, top, size, _ = close.view
        d.rectangle((left, top, left + size, top + size), outline=INK, width=2)
        x, y = (round(v) for v in close.at)
        d.rectangle((x - 3, y - 3, x + GLASS + 2, y + GLASS + 2), fill=GROUND)
        d.rectangle((x - 2, y - 2, x + GLASS + 1, y + GLASS + 1), fill=INK)
        stage.paste(glass, (x, y))
        if before:
            stage.paste(self.Image.blend(before, stage, strength))

    def _stage(self, t: float, n: int, over: bool, kill, grown: float, close, strength: float):
        """The map, with a magnifier on it when a fight needs one."""
        from PIL import ImageDraw
        inside = kill and close and self.magnifiers.of[n] is close
        stage = self._players(WIDE, self.ground.picture, t, n, over,
                              None if inside else kill, grown)
        if close:
            self._magnify(stage, close, strength, t, n, over, kill if inside else None, grown)
        latest = self.story.beats[n] if n >= 0 else None
        if latest and not over and min(latest.us, latest.them) == 1:
            who = next(i for i in range(len(self.cast.team)) if i not in latest.fallen and (
                self.cast.ours(i) if latest.us == 1 else not self.cast.ours(i)))
            other = max(latest.us, latest.them)
            text = f"1v{other}: {self.cast.who(who, True)}" if other > 1 else "1v1"
            d = ImageDraw.Draw(stage)
            wide, x = d.textlength(text, font=_font(18, True)) + 32, self._middle(close, 6, 32)
            _framed(d, (x - wide / 2, 6, x + wide / 2, 38), RULE, 10)
            d.text((x, 22), text, font=_font(18, True), fill=INK, anchor="mm")
        return stage

    def frame(self, video: float):
        """The picture ``video`` ms into the video."""
        from PIL import ImageDraw
        t, n = self.pace.at(video)
        over = video >= self.pace.result
        # The clock stands still on a kill, so everyone is exactly in place.
        beat = self.story.beats[n] if n >= 0 and not self.pace.speed(video) else None
        kill = beat if beat and beat.kind == "kill" else None
        grown = min(1, (video - self.pace.beats[n]) / GROW_MS) if kill else 1
        close, strength = self.magnifiers.at(video)
        if over or not strength:
            close = None
        image = self._scene(n, over).copy()
        image.paste(self._stage(t, n, over, kill, grown, close, strength), (SIDE, TOP))
        d = ImageDraw.Draw(image)
        if over:
            self._result(d, close)
        self._clock(image, d, t, n, self.pace.speed(video))
        self._ticks(image, d, video)
        return image


def painter_for(replay, story, cast, assets) -> Optional[Painter]:
    if not story.beats:
        return None
    ground = ground_for(replay["map"], assets)
    return Painter(replay, story, cast, ground, assets) if ground else None

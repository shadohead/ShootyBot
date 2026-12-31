"""What is written over a 3D replay, drawn in pieces that ``stage/hud.js`` puts in place.

Faces, the kill feed, the map and the type are ``replay_chart``'s, so a round looks like
the bot's whether it is seen from above or through somebody's eyes. Uses Pillow.
"""

import base64
from io import BytesIO
from typing import Dict, List, Optional

import palette
from palette import FAINT, GROUND, INK, RULE, SPIKE_INK, THEM, US
from replay_chart import Painter, _fit, _font, _paste, _plate, _spike
from replay_ground import SIZE
from round_replay import ROUND_MS, SPIKE_MS

WIDTH, HEIGHT = 1280, 720
FACE, GAP = 38, 6               # the players beside the score
SCORE = (560, 58)
MAP = 212                       # the map in the corner, square
FEED = (384, 26)
PLATE = (300, 58)
GUESSED = "Exact at every kill, a guess in between"


def uri(image) -> str:
    buffer = BytesIO()
    image.save(buffer, "PNG")
    return "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode()


def _see_through(image, strength: float = .86):
    """A finished piece with the world shining through it a little."""
    image = image.convert("RGBA")
    image.putalpha(image.getchannel("A").point(lambda v: int(v * strength)))
    return image


class Pieces:
    def __init__(self, painter: Painter) -> None:
        from PIL import Image, ImageChops, ImageDraw
        self.Image, self.Draw, self.Chops = Image, ImageDraw.Draw, ImageChops
        self.painter, self.story, self.cast = painter, painter.story, painter.cast

    def _blank(self, size, fill=(0, 0, 0, 0)):
        image = self.Image.new("RGBA", size, fill)
        return image, self.Draw(image)

    def letters(self, size: int, text: str) -> Dict[str, str]:
        """Each one by itself, all digits as wide as the widest, so a clock stands still."""
        font, found = _font(size, True), {}
        _, d = self._blank((1, 1))
        digit = max(d.textlength(c, font=font) for c in "0123456789")
        for c in text:
            wide = round(digit if c.isdigit() else d.textlength(c, font=font))
            image, d = self._blank((wide, size + 8))
            d.text((wide / 2 + 1, size / 2 + 5), c, font=font, fill=(*GROUND, 170), anchor="mm")
            d.text((wide / 2, size / 2 + 4), c, font=font, fill=INK, anchor="mm")
            found[c] = uri(image)
        return found

    def score(self, over: bool):
        """The score on either side of the clock, which is left open."""
        us, them = self.story.score
        if over:
            us, them = us + (self.story.won is True), them + (self.story.won is False)
        wide, high = SCORE
        image, d = self._blank(SCORE)
        middle = wide / 2
        d.polygon([(middle - 62, 0), (middle + 62, 0), (middle + 50, high - 8), (middle - 50, high - 8)],
                  fill=(*GROUND, 215))
        for side, points, colour in ((-1, us, US), (1, them, THEM)):
            inner, outer = middle + side * 64, middle + side * 122
            d.polygon([(inner, 0), (outer, 0), (outer, high - 20), (inner - side * 9, high - 8)],
                      fill=(*palette.tint(colour, .55), 235))
            d.text(((inner + outer) / 2 - side * 2, 21), str(points), font=_font(26, True), fill=INK, anchor="mm")
        return image

    def players(self) -> List[dict]:
        """Everybody's face beside the score, ours to the left, and how it looks when
        they are down."""
        found, middle = [], WIDTH / 2
        for team, side in ((self.painter.ours, -1), (self.painter.theirs, 1)):
            for k, i in enumerate(team):
                x = middle + side * (122 + GAP + 4 + k * (FACE + GAP)) - (FACE if side < 0 else 0)
                colour, looks = self.painter.colour(i), []
                for dead in (False, True):
                    image, d = self._blank((FACE, FACE + 4))
                    d.rectangle((0, 0, FACE, FACE), fill=(*(GROUND if dead else palette.tint(colour, .4)), 200))
                    face = self.painter.face(i, FACE - 4, dead)
                    image.alpha_composite(face, (2, 2))
                    d.rectangle((0, FACE, FACE, FACE + 3), fill=RULE if dead else colour)
                    looks.append(uri(image))
                found.append({"i": i, "x": round(x), "y": 0, "face": looks[0], "gone": looks[1],
                              "colour": palette.css(colour)})
        return found

    def rows(self) -> List[Optional[str]]:
        """The kill feed, a piece for every kill."""
        wide, high = FEED
        found = []
        for beat in self.story.beats:
            if beat.kind != "kill":
                found.append(None)
                continue
            image = self.Image.new("RGB", FEED, GROUND)
            # Without the time that starts a row there: the clock is right above.
            self.painter._feed_row(image, self.Draw(image), beat, -42, wide - 1, high // 2, True)
            found.append(uri(_see_through(image, .92)))
        return found

    def map(self) -> dict:
        """The map in the corner, and how a place in the game becomes one on it."""
        ground, scale = self.painter.ground, MAP / SIZE
        image = ground.picture.resize((MAP, MAP), self.Image.LANCZOS)
        image = image.point(lambda v: min(255, int(v * 1.45))).convert("RGBA")      # it is small
        bare = self.Image.new("RGB", ground.picture.size, GROUND)
        floor = self.Chops.difference(ground.picture, bare).convert("L").point(lambda v: 240 if v > 6 else 120)
        image.putalpha(floor.resize((MAP, MAP), self.Image.LANCZOS))
        origin, far = (ground.pixel(ground.place(x, y)) for x, y in ((0, 0), (10_000, 10_000)))
        across, down = ((far[k] - origin[k]) / 10_000 * scale for k in (0, 1))
        return {"image": uri(image), "left": 14, "top": 14, "size": MAP,
                "at": [across, origin[0] * scale, down, origin[1] * scale]}

    def plate(self, i: int):
        """Whose eyes these are."""
        wide, high = PLATE
        image, d = self._blank(PLATE)
        name, font = _fit(d, self.cast.short(i), 22, wide - 84, True, 15)
        agent = self.cast.agent[i]
        long = max(d.textlength(name, font=font), d.textlength(agent, font=_font(15)))
        _plate(d, (0, 0, min(wide - 1, 72 + long + 20), high - 1), (*GROUND, 215), 12)
        d.rectangle((0, 0, 4, high), fill=US)
        image.alpha_composite(self.painter.face(i, 46), (14, 6))
        named = name != agent
        d.text((72, 20 if named else high / 2), name, font=font, fill=INK, anchor="lm")
        if named:
            d.text((72, 43), agent, font=_font(15), fill=FAINT, anchor="lm")
        return image

    def note(self, text: str):
        """Small print."""
        _, d = self._blank((1, 1))
        wide = round(d.textlength(text, font=_font(14))) + 20
        image, d = self._blank((wide, 22), (*GROUND, 150))
        d.text((wide / 2, 11), text, font=_font(14), fill=FAINT, anchor="mm")
        return image

    def result(self):
        won, ending = self.story.won, self.story.ending
        title = "Round won" if won else "Round lost" if won is False else "Round over"
        _, d = self._blank((1, 1))
        wide = round(max(d.textlength(title, font=_font(34, True)), d.textlength(ending, font=_font(19)))) + 84
        high = 96 if ending else 70
        image, d = self._blank((wide, high))
        _plate(d, (0, 0, wide - 1, high - 1), (*GROUND, 235), 16)
        if won is not None:
            d.rectangle((0, 0, 8, high), fill=US if won else THEM)
        d.text((wide / 2, 36), title, font=_font(34, True), fill=INK, anchor="mm")
        d.text((wide / 2, 72), ending, font=_font(19), fill=FAINT, anchor="mm")
        return image

    def spike(self, colour):
        image, _ = self._blank((22, 30))
        _paste(image, _spike(24, colour), 11, 15)
        return image

    def all(self, seen, exact: bool) -> dict:
        """Everything ``hud.js`` needs. ``seen`` is whose eyes are used."""
        rows = self.rows()
        return {
            "score": uri(self.score(False)), "scoreAfter": uri(self.score(True)),
            "players": self.players(), "map": self.map(), "ground": palette.css(GROUND),
            "digits": self.letters(24, "0123456789:"), "clockAt": 24, "feedAt": 58,
            "spike": uri(self.spike(SPIKE_INK)), "spikeOff": uri(self.spike(FAINT)),
            "plates": {str(i): uri(self.plate(i)) for i in sorted(set(seen))},
            "note": None if exact else uri(self.note(GUESSED)), "result": uri(self.result()),
            "roundMs": ROUND_MS, "spikeMs": SPIKE_MS, "end": self.story.end,
            "beats": [{"t": b.t, "kind": b.kind, "fallen": sorted(b.fallen), "row": row}
                      for b, row in zip(self.story.beats, rows)],
        }

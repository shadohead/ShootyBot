"""The reel of a night as one video: its best moments, each behind a title card.

A clip isn't cut out of a round's video but drawn for the reel, from closer up: the
part of the map where it happens, and beside it who is at it, what they do and who
is still standing. The map, the pace and the sounds are the round video's
(``replay_chart``, ``replay_pace``, ``replay_sound``). The sound of the whole reel is
mixed at once, as loud as a round's, so it runs on over a cut and nothing jumps.

The words have the size and the look of the recap's pictures. Blocking and busy:
``replay_worker`` runs it in a process of its own.
"""

from functools import lru_cache
from io import BytesIO
from typing import List, Optional, Sequence, Tuple

import replay_sound
from canvas import Canvas, real, small
from match_card import GOLD, RECAP, hero, scenery
from reel_moments import TITLE_MS, Moment, parts, said
from replay_chart import (DISC, GROW_MS, HEIGHT, INK2, SPIKE_INK, THEM, US, WIDTH, Painter,
                          _font, _paste, _spike)
from replay_ground import BG, SIZE, Ground, ground_for
from replay_magnifier import View
from replay_video import FPS, encode
from round_replay import SPIKE_MS

WIDE, TALL = 1080, 608          # a frame, in the layout of the recap's pictures
LEFT, COLUMN = 36, 440          # its words
FACE, STEP = 70, 82             # of everybody in the round, and from one to the next
ROWS = 416, 506                 # where ours are, and theirs
MAP = HEIGHT                    # px, the square on the right of the frame
SLANT = 40                      # and how much of its top goes to the column
DRAWN = 480                     # px it is drawn in, for larger people
CLOSEST = .38                   # of the map, the least it shows
AROUND = .17                    # of what it shows, free around what happens
FADE_MS = 200                   # from a title card to its clip
END_MS = 1_200                  # the last picture stays while the sound ends

Clips = Sequence[Tuple[dict, Moment]]       # with the replay of their match


def _within(view: View, at) -> bool:
    return all(start <= v <= start + view.size for start, v in zip((view.left, view.top), at))


class CloseUp(Painter):
    """Draws a part of the map by itself, and one player on it, the ``star``, in gold."""

    def __init__(self, replay: dict, moment: Moment, ground: Ground, assets) -> None:
        super().__init__(replay, moment.story, moment.cast, ground, assets)
        self.star = moment.player if moment.named else None
        self._part: Tuple = (None, None)

    def disc(self, i, angle, strength: float, ringed: bool, big: bool = False,
             down: bool = False):
        plain = super().disc(i, angle, strength, ringed and i != self.star, big, down)
        if i != self.star or down:
            return plain
        starred = plain.copy()
        starred.alpha_composite(_ring(plain.width, DISC + 5 * big))
        return starred

    def part(self, view: View, video: float):
        """A square of the map, ``video`` ms into the round's video."""
        if self._part[0] != view:
            self._part = view, self.ground.view(*view)
        t, n = self.pace.at(video)
        beat = self.story.beats[n] if n >= 0 and not self.pace.speed(video) else None
        # A trade or a death that nobody traded is for the review of the round.
        kill = beat._replace(tags=(), avenged=None) if beat and beat.kind == "kill" else None
        fell = kill and self.tracks.at(t).get(kill.victim)
        if fell and not _within(view, self.ground.pixel(fell.at)):
            kill = None                 # its names would stick to the edge
        grown = min(1, (video - self.pace.beats[n]) / GROW_MS) if kill else 1
        return self._players(view, self._part[1], t, n, video >= self.pace.result, kill, grown)


class Clip:
    """One moment. ``frame`` draws it ``ms`` after its title card came up."""

    def __init__(self, replay: dict, moment: Moment, ground: Ground, assets) -> None:
        self.moment, self.painter = moment, CloseUp(replay, moment, ground, assets)
        self.parts = parts(moment, self.painter.pace)
        self.length = TITLE_MS + sum(part.length for part in self.parts)
        self._view = self._around()
        self._words = self._title(replay["map"], assets)
        self._card = _whole(self._words)
        self._last: Tuple = (None, None)
        # The painter's grey ground becomes the look's, and what is bright stays.
        self._ground = [round(v + (to - was) * (1 - v / 255)) if v > was - to else 0
                        for to, was in zip(self._words.look.ground, BG) for v in range(256)]

    def _at(self, ms: float) -> float:
        """The time in the round's own video."""
        ms -= TITLE_MS
        for part in self.parts:
            if ms < part.length:
                return part.start + max(0, ms) * part.rate
            ms -= part.length
        return self.parts[-1].end

    def heard(self) -> List[replay_sound.Cue]:
        """The round's sounds, but none of what the clip hurries through."""
        found, start = [], TITLE_MS
        cues = replay_sound.cues(self.moment.story, self.moment.cast, self.painter.pace)
        for part in self.parts:
            if not part.hurried:
                found += [cue._replace(at=start + (cue.at - part.start) / part.rate)
                          for cue in cues if part.start <= cue.at < part.end]
            start += part.length
        return found

    # -- the map --------------------------------------------------------------

    def _around(self) -> View:
        """As much of the map as the moment needs, and no more."""
        painter, seen = self.painter, []
        for part in self.parts:
            for k in range(9):
                t, _ = painter.pace.at(part.start + (part.end - part.start) * k / 8)
                seen.append((t, (self.moment.player,)))
        for beat in map(self.moment.story.beats.__getitem__, self.moment.beats):
            seen.append((beat.t, (beat.actor, beat.victim)))
        spots = [painter.ground.pixel(there[i].at) for t, who in seen
                 for there in (painter.tracks.at(t),) for i in who if i in there]
        if not spots:
            return View(0, 0, SIZE, DRAWN)
        ways = tuple(zip(*spots))
        spread = max(max(way) - min(way) for way in ways)
        size = min(SIZE, max(spread / (1 - 2 * AROUND), SIZE * CLOSEST))

        def start(way) -> float:
            """On the map, unless what happens would be too near an edge."""
            free = min(AROUND * size, (size - spread) / 2)
            middle = (min(way) + max(way) - size) / 2
            return min(max(min(max(middle, 0), SIZE - size), max(way) + free - size),
                       min(way) - free)
        left, top = map(start, ways)
        return View(left, top, size, DRAWN)

    def _map(self, video: float):
        from PIL import Image
        part = self.painter.part(self._view, video)
        return part.resize((MAP, MAP), Image.BICUBIC).point(self._ground)

    # -- beside it ------------------------------------------------------------

    def _title(self, name: str, assets) -> Canvas:
        """Who and what, over the painting of the map."""
        moment, cast, canvas = self.moment, self.moment.cast, Canvas(WIDE, TALL, RECAP)
        d, look = canvas.d, canvas.look
        scenery(canvas, assets.map_splash(name), TALL)
        headline, line = said(moment)
        look.heading(d, (LEFT, 56), name, 34, look.faint)
        y = 156
        if moment.named:
            hero(canvas, assets.agent_portrait(cast.agent[moment.player]), WIDE - 250, TALL)
            look.heading(d, (LEFT, 112), cast.short(moment.player), 46, GOLD, width=COLUMN)
            y = 204
        look.heading(d, (LEFT, y), headline, 118, width=COLUMN, smallest=40)
        look.heading(d, (LEFT, y + 84), line, 36, strong=False, width=COLUMN)
        return canvas

    def _beside(self, n: int):
        """The title with everybody in the round below it, crossed out when they are down."""
        if self._last[0] == n:
            return self._last[1]
        painter, moment, canvas = self.painter, self.moment, Canvas(WIDE, TALL, RECAP)
        canvas.image.paste(self._words.image)
        d, look = canvas.d, canvas.look
        fallen = moment.story.beats[n].fallen if n >= 0 else frozenset()
        for team, colour, y in ((painter.ours, US, ROWS[0]), (painter.theirs, THEM, ROWS[1])):
            for k, i in enumerate(team):
                x, down = LEFT + k * STEP, i in fallen
                ring = (look.rule if down else
                        GOLD if moment.named and i == moment.player else colour)
                d.ellipse((x - 4, y - 4, x + FACE + 4, y + FACE + 4), fill=ring)
                d.ellipse((x, y, x + FACE, y + FACE), fill=look.ground)
                face = small(painter.face(i, real(FACE), down), FACE)
                canvas.paste(face, (x, y), face)
                if down:
                    near, far = FACE * .27, FACE * .73
                    d.line((x + near, y + near, x + far, y + far), INK2, 7)
                    d.line((x + near, y + far, x + far, y + near), INK2, 7)
        self._last = n, _whole(canvas)
        return self._last[1]

    def _countdown(self, image, t: float, n: int) -> None:
        """The seconds left on it, once it is planted. A defuse stops them and turns it
        grey, as on the map."""
        from PIL import ImageDraw
        story = self.moment.story
        spike = {b.kind: b.t for b in story.beats[:n + 1] if b.kind != "kill"}
        if "plant" in spike:
            left = max(0, spike["plant"] + SPIKE_MS - min(t, story.end)) / 1000
            colour = INK2 if "defuse" in spike else SPIKE_INK
            _paste(image, _spike(50, colour), 60, 420)
            ImageDraw.Draw(image).text((92, 420), f"{left:.1f}", font=_font(46, True),
                                       fill=colour, anchor="lm")

    # -- together -------------------------------------------------------------

    def frame(self, ms: float):
        from PIL import Image
        shown = min(1, (ms - TITLE_MS) / FADE_MS + 1)
        if shown <= 0:
            return self._card
        video = self._at(ms)
        t, n = self.painter.pace.at(video)
        image = self._beside(n).copy()
        self._countdown(image, t, n)
        image.paste(self._map(video), (WIDTH - MAP, 0), _slanted())
        return image if shown == 1 else Image.blend(self._card, image, shown)


def _whole(canvas: Canvas):
    """A canvas as a frame of the video."""
    from PIL import Image
    return canvas.image.resize((WIDTH, HEIGHT), Image.LANCZOS)


@lru_cache(maxsize=1)
def _slanted():
    """The mask of the map, whose left edge leans."""
    from PIL import Image, ImageDraw
    mask = Image.new("L", (MAP * 2, MAP * 2), 255)
    ImageDraw.Draw(mask).polygon([(0, 0), (SLANT * 2, 0), (0, MAP * 2)], fill=0)
    return mask.resize((MAP, MAP), Image.BOX)


@lru_cache(maxsize=None)
def _ring(size: int, inside: int, width: int = 4):
    """A gold ring around a player of that radius, in the middle of a square."""
    from PIL import Image, ImageDraw
    z = 4
    ring = Image.new("RGBA", (size * z, size * z), (*GOLD, 0))
    edge = (size / 2 - inside - width) * z
    ImageDraw.Draw(ring).ellipse((edge, edge, size * z - edge, size * z - edge),
                                 outline=GOLD, width=width * z)
    return ring.resize((size, size), Image.LANCZOS)


def heard(clips: Sequence[Clip]) -> List[replay_sound.Cue]:
    """The sounds of all clips after each other. A clip runs faster than its round, so
    the announcer may have to finish a line before the next one."""
    cues, start, free = [], 0.0, 0.0
    for clip in clips:
        cues += [cue._replace(at=start + cue.at) for cue in clip.heard()]
        start += clip.length
    cues.sort(key=lambda cue: cue.at)
    for k, cue in enumerate(cues):
        if cue.sound in replay_sound.LINES:
            cues[k] = cue._replace(at=max(cue.at, free))
            free = cues[k].at + replay_sound.LINES[cue.sound].length * 1000
    return cues


def render_reel(clips: Clips, assets) -> Optional[BytesIO]:
    """The reel as an MP4, or None when it can't be made."""
    grounds = [ground_for(replay["map"], assets) for replay, _ in clips]
    if not all(grounds):
        return None
    made = [Clip(*clip, ground, assets) for clip, ground in zip(clips, grounds)]
    counts = [round(clip.length * FPS / 1000) for clip in made]
    counts[-1] += round(END_MS * FPS / 1000)

    def sound(path: str, seconds: float) -> None:
        replay_sound.save(path, heard(made), seconds, assets.sound)
    return encode((clip.frame(k * 1000 / FPS) for clip, count in zip(made, counts)
                   for k in range(count)), sum(counts), sound, assets)

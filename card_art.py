"""The game's pictures on a card: how they get there, and what is known about them.

``Art`` collects what one drawing needs before it starts, so that drawing never waits
for the network. An agent's portrait shows them from head to toe, and where in it the
head is has to be looked up (``HEADS``), because everyone stands differently. A new
agent gets a line there, read off the sheet that ``python highlights.py`` draws.
"""

import colorsys
from concurrent.futures import ThreadPoolExecutor
from typing import Callable, Dict, Iterable, List, Optional, Sequence, Tuple

from award_icons import award_icon
from canvas import Look, small
from palette import INK
from replay_chart import _font

AT_ONCE = 8                     # pictures to load at the same time
Colour = Tuple[int, int, int]
NOBODYS: Colour = (90, 110, 130)        # of an agent there is no picture of

# Where the head is in a portrait without its empty edges: the middle of the face from left
# to right, and the top of the hair or the hat, both as a part of the whole. Read off by eye,
# because weapons, flames and raised arms are above and next to it.
HEADS: Dict[str, Tuple[float, float]] = {
    "astra": (.555, .150), "breach": (.470, .005), "brimstone": (.515, .045),
    "chamber": (.430, 0), "clove": (.561, .045), "cypher": (.545, .015),
    "deadlock": (.275, 0), "fade": (.480, .070), "gekko": (.425, .015),
    "harbor": (.575, 0), "hush": (.655, .110), "iso": (.555, .030),
    "jett": (.356, .010), "kay/o": (.485, 0), "killjoy": (.520, .080),
    "miks": (.420, .140), "neon": (.360, .090), "omen": (.504, 0),
    "phoenix": (.460, 0), "raze": (.410, .125), "reyna": (.597, .140),
    "sage": (.435, 0), "skye": (.515, .030), "sova": (.474, 0),
    "tejo": (.475, 0), "veto": (.520, 0), "viper": (.380, 0),
    "vyse": (.500, .015), "waylay": (.375, .060), "yoru": (.500, .005),
}


def head_of(agent: str) -> Tuple[float, float]:
    """Of somebody who isn't in the table yet, the middle of what is usual."""
    return HEADS.get(agent.strip().lower(), (.47, .03))


def without_edges(picture):
    """What is drawn on a picture, without the empty part around it."""
    return picture.crop(picture.getchannel("A").getbbox())


def strongest(picture) -> Colour:
    """The strongest colour of an agent except for their skin's, dark enough to stand
    behind them."""
    found: Dict[int, List[float]] = {}
    data = without_edges(picture).resize((60, 120)).tobytes()
    for r, g, b, alpha in zip(*[iter(data)] * 4):
        hue, strong, bright = colorsys.rgb_to_hsv(r / 255, g / 255, b / 255)
        if alpha < 200 or bright < .24 or strong < .35 or (.02 < hue < .11 and strong < .7):
            continue
        sums = found.setdefault(round(hue * 12) % 12, [0, 0, 0, 0])
        for k, value in enumerate((r, g, b, 1)):
            sums[k] += value * strong * bright
    if not found:
        return NOBODYS
    *sums, weight = max(found.values(), key=lambda sums: sums[3])
    mean = [value / weight for value in sums]
    pure = [value - min(mean) * .6 for value in mean]
    red, green, blue = (round(value * 175 / max(pure)) for value in pure)
    return red, green, blue


class Art:
    """The pictures one drawing needs, collected before it starts.

    ``fetch`` runs on a thread of its own that nobody has to wait for: a
    drawing uses what is here by then, and the rest is saved for next time.
    """

    def __init__(self, map_name: Optional[str] = None, heroes: Sequence[Optional[str]] = (),
                 agents: Sequence[str] = (), awards: Iterable[str] = ()) -> None:
        """The painting of a map, the portraits of ``heroes``, the faces of ``agents`` and
        the icons of ``awards``, which can have a gun on them that isn't saved yet."""
        self._map, self._heroes = map_name, tuple(dict.fromkeys(filter(None, heroes)))
        self._agents, self._awards = tuple(dict.fromkeys(agents)), tuple(dict.fromkeys(awards))
        self.icons: Dict[str, object] = {}
        self.portraits: Dict[str, object] = {}
        self.maps: Dict[str, object] = {}
        self.awards: Dict[str, object] = {}
        self._colours: Dict[str, Colour] = {}

    @property
    def splash(self):
        return self.maps.get(self._map)

    def wanted(self, assets) -> List[Tuple[Dict[str, object], Callable, Sequence[str]]]:
        """What to load, the most important first: where it goes, with what, and which."""
        return [(self.icons, assets.agent_icon, self._agents),
                (self.maps, assets.map_splash, (self._map,) if self._map else ()),
                (self.portraits, assets.agent_portrait, self._heroes),
                (self.awards, award_icon, self._awards)]

    def fetch(self, assets) -> "Art":
        def keep(into, load, name):
            into[name] = load(name)
        with ThreadPoolExecutor(AT_ONCE) as pool:
            loading = [pool.submit(keep, into, load, name)
                       for into, load, names in self.wanted(assets) for name in names]
        for one in loading:
            one.result()
        return self

    def colour(self, agent: str) -> Colour:
        """An agent's own colour, from whichever picture of them there is."""
        if agent not in self._colours:
            picture = self.portraits.get(agent) or self.icons.get(agent)
            self._colours[agent] = strongest(picture) if picture else NOBODYS
        return self._colours[agent]


def face(art: Art, agent: str, size: int, look: Look = Look()):
    """An agent's face in the shape the ``look`` gives it, or their initial when the art
    is missing."""
    from PIL import Image, ImageDraw
    big = size * 3
    image = Image.new("RGBA", (big, big), (*look.behind(art, agent), 255))
    icon = art.icons.get(agent)
    if icon is None:
        ImageDraw.Draw(image).text((big / 2, big / 2), agent[:1], font=_font(big // 2, True),
                                   fill=INK, anchor="mm")
    else:
        image.alpha_composite(icon.resize((big, big), Image.LANCZOS))
    shape = Image.new("L", (big, big), 0)
    look.frame(ImageDraw.Draw(shape), big)
    image.putalpha(shape)
    return small(image, size)

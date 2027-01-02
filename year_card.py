"""The pictures of a year: what the people of a server did in it together, and what one
of them did.

The squad's (``render_squad``) are a cover with everybody and every day they played, their
maps, who was with whom, the records, a moment of everyone's, what nobody asked for, and a tile
for each player with two titles. A player's own (``render_player``) are the numbers with their agents, what else
there is to tell, and what nobody asked for.

They look like a match recap's, and like those none is taller than what Discord shows as wide
as it can. Everything is handed in, pictures included, so drawing never waits for the network.
Blocking all the same: run it on a worker thread.
"""

from calendar import month_abbr
from datetime import date, timedelta
from typing import Iterable, List, Mapping, Optional, Sequence, Tuple

from award_icons import award_icon
from canvas import Canvas, Look, real, small
from card_art import head_of, without_edges
from highlights import PINK, QUIET, SLASH, TOP, _ramp, heading, in_lines
from match_card import SMALL, TALLEST, WIDTH, Panel, _saved, hero, scenery
from player_card import Gallery
from palette import GOLD, THEM, US
from replay_chart import _fit, _font
from year import Fact, Fun, Person, Squad, Title, Year

MARGIN = Look.margin
INNER = WIDTH - 2 * MARGIN
GAP = 8                             # between two tiles
FOOT = 16                           # below the last one
TILE, ICON = 132, 54                # how tall a tile with words is, and the drawing on it
ART, FADE = 146, 40                 # of its left for what it is about, and how that ends
SHOWN = 8                           # tiles on a picture, two in a row
PICTURES = 10                       # the most in one message
UNDER_BILL = 6                      # ...and below what was spent
RACK = 3                            # guns above each other
LINEUP, CROWD = 366, 7              # the top of the cover, and how many fit on it
MAP = 178                           # how tall the tile of a map is
DUO, TIE, EACH = 256, 140, 92       # the closest two, a tile with two others, and one of those
HERO, AGENT, AGENTS = 316, 156, 4   # the top of a player's year, and a tile with an agent
Names = Mapping[int, str]
Place = Tuple[int, int, int]        # x, y and width of a tile
Size = Tuple[int, int]


# ---------------------------------------------------------------------------
# Pictures in pictures
# ---------------------------------------------------------------------------

def _body(art: Gallery, agent: str, tall: float, mirrored: bool = False):
    """An agent from head to toe, ``tall`` in pixels, with where the middle and the top of
    the head are. Their face does when the portrait is missing, or else nothing."""
    from PIL import Image, ImageOps
    body, (middle, crown) = art.portraits.get(agent), head_of(agent)
    if body:
        body = without_edges(body)
    else:
        body, tall, middle, crown = art.icons.get(agent), tall * .25, .5, 0
        if body is None:
            return None
    body = body.resize((round(body.width * tall / body.height), round(tall)), Image.LANCZOS)
    if mirrored:
        body, middle = ImageOps.mirror(body), 1 - middle
    return body, round(middle * body.width), round(crown * body.height)


def _agent(art: Gallery, agent: str, size: Size, middle: float, zoom: float = 2.7,
           mirrored: bool = False):
    """An agent on their own colour, as many times taller than what is shown as ``zoom``
    says. ``middle`` is where the head is, from left to right."""
    from PIL import Image
    wide, tall = real(size)
    picture = Image.new("RGB", (wide, tall), Look.tint(art.colour(agent), .9))
    found = _body(art, agent, tall * zoom, mirrored)
    if found:
        body, across, crown = found
        layer = Image.new("RGBA", (wide, tall), (0, 0, 0, 0))
        layer.paste(body, (round(middle * wide) - across, round(.07 * tall) - crown))
        picture.paste(layer, (0, 0), layer)
    return small(picture, size)


def _painting(art: Gallery, name: str, size: Size):
    """The middle of a map's painting."""
    from PIL import Image, ImageOps
    splash = art.maps.get(name)
    if splash is None:
        return small(Image.new("RGB", real(size), Look.rule), size)
    return small(ImageOps.fit(splash.convert("RGB"), real(size), Image.LANCZOS), size)


def _gun(art: Gallery, name: str, size: Size):
    from PIL import Image, ImageOps
    picture, gun = Image.new("RGB", real(size), Look.rule), art.guns.get(name)
    if gun:
        gun = ImageOps.contain(without_edges(gun), real((ART - 24, TILE - 24)), Image.LANCZOS)
        picture.paste(gun, ((real(ART) - gun.width) // 2, (real(TILE) - gun.height) // 2), gun)
    return small(picture, size)


def _shaded(picture, colour, *stops: Tuple[float, float], down: bool = False):
    """A picture with a colour over it, which goes from one (place, strength) to the next.
    Places are parts of the whole, from left to right or ``down``."""
    large = picture.large.copy()
    long = large.size[down]
    large.paste(colour, (0, 0, *large.size),
                _ramp(large.size, [(at * long, much) for at, much in stops], down))
    return small(large, picture.size)


def _icon(canvas: Canvas, art: Gallery, key: str, x: int, y: int, size: int = ICON) -> None:
    icon = small(art.awards.get(key) or award_icon(key), size)
    canvas.paste(icon, (x, y), icon)


# ---------------------------------------------------------------------------
# Tiles
# ---------------------------------------------------------------------------

def _in_rows(count: int, most: int) -> List[int]:
    """How many go in each row when no row has much less than another."""
    rows = -(-count // most)
    return [count // rows + (k < count % rows) for k in range(rows)]


def _places(count: int, most: int, tall: int, top: int = TOP) -> List[Place]:
    """Where to put tiles that fill every row."""
    places = []
    for row, across in enumerate(_in_rows(count, most)):
        wide = (INNER - GAP * (across - 1)) / across
        places += [(round(MARGIN + k * (wide + GAP)), top + row * (tall + GAP), round(wide))
                   for k in range(across)]
    return places


def _page(title: str, places: Sequence[Place], tall: int) -> Canvas:
    """An empty picture with a heading, for tiles that are so ``tall``."""
    canvas = Canvas(WIDTH, places[-1][1] + tall + FOOT)
    heading(canvas, title)
    return canvas


def _left(canvas: Canvas, x: int, y: int, picture, name: str = "") -> None:
    """What a tile is about, on its left: it fades into the tile, and is dark behind a name."""
    d, look = canvas.d, canvas.look
    lines, font = in_lines(d, name) if name else ([], None)
    if lines:
        first = 1 - (12 + 28 * len(lines)) / TILE           # the top of the name
        picture = _shaded(picture, look.ground, (0, 0), (first - .3, 0), (first, .8), (1, .95), down=True)
    canvas.paste(_shaded(picture, look.card, (0, 0), ((ART - 40) / (ART + FADE), 0), (1, 1)), (x, y))
    for k, line in enumerate(reversed(lines)):
        d.text((x + 8, y + TILE - 19 - 28 * k), line, font=font, fill=look.ink, anchor="lm")


def _about(fact: Fact, art: Gallery):
    size = ART + FADE, TILE
    if fact.agent:
        return _agent(art, fact.agent, size, ART / 2 / size[0])
    return _gun(art, fact.gun, size) if fact.gun else _painting(art, fact.map, size)


def _whose(fact: Fact, names: Names) -> str:
    """The name on the portrait of a fact about one player."""
    return names[fact.users[0]] if fact.agent and fact.users else ""


def _text(fact: Fact, names: Names) -> str:
    return fact.text.format(*(names[user] for user in fact.users))


def _fact(canvas: Canvas, place: Place, fact: Fact, art: Gallery, names: Names) -> None:
    """One thing to tell: how much of what, and whose it was or where."""
    (x, y, wide), d, look = place, canvas.d, canvas.look
    look.box(d, (x, y, x + wide, y + TILE), look.card, "tile")
    _left(canvas, x, y, _about(fact, art), _whose(fact, names))
    left, room = x + ART + 8, wide - ART - 28
    _icon(canvas, art, fact.key, x + wide - 16 - ICON, y + 14)
    look.heading(d, (left, y + 30), fact.title, 28, PINK if fact.tease else GOLD, width=room - ICON - 8)
    look.heading(d, (left, y + 70), fact.value, 42, width=room - ICON)
    words, font = _fit(d, _text(fact, names), SMALL, room, False, SMALL - 2)
    d.text((left, y + 110), words, font=font, fill=QUIET, anchor="lm")


def _facts(title: str, facts: Sequence[Fact], art: Gallery, names: Names, top: int = TOP) -> Canvas:
    places = _places(len(facts), 2, TILE, top)
    canvas = _page(title, places, TILE)
    for place, fact in zip(places, facts):
        _fact(canvas, place, fact, art, names)
    return canvas


def _shown(facts: Sequence[Fact], most: int = SHOWN) -> Sequence[Fact]:
    """The first ones, as many as fill their rows."""
    return facts[:min(most, len(facts) // 2 * 2 or 1)]


def _numbers(canvas: Canvas, y: int, numbers: Sequence[Tuple[str, str]]) -> None:
    """Large ones next to each other, each over what it counts."""
    d, look, wide = canvas.d, canvas.look, INNER / len(numbers)
    size = next((size for size in range(54, 30, -2) if all(
        look.wide(d, number, size) <= wide - 36 for number, _ in numbers)), 30)
    for k, (number, words) in enumerate(numbers):
        look.heading(d, (MARGIN + k * wide, y), number, size)
        d.text((MARGIN + k * wide, y + 44), words, font=_font(28), fill=look.faint, anchor="lm")


# ---------------------------------------------------------------------------
# What nobody asked for
# ---------------------------------------------------------------------------

NOBODY, BOUGHT = "Nobody asked, but", "Vandal"


def _trivia(fun: Optional[Fun]) -> Sequence[Fact]:
    return _shown(fun.facts, UNDER_BILL) if fun else ()


def _bill(fun: Fun, spent: str) -> Tuple[str, str, str]:
    """All the credits, as something to picture. ``spent`` says by whom."""
    return spent if fun.whole else f"{spent} at least", f"{fun.spent:,}", f"That's {fun.vandals:,} {BOUGHT}s"


def _rack(art: Gallery, size: Size):
    """More guns than anybody needs, row over row."""
    from PIL import Image, ImageOps
    wide, tall = real(size)
    rack, gun, row = Image.new("RGB", (wide, tall), Look.card), art.guns.get(BOUGHT), tall / RACK
    if gun:
        gun = without_edges(gun)
        gun = ImageOps.contain(gun, (wide, round(row * .78)), Image.LANCZOS)
        step = gun.width * 1.08
        for k in range(RACK):
            for n in range(-1, int(wide / step) + 1):
                rack.paste(gun, (round((n + k / 2) * step), round(k * row + (row - gun.height) / 2)), gun)
    return small(rack, size)


def _nobody_asked(fun: Fun, spent: str, art: Gallery, names: Names) -> Canvas:
    canvas = _facts(NOBODY, _trivia(fun), art, names, TOP + TILE + GAP)
    d, look, left = canvas.d, canvas.look, MARGIN + 20
    canvas.cut_out(_shaded(_rack(art, (INNER, TILE)), look.card, (0, 1), (.5, 1), (1, .1)), (MARGIN, TOP))
    title, credits, vandals = _bill(fun, spent)
    look.heading(d, (left, TOP + 24), title, 28, GOLD)
    wide = look.heading(d, (left, TOP + 87), credits, 58, anchor="ls")
    look.heading(d, (left + wide + 14, TOP + 87), "credits", 34, anchor="ls")
    look.heading(d, (left, TOP + 110), vandals, 28, strong=False)
    return canvas


def _nobody_asked_in_words(fun: Fun, spent: str, names: Names) -> str:
    title, credits, vandals = _bill(fun, spent)
    return _listed(NOBODY, [f"{title} {credits} credits. {vandals}.",
                            *(_told(fact, names) for fact in _trivia(fun))])


# ---------------------------------------------------------------------------
# The squad
# ---------------------------------------------------------------------------

def _lineup(canvas: Canvas, year: str, agents: Sequence[str], art: Gallery) -> None:
    """Everybody's agent in front of the year, whoever was there most in the middle."""
    from PIL import Image
    look, size = canvas.look, (canvas.image.width, real(LINEUP))
    look.heading(canvas.d, (WIDTH / 2, 132), year, 290, SLASH, anchor="mm")
    step, middle = INNER / max(len(agents), 4), (len(agents) - 1) / 2
    slots = sorted(range(len(agents)), key=lambda slot: abs(slot - middle))
    for back, (slot, agent) in reversed(list(enumerate(zip(slots, agents)))):
        found = _body(art, agent, real(LINEUP) * 1.5)
        if found:
            body, across, crown = found
            layer = Image.new("RGBA", size, (0, 0, 0, 0))
            # The further from the middle, the further back and down.
            layer.paste(body, (real(WIDTH / 2 + (slot - middle) * step) - across,
                               real(84 + 13 * ((back + 1) // 2)) - crown))
            canvas.image.paste(layer, (0, 0), layer)
    canvas.image.paste(look.ground, (0, 0, *size),
                       _ramp(size, ((0, 0), (.6 * size[1], 0), (size[1], 1)), True))


def _calendar(canvas: Canvas, top: int, year: int, days: Mapping[date, int]) -> None:
    """Every day of the year, a column for each week, with those they played lit up."""
    d, look = canvas.d, canvas.look
    first, last = date(year, 1, 1), date(year, 12, 31)
    monday = first - timedelta(days=first.weekday())
    step = INNER / ((last - monday).days // 7 + 1)
    for month in range(1, 13):
        week = (date(year, month, 1) - monday).days / 7
        d.text((MARGIN + step * week, top), month_abbr[month], font=_font(SMALL), fill=look.faint,
               anchor="lm")
    for day in (first + timedelta(days=k) for k in range((last - first).days + 1)):
        x, y = MARGIN + (day - monday).days // 7 * step, top + 20 + day.weekday() * step
        colour = look.tint(GOLD, min(1, .45 + .2 * days[day])) if days.get(day) else look.empty
        look.box(d, (x, y, x + step - 3, y + step - 3), colour, "bar")


def _totals(squad: Squad) -> List[Tuple[str, str]]:
    return [(f"{squad.nights:,}", "nights"), (f"{squad.matches:,}", "matches"),
            (f"{squad.rounds:,}", "rounds"), (f"{squad.kills:,}", "kills")]


def _cover(year: Year, art: Gallery) -> Canvas:
    canvas = Canvas(WIDTH, TALLEST)
    _lineup(canvas, str(year.number), [year.people[user].agent for user in year.squad.members[:CROWD]], art)
    _numbers(canvas, LINEUP + 8, _totals(year.squad))
    _calendar(canvas, LINEUP + 94, year.number, year.squad.days)
    return canvas


def _maps(squad: Squad, art: Gallery) -> Canvas:
    """Every map with how it went there, the best first."""
    places = _places(len(squad.maps), 4 if len(squad.maps) > 6 else 3, MAP)
    canvas = _page(MAPS, places, MAP)
    d, look = canvas.d, canvas.look
    for (x, y, wide), one in zip(places, squad.maps):
        canvas.cut_out(_shaded(_painting(art, one.name, (wide, MAP)), look.ground, (0, .1), (.35, .2),
                               (1, .92), down=True), (x, y))
        look.heading(d, (x + 14, y + 112), one.name, 28, width=wide - 28)
        left = x + 14
        for words, colour in ((str(one.record.won), US), ("-", look.faint), (str(one.record.lost), THEM)):
            left += look.heading(d, (left, y + 150), words, 40, colour) + 10
    return canvas


def _closest(canvas: Canvas, year: Year, art: Gallery, names: Names) -> None:
    """The two who were together most, facing each other."""
    d, look, half = canvas.d, canvas.look, INNER // 2
    band = Canvas(INNER, DUO, look)
    for k, user in enumerate(year.squad.closest.users):
        picture = _agent(art, year.people[user].agent, (half, DUO), (.3, .7)[k], 2.3, mirrored=k == 1)
        picture = _shaded(picture, look.ground, (0, 0), (.55, 0), (1, .9), down=True)
        fade = ((0, 1), (.55, 0), (1, 0)) if k else ((0, 0), (.45, 0), (1, 1))
        band.paste(_shaded(picture, look.card, *fade), (k * half, 0))
    canvas.cut_out(small(band.image, (INNER, DUO)), (MARGIN, TOP))
    look.heading(d, (WIDTH / 2, TOP + 92), f"{year.squad.closest.matches:,}", 110, anchor="mm")
    look.heading(d, (WIDTH / 2, TOP + 166), "matches together", 32, GOLD, anchor="mm")
    for user, x, anchor in zip(year.squad.closest.users, (MARGIN + 18, WIDTH - MARGIN - 30), ("lm", "rm")):
        look.heading(d, (x, TOP + DUO - 32), names[user], 36, anchor=anchor, width=440)


def _tie(canvas: Canvas, place: Place, fact: Fact, year: Year, art: Gallery, names: Names) -> None:
    """What there is to say of two players, next to both of them."""
    (x, y, wide), d, look = place, canvas.d, canvas.look
    look.box(d, (x, y, x + wide, y + TIE), look.card, "tile")
    for k, user in enumerate(fact.users):
        canvas.paste(_agent(art, year.people[user].agent, (EACH, TIE), .5, 2.5), (x + k * (EACH + 2), y))
    left = x + 2 * EACH + 20
    room = x + wide - 14 - left
    # Two long names go below each other.
    lines = [_text(fact, names)]
    if d.textlength(lines[0], font=_font(SMALL)) > room:
        lines = [part.format(*(names[user] for user in fact.users)) for part in fact.text.rsplit(" ", 1)]
    title, value, text = (y + 30, y + 72, y + 112) if len(lines) == 1 else (y + 21, y + 57, y + 94)
    look.heading(d, (left, title), fact.title, 28, PINK if fact.tease else GOLD, width=room)
    look.heading(d, (left, value), fact.value, 40, width=room)
    for k, line in enumerate(lines):
        words, font = _fit(d, line, SMALL, room, False, SMALL - 2)
        d.text((left, text + 28 * k), words, font=font, fill=QUIET, anchor="lm")


def _duos(year: Year, art: Gallery, names: Names) -> Canvas:
    ties = year.squad.pairs
    places = _places(len(ties), 2, TIE, TOP + DUO + GAP) if ties else [(MARGIN, TOP, INNER)]
    canvas = _page(DUOS, places, TIE if ties else DUO)
    _closest(canvas, year, art, names)
    for place, fact in zip(places, ties):
        _tie(canvas, place, fact, year, art, names)
    return canvas


def _titled(canvas: Canvas, place: Place, titles: Sequence[Title], art: Gallery) -> None:
    """A player's titles below each other, or next to each other on a tile as wide as two."""
    (x, y, wide), d, look = place, canvas.d, canvas.look
    x, wide = x + ART + 4, wide - ART - 16
    across, down = (wide // 2, 0) if wide > INNER // 2 else (0, 61)
    for k, title in enumerate(titles):
        left, top = x + k * across, y + (9 if down else (TILE - ICON) // 2) + k * down
        _icon(canvas, art, title.key, left, top)
        left, room = left + ICON + 10, (across or wide) - ICON - 10
        look.heading(d, (left, top + 14), title.title, 28, PINK if title.tease else look.ink, width=room,
                     smallest=24)
        words, font = _fit(d, title.text, SMALL, room, False, SMALL - 3)
        d.text((left, top + 43), words, font=font, fill=QUIET, anchor="lm")


def _people(year: Year, users: Sequence[int], art: Gallery, names: Names) -> Canvas:
    """A tile for each player with their main agent and two titles."""
    places = _places(len(users), 2, TILE)
    canvas = _page(PEOPLE, places, TILE)
    for place, user in zip(places, users):
        (x, y, wide), person = place, year.people[user]
        canvas.look.box(canvas.d, (x, y, x + wide, y + TILE), canvas.look.card, "tile")
        _left(canvas, x, y, _agent(art, person.agent, (ART + FADE, TILE), ART / 2 / (ART + FADE)),
              names[user])
        _titled(canvas, place, person.titles, art)
    return canvas


MAPS, DUOS, RECORDS = "Maps, from best to worst", "Duos", "Records"
MOMENTS, PEOPLE = "Moments of the year", "The squad"


def _split(tiles: Sequence) -> List[Sequence]:
    """What shares a picture, with about as many on each."""
    ends, start = [], 0
    for count in _in_rows(len(tiles), SHOWN):
        ends.append(tiles[start:start + count])
        start += count
    return ends


def _together(squad: Squad) -> List[Sequence[int]]:
    return _split(squad.members)


def _moments(squad: Squad) -> List[Sequence[Fact]]:
    """Those on each picture, of which there are as many as still fit into the message."""
    others = 4 + bool(squad.fun) + len(_together(squad))
    return _split(squad.moments[:SHOWN * max(0, PICTURES - others)])


def render_squad(year: Year, names: Names, art: Gallery) -> List[Panel]:
    squad = year.squad
    return _panels([_cover(year, art), _maps(squad, art), _duos(year, art, names),
                    _facts(RECORDS, _shown(squad.records), art, names),
                    *(_facts(MOMENTS, some, art, names) for some in _moments(squad)),
                    *([_nobody_asked(squad.fun, "We spent", art, names)] if squad.fun else []),
                    *(_people(year, users, art, names) for users in _together(squad))])


def squad_in_words(year: Year, names: Names) -> List[str]:
    """What is on each of the pictures."""
    squad = year.squad
    one, other = squad.closest.users
    return [f"{year.number}: " + ", ".join(map(" ".join, _totals(squad))),
            _listed(MAPS, (f"{one.name}: {one.record}" for one in squad.maps)),
            _listed(DUOS, [f"{names[one]} and {names[other]}: {squad.closest.matches} matches together",
                           *(_told(fact, names) for fact in squad.pairs)]),
            _listed(RECORDS, (_told(fact, names) for fact in _shown(squad.records))),
            *(_listed(MOMENTS, (_told(fact, names) for fact in some)) for some in _moments(squad)),
            *([_nobody_asked_in_words(squad.fun, "We spent", names)] if squad.fun else []),
            *(_listed(PEOPLE, (f"{names[user]}: {_earned(year.people[user].titles)}" for user in users))
              for users in _together(squad))]


def squad_art(year: Year) -> Gallery:
    squad = year.squad
    shown = [*_shown(squad.records), *(fact for some in _moments(squad) for fact in some), *_trivia(squad.fun)]
    people = [year.people[user] for user in squad.members]
    agents = [*(person.agent for person in people), *(fact.agent for fact in shown)]
    return _art(agents, shown, [one.name for one in squad.maps],
                [title.key for person in people for title in person.titles])


# ---------------------------------------------------------------------------
# One player
# ---------------------------------------------------------------------------

STORIES = "What a year"


def _counted(person: Person) -> List[Tuple[str, str]]:
    return [(f"{person.matches:,}", "matches"), (str(person.record), "won and lost"),
            (f"{person.rounds:,}", "rounds"), (f"{person.kills:,}", "kills")]


def _front(year: int, person: Person, name: str, art: Gallery) -> Canvas:
    """A player's agent in front of the map they had most, with their titles, their numbers
    and all of their agents."""
    canvas = Canvas(WIDTH, TALLEST)
    d, look = canvas.d, canvas.look
    scenery(canvas, art.maps.get(person.maps[0].name) if person.maps else None, HERO)
    hero(canvas, art.portraits.get(person.agent), WIDTH - 200, HERO)
    look.heading(d, (MARGIN, 46), str(year), 44, SLASH)
    look.heading(d, (MARGIN, 104), name, 64, width=640)
    for k, title in enumerate(person.titles):
        left, top = MARGIN + 78, 154 + k * 76
        _icon(canvas, art, title.key, MARGIN, top, 64)
        look.heading(d, (left, top + 17), title.title, 32, PINK if title.tease else look.ink, width=560)
        d.text((left, top + 50), title.text, font=_font(28), fill=QUIET, anchor="lm")
    _numbers(canvas, HERO + 42, _counted(person))
    agents = person.agents[:AGENTS]
    for (x, y, wide), one in zip(_places(len(agents), AGENTS, AGENT, TALLEST - FOOT - AGENT), agents):
        canvas.cut_out(_shaded(_agent(art, one.name, (wide, AGENT), 1 - 60 / wide, 2.5), look.ground,
                               (0, .8), (.4, .6), (.72, 0), (1, 0)), (x, y))
        look.heading(d, (x + 14, y + 34), one.name, 28, width=150)
        look.heading(d, (x + 14, y + 80), f"{one.games:,}", 48)
        d.text((x + 14, y + 122), "matches" if one.games > 1 else "match", font=_font(SMALL),
               fill=look.ink, anchor="lm")
    return canvas


def render_player(year: int, person: Person, names: Names, art: Gallery) -> List[Panel]:
    return _panels([_front(year, person, names[person.user], art),
                    _facts(STORIES, _shown(person.facts), art, names),
                    *([_nobody_asked(person.fun, "Spent", art, names)] if person.fun else [])])


def player_in_words(year: int, person: Person, names: Names) -> List[str]:
    return ["\n".join([f"{year}: {names[person.user]}", _earned(person.titles),
                       ", ".join(map(" ".join, _counted(person))),
                       ", ".join(f"{one.name} {one.games}" for one in person.agents[:AGENTS])]),
            _listed(STORIES, (_told(fact, names) for fact in _shown(person.facts))),
            *([_nobody_asked_in_words(person.fun, "Spent", names)] if person.fun else [])]


def player_art(person: Person) -> Gallery:
    shown = [*_shown(person.facts), *_trivia(person.fun)]
    return _art([person.agent, *(one.name for one in person.agents[:AGENTS]), *(f.agent for f in shown)],
                shown, [one.name for one in person.maps[:1]], [title.key for title in person.titles])


# ---------------------------------------------------------------------------
# Both
# ---------------------------------------------------------------------------

def _panels(pages: Iterable[Canvas]) -> List[Panel]:
    return [Panel(_saved(page.image), range(k, k + 1)) for k, page in enumerate(pages)]


def _art(agents: Iterable[str], facts: Sequence[Fact], maps: Iterable[str], keys: Iterable[str]) -> Gallery:
    agents = [agent for agent in agents if agent]
    return Gallery(heroes=agents, agents=agents, guns=[BOUGHT, *(f.gun for f in facts if f.gun)],
                   maps=[*maps, *(f.map for f in facts if f.map)], awards=[*keys, *(f.key for f in facts)])


def _listed(title: str, lines: Iterable[str]) -> str:
    return "\n".join([title, *lines])


def _earned(titles: Sequence[Title]) -> str:
    return ". ".join(f"{one.title}, {one.text}" for one in titles)


def _told(fact: Fact, names: Names) -> str:
    return f"{fact.title}: " + ", ".join(filter(None, (_whose(fact, names), fact.value, _text(fact, names))))

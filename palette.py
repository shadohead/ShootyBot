"""The colours of every picture and video, and nothing else.

They are the game's own: dark blue, with an off-white to write in. ``canvas.Look`` is
what the cards are drawn with, and the charts and the round videos take theirs from here
too, so nothing the bot posts looks like another bot's.
"""

GROUND = (15, 25, 35)
CARD = (38, 53, 68)             # what a row stands on
EMPTY = (21, 31, 42)            # a place with nothing in it
RULE = (70, 86, 100)            # lines, and the frame around a face
INK, FAINT = (236, 232, 225), (178, 184, 186)

US, THEM = (57, 135, 229), (230, 103, 103)
GOLD, SPIKE_INK = (250, 199, 72), (250, 178, 25)
GOOD, BAD = (12, 176, 40), (235, 98, 99)
WORK = (236, 131, 60)           # something a player could do better
OTHER = (112, 128, 143)         # a bar next to the one a picture is about


def tint(colour, strength: float, on=GROUND):
    """A colour as a background, dark enough for ``INK`` up to a ``strength`` of about .7.
    ``GROUND`` is the one to write in on all of it."""
    return tuple(round(c * strength + g * (1 - strength)) for c, g in zip(colour, on))


def lighter(colour):
    """A team's colour for words on a card, where its own is too dark to read."""
    return tint(colour, .75, INK)


def css(colour) -> str:
    """For matplotlib."""
    return "#%02x%02x%02x" % colour

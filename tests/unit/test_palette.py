"""The colours of everything the bot posts."""

import re
from pathlib import Path

import pytest

import palette
from palette import BAD, CARD, EMPTY, FAINT, GOLD, GOOD, GROUND, INK, THEM, US, lighter, tint

READABLE = 4.5                  # what WCAG asks of small words


def contrast(one, other):
    def light(colour):
        r, g, b = (c / 3294.6 if c <= 10 else ((c / 255 + .055) / 1.055) ** 2.4 for c in colour)
        return .2126 * r + .7152 * g + .0722 * b
    dark, bright = sorted((light(one), light(other)))
    return (bright + .05) / (dark + .05)


@pytest.mark.parametrize("words, on", [
    *((words, on) for words in (INK, FAINT, GOLD) for on in (GROUND, EMPTY, CARD)),
    *((lighter(colour), CARD) for colour in (US, THEM, GOOD, BAD)),
    *((colour, GROUND) for colour in (US, THEM, GOOD, BAD)),
    *((GROUND, colour) for colour in (US, THEM, GOOD, BAD, GOLD)),
    (INK, tint(US, .7)), (INK, tint(THEM, .65))])
def test_words_can_be_read(words, on):
    assert contrast(words, on) >= READABLE


def test_a_colour_is_written_down_once():
    """Every picture takes them from the palette, so all of them can change together."""
    ours = [value for name, value in vars(palette).items() if name.isupper()]
    files = list(Path(palette.__file__).parent.glob("*.py"))
    assert len(files) > 60
    for file in files:
        code = file.read_text(encoding="utf-8")
        for colour in ours if file.name != "palette.py" else ():
            assert "(%d, %d, %d)" % colour not in code and palette.css(colour) not in code, file.name
        if file.name != "trend_chart.py":           # the modes have hues of their own
            assert not re.search(r"""['"]#[0-9a-fA-F]{6}['"]""", code), file.name

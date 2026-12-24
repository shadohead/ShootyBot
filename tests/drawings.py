"""Reading the words off a picture while it is drawn."""

from typing import NamedTuple, Tuple

from PIL import ImageDraw

from canvas import SCALE, real
from match_card import WIDTH


class Written(NamedTuple):
    picture: object
    words: str
    box: Tuple[float, ...]      # the room it takes, in the numbers of the layout
    size: float                 # of its letters


def written(monkeypatch, draw):
    """Every text a drawing puts on its pictures."""
    seen, original = [], ImageDraw.ImageDraw.text

    def text(self, xy, words, *args, **kwargs):
        if self.im.size[0] == real(WIDTH):
            box = self.textbbox(xy, words, font=kwargs["font"], anchor=kwargs.get("anchor"))
            assert box[3] <= self.im.size[1], f"{words!r} is below the picture"
            seen.append(Written(self.im, words, tuple(side / SCALE for side in box),
                                kwargs["font"].size / SCALE))
        return original(self, xy, words, *args, **kwargs)
    monkeypatch.setattr(ImageDraw.ImageDraw, "text", text)
    draw()
    monkeypatch.undo()
    return seen


def words_of(monkeypatch, draw):
    """Every text with the box it takes."""
    return [(text.words, text.box) for text in written(monkeypatch, draw)]


def check_words(monkeypatch, draw):
    """No words overlap or leave the picture."""
    texts = [text for text in written(monkeypatch, draw) if text.words]
    assert texts
    for k, text in enumerate(texts):
        x0, y0, x1, y1 = text.box
        assert x0 >= 0 and x1 <= WIDTH, text.words
        for other in texts[:k]:
            a0, b0, a1, b1 = other.box
            assert (other.picture is not text.picture or x1 <= a0 or a1 <= x0 or y1 <= b0
                    or b1 <= y0), (text.words, other.words)

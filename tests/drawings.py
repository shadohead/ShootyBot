"""Reading the words off a picture while it is drawn."""

from typing import NamedTuple, Tuple

from PIL import ImageDraw

from canvas import SCALE, real
from match_card import NARROW, WIDTH


class Written(NamedTuple):
    picture: object
    words: str
    box: Tuple[float, ...]      # the room it takes, in the numbers of the layout
    size: float                 # of its letters


def written(monkeypatch, draw):
    """Every text a drawing puts on its pictures."""
    seen, original = [], ImageDraw.ImageDraw.text

    def text(self, xy, words, *args, **kwargs):
        if self.im.size[0] in (real(WIDTH), real(NARROW)):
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
        assert x0 >= 0 and x1 <= text.picture.size[0] / SCALE, text.words
        for other in texts[:k]:
            a0, b0, a1, b1 = other.box
            assert (other.picture is not text.picture or x1 <= a0 or a1 <= x0 or y1 <= b0
                    or b1 <= y0), (text.words, other.words)


def chart_words(monkeypatch, draw):
    """Every text of a chart. None overlap or leave the picture."""
    from matplotlib.text import Text
    seen, original = [], Text.draw

    def spy(self, renderer, *args, **kwargs):
        if self.get_visible() and self.get_text().strip():
            seen.append((self.get_text(), self.get_window_extent(renderer), self.figure.bbox))
        return original(self, renderer, *args, **kwargs)
    with monkeypatch.context() as patch:
        patch.setattr(Text, "draw", spy)
        assert draw() is not None
    for k, (words, box, room) in enumerate(seen):
        assert box.x0 >= 0 and box.y0 >= 0 and box.x1 <= room.x1 and box.y1 <= room.y1, words
        for other, there, _ in seen[:k]:
            assert (box.x1 <= there.x0 or there.x1 <= box.x0 or box.y1 <= there.y0
                    or there.y1 <= box.y0), (words, other)
    return [words for words, *_ in seen]

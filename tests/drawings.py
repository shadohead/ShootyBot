"""Reading the words off a picture while it is drawn."""

from PIL import ImageDraw

from match_card import WIDTH


def words_of(monkeypatch, draw):
    """Every text a drawing puts on its picture, with the box it takes."""
    seen, original = [], ImageDraw.ImageDraw.text

    def text(self, xy, words, *args, **kwargs):
        if self.im.size[0] == WIDTH:
            box = self.textbbox(xy, words, font=kwargs["font"], anchor=kwargs.get("anchor"))
            assert box[3] <= self.im.size[1], f"{words!r} is below the picture"
            seen.append((words, box))
        return original(self, xy, words, *args, **kwargs)
    monkeypatch.setattr(ImageDraw.ImageDraw, "text", text)
    draw()
    monkeypatch.undo()
    return seen


def check_words(monkeypatch, draw):
    """No words overlap or leave the picture."""
    boxes = [found for found in words_of(monkeypatch, draw) if found[0]]
    assert boxes
    for k, (words, (x0, y0, x1, y1)) in enumerate(boxes):
        assert x0 >= 0 and x1 <= WIDTH, words
        for other, (a0, b0, a1, b1) in boxes[:k]:
            assert x1 <= a0 or a1 <= x0 or y1 <= b0 or b1 <= y0, (words, other)

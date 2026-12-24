"""A posted recap as Discord has it, and how to change it.

A recap is one layout (Components V2): a headline, the pictures of its card and
its buttons. Discord only takes a layout as a whole, and more than one thing
changes a recap after it was posted: the link to its rounds, and ranks that were
not known yet. So a change starts from the recap as it is by then, and changes to
the same one take turns.
"""

import asyncio
from io import BytesIO
from pathlib import PurePosixPath
from typing import Callable, List, NamedTuple, Optional, Sequence, Set, Tuple, Union
from urllib.parse import unquote, urlsplit
from weakref import WeakValueDictionary

import discord

# The id of the row of buttons, which is looked for later. Discord numbers the
# other parts from 1.
BUTTONS = 1003

_turns: 'WeakValueDictionary[int, asyncio.Lock]' = WeakValueDictionary()


def section(title: str, text: str) -> str:
    return f"**{title}**\n{text}"


def galleries(pictures: Sequence[Tuple[bytes, str]], name: str
              ) -> Tuple[List[discord.ui.MediaGallery], List[discord.File]]:
    """The parts that show pictures below each other, each as wide as there is
    room for, and the files to send along. A picture comes with its words."""
    files = [discord.File(BytesIO(picture), filename=f"{name}-{number}.jpg")
             for number, (picture, _) in enumerate(pictures, 1)]
    return [discord.ui.MediaGallery(discord.MediaGalleryItem(file, description=words))
            for file, (_, words) in zip(files, pictures)], files


def custom_ids(message: discord.Message) -> Set[str]:
    """Of all the buttons and menus on a message."""
    found, left = set(), list(message.components)
    while left:
        component = left.pop()
        found.add(getattr(component, 'custom_id', None))
        left += getattr(component, 'children', ())
    return found - {None}


class Upload(NamedTuple):
    """A file that stays on a message through an edit. Discord wants to know both."""
    id: int
    filename: str

    def to_dict(self) -> dict:
        return self._asdict()


def _as_posted(message: discord.Message) -> Tuple[discord.ui.LayoutView, List[Upload]]:
    """The layout of a message, ready to be sent again, and the files it shows.

    Discord hands out its pictures as links, which would make them pictures from
    somewhere else. By their file names they stay the message's own."""
    layout, uploads = discord.ui.LayoutView.from_message(message, timeout=None), []
    for part in layout.walk_children():
        if isinstance(part, discord.ui.MediaGallery):
            files = [Upload(item.media.attachment_id,
                            unquote(PurePosixPath(urlsplit(item.media.url).path).name))
                     for item in part.items]
            part.items = [discord.MediaGalleryItem(
                f"attachment://{file.filename}", description=item.description,
                spoiler=item.spoiler) for item, file in zip(part.items, files)]
            uploads += files
    return layout, uploads


Edit = Callable[[discord.ui.LayoutView], Optional[List[discord.File]]]


async def change(message: Union[discord.Message, discord.PartialMessage], edit: Edit,
                 add: bool = False) -> None:
    """Edit a posted recap: ``edit`` gets its layout and changes what it wants to.
    If it returns files, those take the place of the ones there were, or with ``add``
    go with them."""
    async with _turns.setdefault(message.id, asyncio.Lock()):
        layout, uploads = _as_posted(await message.fetch())
        files = edit(layout)
        # Its buttons are found by their custom ids, so nothing waits for a click on this one.
        layout.stop()
        await message.edit(view=layout, allowed_mentions=discord.AllowedMentions.none(),
                           **({'attachments': uploads * add + files} if files else {}))


def put_buttons(layout: discord.ui.LayoutView, buttons: list) -> None:
    row = layout.find_item(BUTTONS)
    if row is not None:
        row.clear_items()
        for button in buttons:
            row.add_item(button)


def put_parts(layout: discord.ui.LayoutView, parts: Sequence[discord.ui.Item]) -> None:
    """Say something else above the buttons, which stay as they are by now."""
    row = layout.find_item(BUTTONS)
    layout.clear_items()
    for part in (*parts, *([row] if row is not None else ())):
        layout.add_item(part)

"""A posted recap as Discord has it, and how to change it.

A recap is one layout (Components V2): a headline, the pictures of its card,
some words and its buttons. Discord only takes a layout as a whole, and more
than one thing changes a recap after it was posted: the link to its rounds, and
ranks that were not known yet. So a change starts from the recap as it is by
then, and changes to the same one take turns.
"""

import asyncio
from io import BytesIO
from pathlib import PurePosixPath
from typing import Callable, List, Sequence, Set, Tuple, Union
from urllib.parse import unquote, urlsplit
from weakref import WeakValueDictionary

import discord

# The ids of the parts that are looked for later. Discord numbers the others from 1.
WORDS, RANK_UPS, BUTTONS = 1001, 1002, 1003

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


def _as_posted(message: discord.Message) -> discord.ui.LayoutView:
    """The layout of a message, ready to be sent again.

    Discord hands out its pictures as links, which would make them pictures from
    somewhere else. By their file names they stay the message's own."""
    layout = discord.ui.LayoutView.from_message(message, timeout=None)
    for part in layout.walk_children():
        if isinstance(part, discord.ui.MediaGallery):
            part.items = [discord.MediaGalleryItem(
                f"attachment://{unquote(PurePosixPath(urlsplit(item.media.url).path).name)}",
                description=item.description, spoiler=item.spoiler) for item in part.items]
    return layout


async def change(message: Union[discord.Message, discord.PartialMessage],
                 edit: Callable[[discord.ui.LayoutView], None]) -> None:
    """Edit a posted recap: ``edit`` gets its layout and changes what it wants to."""
    async with _turns.setdefault(message.id, asyncio.Lock()):
        layout = _as_posted(await message.fetch())
        edit(layout)
        # Its buttons are found by their custom ids, so nothing waits for a click on this one.
        layout.stop()
        await message.edit(view=layout, allowed_mentions=discord.AllowedMentions.none())


def put_rank_ups(layout: discord.ui.LayoutView, text: str) -> None:
    """Show who ranked up above all the other words."""
    there, words = layout.find_item(RANK_UPS), layout.find_item(WORDS)
    if there is not None:
        there.content = text
    elif words is not None:
        others = list(words.children)
        words.clear_items()
        for item in (discord.ui.TextDisplay(text, id=RANK_UPS), *others):
            words.add_item(item)


def put_buttons(layout: discord.ui.LayoutView, buttons: list) -> None:
    row = layout.find_item(BUTTONS)
    if row is not None:
        row.clear_items()
        for button in buttons:
            row.add_item(button)

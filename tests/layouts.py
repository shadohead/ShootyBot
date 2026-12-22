"""Reading Components V2 layouts in tests."""

import discord


def shown(layout) -> str:
    """All the text a layout displays."""
    return '\n'.join(item.content for item in layout.walk_children()
                     if isinstance(item, discord.ui.TextDisplay))


def last_shown(message) -> str:
    """What a mocked message was last edited to."""
    return shown(message.edit.call_args.kwargs['view'])


def controls(layout) -> dict:
    """Custom id or url of each control, mapped to its component payload."""
    found = {}

    def walk(components):
        for c in components:
            key = c.get('custom_id') or (c.get('url') if c['type'] == 2 else None)
            if key:
                found[key] = c
            walk(c.get('components', []))
            if c.get('accessory'):
                walk([c['accessory']])
    walk(layout.to_components())
    return found

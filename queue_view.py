"""The queue's row of emoji buttons and the private settings panel behind ⚙️.

This module only draws. What a control does lives in
``handlers/queue_controls.py``, reached through the ``QueueControls`` cog.
All state is in the custom ids, so controls keep working across restarts.
"""

from typing import Any, List, Optional

import discord

from config import EMOJI

_ACCENT = 0xFF4655
MAX_PANEL_GUESTS = 10
MAX_PARTY_SIZE = 20
_MAX_LISTED = 25

_SESSION_RE = r'(?P<session>[\w-]+)'


class QueueButton(discord.ui.DynamicItem[discord.ui.Button], template=r'shooty:queue:(?P<action>[a-z]+)'):
    """One emoji under the queue. Pressing 👍 or 5️⃣ again leaves."""

    # In the order they appear. Five is all that fits on a row.
    EMOJIS = {'join': EMOJI["THUMBS_UP"], 'fullstack': EMOJI["FULL_STACK"],
              'repost': EMOJI["REFRESH"], 'mention': EMOJI["MENTION"], 'settings': EMOJI["SETTINGS"]}

    def __init__(self, action: str) -> None:
        self.action = action
        super().__init__(discord.ui.Button(
            emoji=self.EMOJIS.get(action, "❔"), style=discord.ButtonStyle.secondary,
            custom_id=f"shooty:queue:{action}"))

    @classmethod
    async def from_custom_id(cls, interaction, item, match) -> 'QueueButton':
        return cls(match['action'])

    async def callback(self, interaction: discord.Interaction) -> None:
        await interaction.client.get_cog('QueueControls').handle_button(interaction, self.action)


class PanelButton(discord.ui.DynamicItem[discord.ui.Button],
                  template=r'shooty:panel:b:(?P<action>[a-z]+):' + _SESSION_RE):
    """A button on the settings panel."""

    _STYLES = {
        'schedule': ("Set a time", "🕗", discord.ButtonStyle.primary),
        'unschedule': ("Cancel time", "❌", discord.ButtonStyle.secondary),
        'restore': ("Undo clear", "↩️", discord.ButtonStyle.secondary),
        'clear': ("Clear queue", "🧹", discord.ButtonStyle.secondary),
        'end': ("End session", "🛑", discord.ButtonStyle.danger),
    }

    def __init__(self, action: str, session_id: str, *, disabled: bool = False) -> None:
        self.action = action
        self.session_id = session_id
        # An action from another version still gets a button; the cog answers it.
        label, emoji, style = self._STYLES.get(
            action, ("Unavailable", None, discord.ButtonStyle.secondary))
        super().__init__(discord.ui.Button(
            label=label, emoji=emoji, style=style, disabled=disabled,
            custom_id=f"shooty:panel:b:{action}:{session_id}"))

    @classmethod
    async def from_custom_id(cls, interaction, item, match) -> 'PanelButton':
        return cls(match['action'], match['session'])

    async def callback(self, interaction: discord.Interaction) -> None:
        await interaction.client.get_cog('QueueControls').handle_panel(
            interaction, self.action, self.session_id, [])


class PanelSelect(discord.ui.DynamicItem[discord.ui.Select],
                  template=r'shooty:panel:s:(?P<action>[a-z]+):' + _SESSION_RE):
    """A dropdown on the settings panel."""

    def __init__(self, action: str, session_id: str, *, placeholder: Optional[str] = None,
                 options: Optional[List[discord.SelectOption]] = None,
                 item: Optional[discord.ui.Select] = None) -> None:
        self.action = action
        self.session_id = session_id
        super().__init__(item or discord.ui.Select(
            placeholder=placeholder, options=options or [],
            custom_id=f"shooty:panel:s:{action}:{session_id}"))

    @classmethod
    async def from_custom_id(cls, interaction, item, match) -> 'PanelSelect':
        return cls(match['action'], match['session'], item=item)

    async def callback(self, interaction: discord.Interaction) -> None:
        await interaction.client.get_cog('QueueControls').handle_panel(
            interaction, self.action, self.session_id, list(self.item.values))


DYNAMIC_ITEMS = (QueueButton, PanelButton, PanelSelect)


def queue_view() -> discord.ui.View:
    """What goes under the queue's text."""
    view = discord.ui.View(timeout=None)
    for action in QueueButton.EMOJIS:
        view.add_item(QueueButton(action))
    return view


def _last_active(context, members: List[Any]) -> str:
    """Who is in the queue and when each last touched it, most recent first.
    Discord keeps the relative times current by itself."""
    members = sorted(members, key=lambda m: -context.last_active.get(m.id, 0))
    rows = []
    for member in members[:_MAX_LISTED]:
        when = context.last_active.get(member.id)
        name = discord.utils.escape_markdown(member.display_name)
        rows.append(f"{name} - " + (f"<t:{when}:R>" if when else "unknown"))
    if len(members) > _MAX_LISTED:
        rows.append(f"and {len(members) - _MAX_LISTED} more")
    return "**Last active**\n" + "\n".join(rows)


def panel_layout(context, user: Any, note: Optional[str] = None) -> discord.ui.LayoutView:
    """The private panel for a running session."""
    session_id = context.current_session_id
    members = sorted(context.bot_soloq_user_set | context.bot_fullstack_user_set,
                     key=lambda m: (m.display_name.lower(), m.id))
    card = discord.ui.Container(accent_colour=_ACCENT)
    card.add_item(discord.ui.TextDisplay("### Party settings" + (f"\n{note}" if note else "")))
    if members:
        card.add_item(discord.ui.TextDisplay(_last_active(context, members)))

    if user in members:
        guests = context.get_plus_ones(user)
        card.add_item(discord.ui.ActionRow(PanelSelect(
            'guests', session_id, placeholder=f"You're bringing {guests} guests",
            options=[discord.SelectOption(
                label="No guests" if n == 0 else f"Bringing {n} guest{'s' if n > 1 else ''}",
                value=str(n), default=(n == guests))
                for n in range(MAX_PANEL_GUESTS + 1)])))

    size = context.get_party_max_size()
    card.add_item(discord.ui.ActionRow(PanelSelect(
        'size', session_id, placeholder=f"Party size: {size}",
        options=[discord.SelectOption(label=f"Party size: {n}", value=str(n), default=(n == size))
                 for n in range(1, MAX_PARTY_SIZE + 1)])))

    if members:
        card.add_item(discord.ui.ActionRow(PanelSelect(
            'kick', session_id, placeholder="Remove someone from the queue",
            options=[discord.SelectOption(label=m.display_name[:100], value=str(m.id))
                     for m in members[:25]])))

    card.add_item(discord.ui.Separator())
    card.add_item(discord.ui.ActionRow(
        PanelButton('unschedule' if context.scheduled_for else 'schedule', session_id),
        PanelButton('restore', session_id, disabled=not context.has_backup()),
        PanelButton('clear', session_id, disabled=not members),
        PanelButton('end', session_id)))
    view = discord.ui.LayoutView(timeout=None)
    view.add_item(card)
    return view


def notice_layout(text: str) -> discord.ui.LayoutView:
    """What a panel becomes when there is nothing left to set."""
    view = discord.ui.LayoutView(timeout=None)
    view.add_item(discord.ui.TextDisplay(text))
    return view

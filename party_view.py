"""The party card: the live ``/st`` queue as a Components V2 message.

This module only draws. It turns a ``ShootyContext`` into a
``discord.ui.LayoutView`` and defines the controls on it. What a control
*does* lives in ``handlers/party_controls.py``, reached through the
``PartyControls`` cog, so rendering never depends on Discord I/O.

Every control is a ``DynamicItem`` whose custom id carries the action and the
session it belongs to. Nothing is kept in memory: a card keeps working across
restarts, every copy of a card (``/sts``) drives the same queue, and a control
on an old card can tell that its session is over.
"""

from typing import Any, Iterable, List, NamedTuple, Optional

import discord

from config import CUSTOM_EMOJI, EMOJI, MESSAGES

ACCENT_EMPTY = 0x4E5058
ACCENT_GATHERING = 0xFF4655
ACCENT_ALMOST = 0xFFB020
ACCENT_FULL = 0x2ECC71

# Most names listed per queue. Keeps the card inside Discord's 4000 characters
# whatever the names look like (32 characters each, all of them escaped).
MAX_NAMES_SHOWN = 20
MAX_BAR_SLOTS = 10
MAX_BUTTON_GUESTS = 10
MAX_PARTY_SIZE = 20

NO_SESSION = "none"
_SESSION_RE = r'(?P<session>[\w-]+)'


# ---------------------------------------------------------------------------
# Text
# ---------------------------------------------------------------------------

def display_name(user: Any) -> str:
    """The name shown for a user, safe to put in markdown."""
    name = getattr(user, 'display_name', None)
    if not isinstance(name, str) or not name:
        name = str(getattr(user, 'name', 'Someone'))
    return discord.utils.escape_mentions(discord.utils.escape_markdown(name))


def _sorted(users: Iterable[Any]) -> List[Any]:
    """Stable order, so redrawing the card never shuffles the names."""
    return sorted(users, key=lambda u: (display_name(u).lower(), u.id))


def party_members(context) -> List[Any]:
    """Everyone queued, once each."""
    return _sorted(context.bot_soloq_user_set | context.bot_fullstack_user_set)


def party_mentions(context) -> str:
    """Mentions for everyone queued, leaving out bots."""
    return " ".join(user.mention for user in party_members(context) if not user.bot)


def message_url(channel: Any, message_id: Optional[int]) -> Optional[str]:
    guild = getattr(channel, 'guild', None)
    if guild is None or not message_id:
        return None
    return f"https://discord.com/channels/{guild.id}/{channel.id}/{message_id}"


def _headline(context) -> str:
    """Same count notation the bot has always used: open players in front,
    the total including full-stack-only players in brackets."""
    solo = context.get_soloq_user_count()
    total = context.get_unique_user_count()
    size = context.get_party_max_size()
    if total == 0:
        return f"## sadge/{size} {CUSTOM_EMOJI['PARTY_EMPTY']}"
    if total >= size:
        return f"## {total}/{size} {CUSTOM_EMOJI['PARTY_FULL']}"
    if solo == 0:
        return f"## ({total})/{size}"
    if total > solo:
        return f"## {solo}({total})/{size}"
    return f"## {solo}/{size}"


def _tagline(context) -> str:
    total = context.get_unique_user_count()
    size = context.get_party_max_size()
    missing = size - total
    if total == 0:
        return "Nobody yet. Be the hero."
    if missing < 0:
        return f"{-missing} over. Time for a second lobby?"
    if missing == 0:
        return "Full stack. Get in there!"
    if missing == 1:
        return "One more. You know who you are."
    if total == 1:
        return "One brave soul. Don't leave them hanging."
    return f"Need {missing} more."


def _slot_bar(context) -> Optional[str]:
    """One square per seat: green is in, blue is in only for a full stack."""
    size = context.get_party_max_size()
    if size > MAX_BAR_SLOTS:
        return None
    solo = min(context.get_soloq_user_count(), size)
    stack = min(context.get_unique_user_count(), size) - solo
    return "🟩" * solo + "🟦" * stack + "⬜" * (size - solo - stack)


def _roster(context, users: Iterable[Any]) -> str:
    users = _sorted(users)
    lines = []
    for user in users[:MAX_NAMES_SHOWN]:
        line = f"**{display_name(user)}**"
        guests = context.get_plus_ones(user)
        if guests:
            line += f" +{guests}"
        if user in context.bot_ready_user_set:
            line += f" {EMOJI['READY']}"
        if context.is_in_voice(user):
            line += " 🔊"
        lines.append(line)
    if len(users) > MAX_NAMES_SHOWN:
        lines.append(f"-# and {len(users) - MAX_NAMES_SHOWN} more")
    return "\n".join(lines)


def _accent(context) -> int:
    total = context.get_unique_user_count()
    missing = context.get_party_max_size() - total
    if total == 0:
        return ACCENT_EMPTY
    if missing <= 0:
        return ACCENT_FULL
    return ACCENT_ALMOST if missing == 1 else ACCENT_GATHERING


# ---------------------------------------------------------------------------
# Controls
# ---------------------------------------------------------------------------

# action -> (label, emoji, style). Append only: posted cards refer to these.
_BUTTONS = {
    'join': ("I'm in", EMOJI['THUMBS_UP'], discord.ButtonStyle.success),
    'stack': ("Full stack only", EMOJI['FULL_STACK'], discord.ButtonStyle.primary),
    'ready': ("Ready", EMOJI['READY'], discord.ButtonStyle.secondary),
    'leave': ("Leave", "👋", discord.ButtonStyle.secondary),
    'guest': ("+1 guest", None, discord.ButtonStyle.secondary),
    'ping': ("Ping", EMOJI['MENTION'], discord.ButtonStyle.secondary),
    'bump': ("Bump", EMOJI['REFRESH'], discord.ButtonStyle.secondary),
    'more': ("More", "⚙️", discord.ButtonStyle.secondary),
    'start': ("Run it back", "🔁", discord.ButtonStyle.success),
}


class PartyButton(discord.ui.DynamicItem[discord.ui.Button],
                  template=r'shooty:party:(?P<action>[a-z]+):' + _SESSION_RE):
    """One control on a party card."""

    def __init__(self, action: str, session_id: Optional[str], *,
                 label: Optional[str] = None,
                 style: Optional[discord.ButtonStyle] = None) -> None:
        self.action = action
        self.session_id = session_id or NO_SESSION
        # An action this version no longer knows still gets a button object;
        # the cog answers the click.
        default_label, emoji, default_style = _BUTTONS.get(
            action, ("Unavailable", None, discord.ButtonStyle.secondary))
        super().__init__(discord.ui.Button(
            label=label or default_label, emoji=emoji, style=style or default_style,
            custom_id=f"shooty:party:{action}:{self.session_id}"))

    @classmethod
    async def from_custom_id(cls, interaction, item, match) -> 'PartyButton':
        return cls(match['action'], match['session'])

    async def callback(self, interaction: discord.Interaction) -> None:
        await interaction.client.get_cog('PartyControls').handle_button(
            interaction, self.action, self.session_id)


class PanelButton(discord.ui.DynamicItem[discord.ui.Button],
                  template=r'shooty:panel:b:(?P<action>[a-z]+):' + _SESSION_RE):
    """A button on the private party panel."""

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
        label, emoji, style = self._STYLES.get(
            action, ("Unavailable", None, discord.ButtonStyle.secondary))
        super().__init__(discord.ui.Button(
            label=label, emoji=emoji, style=style, disabled=disabled,
            custom_id=f"shooty:panel:b:{action}:{session_id}"))

    @classmethod
    async def from_custom_id(cls, interaction, item, match) -> 'PanelButton':
        return cls(match['action'], match['session'])

    async def callback(self, interaction: discord.Interaction) -> None:
        await interaction.client.get_cog('PartyControls').handle_panel(
            interaction, self.action, self.session_id, [])


class PanelSelect(discord.ui.DynamicItem[discord.ui.Select],
                  template=r'shooty:panel:s:(?P<action>[a-z]+):' + _SESSION_RE):
    """A dropdown on the private party panel."""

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
        await interaction.client.get_cog('PartyControls').handle_panel(
            interaction, self.action, self.session_id, list(self.item.values))


DYNAMIC_ITEMS = (PartyButton, PanelButton, PanelSelect)


# ---------------------------------------------------------------------------
# Cards
# ---------------------------------------------------------------------------

def _voice_url(context) -> Optional[str]:
    guild = getattr(context.channel, 'guild', None)
    if guild is None or not context.voice_channel_id:
        return None
    return f"https://discord.com/channels/{guild.id}/{context.voice_channel_id}"


def _started_at(context) -> Optional[int]:
    message_id = context.party_started_message_id or context.current_st_message_id
    if not isinstance(message_id, int):
        return None
    return int(discord.utils.snowflake_time(message_id).timestamp())


def party_layout(context, *, announce: bool = True,
                 note: Optional[str] = None) -> discord.ui.LayoutView:
    """The live queue.

    ``announce`` puts the channel's role above the card. Whether that pings is
    decided by the send's ``allowed_mentions``, never by the text: only the
    post that opens a session allows it.
    """
    view = discord.ui.LayoutView(timeout=None)
    if announce:
        view.add_item(discord.ui.TextDisplay(
            (context.role_code or "").strip() or MESSAGES["NO_ROLE"]))

    session_id = context.current_session_id
    card = discord.ui.Container(accent_colour=_accent(context))
    if note:
        card.add_item(discord.ui.TextDisplay(note))

    top = [_headline(context)]
    bar = _slot_bar(context)
    if bar:
        top.append(bar)
    top.append(f"-# {_tagline(context)}")
    voice_url = _voice_url(context)
    if voice_url:
        card.add_item(discord.ui.Section(
            "\n".join(top),
            accessory=discord.ui.Button(label="Join voice", emoji="🔊", url=voice_url)))
    else:
        card.add_item(discord.ui.TextDisplay("\n".join(top)))

    solo = context.bot_soloq_user_set
    stack = context.bot_fullstack_user_set - solo
    if solo or stack:
        card.add_item(discord.ui.Separator())
    if solo:
        card.add_item(discord.ui.TextDisplay(_roster(context, solo)))
    if stack:
        card.add_item(discord.ui.TextDisplay(
            f"-# {EMOJI['FULL_STACK']} Only if we full stack\n{_roster(context, stack)}"))
    if context.scheduled_for:
        when = context.scheduled_for
        card.add_item(discord.ui.Separator())
        card.add_item(discord.ui.TextDisplay(f"🕗 **Shooty at <t:{when}:t>** (<t:{when}:R>)"))

    card.add_item(discord.ui.Separator())
    if session_id:
        full = context.get_unique_user_count() >= context.get_party_max_size()
        card.add_item(discord.ui.ActionRow(
            *(PartyButton(action, session_id) for action in ('join', 'stack', 'ready', 'leave'))))
        card.add_item(discord.ui.ActionRow(
            PartyButton('guest', session_id),
            # Once the seats are filled, getting everyone here is the next job.
            PartyButton('ping', session_id,
                        style=discord.ButtonStyle.success if full else None),
            PartyButton('bump', session_id),
            PartyButton('more', session_id)))
        started = _started_at(context)
        if started:
            card.add_item(discord.ui.TextDisplay(f"-# Queue opened <t:{started}:R>"))
    else:
        card.add_item(discord.ui.ActionRow(PartyButton('start', None, label="Start a session")))
    view.add_item(card)
    return view


class EndedParty(NamedTuple):
    """What a finished session's card still shows after the queue is reset."""
    names: List[str]
    started_at: Optional[int]

    @classmethod
    def capture(cls, context) -> 'EndedParty':
        return cls([display_name(u) for u in party_members(context)], _started_at(context))


def ended_layout(party: Optional[EndedParty] = None) -> discord.ui.LayoutView:
    """What a card becomes once its session is over."""
    lines = ["### Session over"]
    if party and party.names:
        shown = party.names[:MAX_NAMES_SHOWN]
        extra = len(party.names) - len(shown)
        lines.append(", ".join(shown) + (f" and {extra} more" if extra else ""))
    if party and party.started_at:
        lines.append(f"-# Queue opened <t:{party.started_at}:f>")
    view = discord.ui.LayoutView(timeout=None)
    view.add_item(discord.ui.Container(
        discord.ui.TextDisplay("\n".join(lines)),
        discord.ui.ActionRow(PartyButton('start', None)),
        accent_colour=ACCENT_EMPTY))
    return view


def moved_layout(url: Optional[str]) -> discord.ui.LayoutView:
    """What a card becomes once the queue was bumped to a newer post."""
    view = discord.ui.LayoutView(timeout=None)
    card = discord.ui.Container(
        discord.ui.TextDisplay("-# This queue moved further down."), accent_colour=ACCENT_EMPTY)
    if url:
        card.add_item(discord.ui.ActionRow(discord.ui.Button(label="Go to the queue", url=url)))
    view.add_item(card)
    return view


def run_it_back_view() -> discord.ui.View:
    """The one-tap restart that goes under a session recap embed."""
    view = discord.ui.View(timeout=None)
    view.add_item(PartyButton('start', None))
    return view


def panel_layout(context, user: Any, *, can_restore: bool,
                 note: Optional[str] = None) -> discord.ui.LayoutView:
    """The private panel behind "More": everything that isn't one tap."""
    session_id = context.current_session_id or NO_SESSION
    view = discord.ui.LayoutView(timeout=None)
    card = discord.ui.Container(accent_colour=_accent(context))
    card.add_item(discord.ui.TextDisplay(
        "### Party settings" + (f"\n{note}" if note else "")))

    if user in context.bot_soloq_user_set | context.bot_fullstack_user_set:
        guests = context.get_plus_ones(user)
        card.add_item(discord.ui.ActionRow(PanelSelect(
            'guests', session_id, placeholder=f"You're bringing {guests} guests",
            options=[discord.SelectOption(
                label="No guests" if n == 0 else f"Bringing {n} guest{'s' if n > 1 else ''}",
                value=str(n), default=(n == guests))
                for n in range(MAX_BUTTON_GUESTS + 1)])))

    size = context.get_party_max_size()
    card.add_item(discord.ui.ActionRow(PanelSelect(
        'size', session_id, placeholder=f"Party size: {size}",
        options=[discord.SelectOption(label=f"Party size: {n}", value=str(n), default=(n == size))
                 for n in range(1, MAX_PARTY_SIZE + 1)])))

    members = party_members(context)
    if members:
        card.add_item(discord.ui.ActionRow(PanelSelect(
            'kick', session_id, placeholder="Remove someone from the queue",
            options=[discord.SelectOption(
                label=str(getattr(m, 'display_name', m.name))[:100], value=str(m.id))
                for m in members[:25]])))

    card.add_item(discord.ui.Separator())
    card.add_item(discord.ui.ActionRow(
        PanelButton('unschedule' if context.scheduled_for else 'schedule', session_id),
        PanelButton('restore', session_id, disabled=not can_restore),
        PanelButton('clear', session_id, disabled=not members),
        PanelButton('end', session_id)))
    view.add_item(card)
    return view


def notice_layout(text: str) -> discord.ui.LayoutView:
    """A card with nothing but a line of text."""
    view = discord.ui.LayoutView(timeout=None)
    view.add_item(discord.ui.Container(discord.ui.TextDisplay(text), accent_colour=ACCENT_EMPTY))
    return view

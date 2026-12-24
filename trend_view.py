"""The trends page: a chart plus the controls to explore it.

The message is a Components V2 layout (``discord.ui.LayoutView``): one card
holding the chart image, a per-mode summary and five rows of controls - stat,
game modes, granularity, time range and player.

**All view state lives in the components' custom ids** (player, stat, modes,
granularity, range), and every control is a ``DynamicItem`` registered on the
bot. Nothing is kept in memory, so a chart posted last week still responds
after any number of restarts, and there is no timeout after which the controls
go dead.

A control used by someone other than the person who ran the command answers
with a private copy of the chart instead of changing the shared message.
"""

import asyncio
import logging
import re
from datetime import datetime, timezone
from functools import partial
from typing import Any, Awaitable, Callable, Dict, List, NamedTuple, Optional, Tuple

import discord
import pytz

import chart_runtime
import menu
import trends
from config import TRENDS_TIMEZONE
from database import database_manager
from trend_chart import render_trend_chart
from utils import log_error
from valorant_client import valorant_client

logger = logging.getLogger(__name__)

CHART_FILENAME = "trend.png"
_ACCENT = 0xFF4655

# Modes are packed into custom ids as indexes into this fixed order. Append
# only: reordering would change what already-posted messages mean.
_MODE_ORDER: Tuple[str, ...] = tuple(trends.MODES)


def _timezone() -> Any:
    try:
        return pytz.timezone(TRENDS_TIMEZONE)
    except Exception:
        return pytz.UTC


class TrendState(NamedTuple):
    """Everything that determines what a trends message shows."""
    target_id: int
    stat: str = trends.DEFAULT_STAT
    modes: Tuple[str, ...] = trends.DEFAULT_MODES
    granularity: str = trends.DEFAULT_GRANULARITY
    range: str = trends.DEFAULT_RANGE

    def encode(self) -> str:
        modes = ''.join(str(_MODE_ORDER.index(m)) for m in self.modes if m in _MODE_ORDER)
        return f"{self.target_id}:{self.stat}:{modes}:{self.granularity}:{self.range}"

    @classmethod
    def decode(cls, match: 're.Match') -> 'TrendState':
        """Rebuild state from a custom id, falling back to defaults for any
        field this version no longer knows (ids outlive the code that wrote them)."""
        modes = tuple(_MODE_ORDER[int(ch)] for ch in match['modes']
                      if int(ch) < len(_MODE_ORDER))
        return cls(
            target_id=int(match['target']),
            stat=match['stat'] if match['stat'] in trends.STATS else trends.DEFAULT_STAT,
            modes=modes or trends.DEFAULT_MODES,
            granularity=(match['gran'] if match['gran'] in trends.GRANULARITIES
                         else trends.DEFAULT_GRANULARITY),
            range=match['range'] if match['range'] in trends.RANGES else trends.DEFAULT_RANGE,
        )


_STATE_RE = r'(?P<target>\d+):(?P<stat>\w+):(?P<modes>\d*):(?P<gran>\w+):(?P<range>\w+)'


# ---------------------------------------------------------------------------
# Building the message
# ---------------------------------------------------------------------------

def _display_name(guild: Optional[discord.Guild], client: discord.Client, user_id: int) -> str:
    member = guild.get_member(user_id) if guild else None
    user = member or client.get_user(user_id)
    return user.display_name if user else "Player"


def _real_puuids(accounts: List[dict]) -> List[str]:
    return [a['puuid'] for a in accounts
            if valorant_client._usable_puuid(a.get('puuid'))]


class PlayerData(NamedTuple):
    """A player's saved match rows, plus why there might be none."""
    name: str
    accounts: List[dict]
    puuids: List[str]
    rows: List[dict]
    sync_failed: bool


async def load_player_data(target_id: int, guild: Optional[discord.Guild],
                           client: discord.Client, sync: bool = True,
                           force_sync: bool = False) -> PlayerData:
    """Load a player's match rows, first pulling their newest matches from
    Henrik when ``sync`` (skipped if a sync ran recently unless ``force_sync``)."""
    name = _display_name(guild, client, target_id)
    accounts = valorant_client.get_all_linked_accounts(target_id)
    puuids = _real_puuids(accounts)

    sync_failed = False
    if sync and puuids:
        results = await asyncio.gather(
            *(valorant_client.sync_light_matches(a, force=force_sync)
              for a in accounts if valorant_client._usable_puuid(a.get('puuid'))),
            return_exceptions=True)
        sync_failed = any(r is None or isinstance(r, Exception) for r in results)

    rows = database_manager.get_trend_rows(puuids) if puuids else []
    return PlayerData(name, accounts, puuids, rows, sync_failed)


def missing_history_text(data: PlayerData) -> Optional[str]:
    """What to tell the reader when the player has no history at all."""
    if not data.accounts:
        return (f"**{data.name}** hasn't linked a Riot account yet.\n"
                "-# That's under **My accounts** in `/shooty`. Past games show up right after.")
    if not data.puuids:
        return (f"**{data.name}**'s account was linked manually, so it has no match history.\n"
                "-# Add it again under **My accounts** to track stats.")
    if not data.rows:
        if data.sync_failed:
            return ("Couldn't reach the Valorant API, and there's no saved history yet.\n"
                    "-# Try 🔄 again in a minute.")
        return "No match history is available for this player yet."
    return None


def chart_cache_key(kind, state, data, now, tz, filtered_rows):
    if not isinstance(data.rows, trends.TrendRows) or not data.rows.is_snapshot():
        return None
    day = now.astimezone(tz).date() if trends.RANGES[state.range][1] else None
    # For the same snapshot, a rolling cutoff can only trim the front. The
    # row count detects a match leaving the range even within the same day.
    return (kind, state, data.name, data.rows.generations, tz, day,
            len(data.rows), len(filtered_rows))


async def build_trend_message(state: TrendState, guild: Optional[discord.Guild],
                              client: discord.Client, sync: bool = True,
                              force_sync: bool = False
                              ) -> Tuple[discord.ui.LayoutView, List[discord.File]]:
    """Build the layout and its chart attachment for ``state``.

    ``sync`` pulls the player's newest matches from Henrik first (skipped when
    a sync ran recently unless ``force_sync``). Always returns a usable view:
    when there is nothing to chart the card explains why and keeps its
    controls, so the reader can change player, modes or range.
    """
    stat = trends.STATS[state.stat]
    data = await load_player_data(state.target_id, guild, client, sync, force_sync)
    name, accounts, puuids = data.name, data.accounts, data.puuids
    all_rows, sync_failed = data.rows, data.sync_failed

    tz = _timezone()
    now = datetime.now(timezone.utc)
    rows = trends.filter_rows(all_rows, state.modes, state.range, now, tz)
    series = trends.build_series(rows, state.stat, state.modes, state.granularity)

    range_label = trends.RANGES[state.range][0]
    gran_label = trends.GRANULARITIES[state.granularity]
    chart = None
    if any(s.points for s in series):
        shown = (f"Average of {trends.ROLLING_WINDOW} games" if state.granularity == 'game'
                 else gran_label)
        subtitle = f"{shown}  ·  {range_label}  ·  {len(rows)} games"
        try:
            key = chart_cache_key('trend', state, data, now, tz, rows)
            chart = await chart_runtime.render_cached(
                key, render_trend_chart, series, state.stat, state.granularity,
                f"{stat.label} - {name}", subtitle)
        except Exception as e:
            log_error("rendering trend chart", e)

    # --- text ---------------------------------------------------------------
    header = f"## 📈 {stat.label} - {name}\n-# {stat.description}"
    if len(accounts) > 1 and puuids:
        header += f"  ·  {len(puuids)} accounts combined"

    unavailable = missing_history_text(data)
    if unavailable:
        body = unavailable
    elif not series:
        wanted = ', '.join(trends.mode_label(m) for m in state.modes)
        body = (f"No {wanted} games in this range ({range_label.lower()}).\n"
                f"-# Try a longer range or other game modes.")
    else:
        body = '\n'.join(trends.summarize(s, state.stat) for s in series)
        missing = [trends.mode_label(m) for m in state.modes
                   if m not in {s.mode for s in series}]
        if missing:
            body += f"\n-# No {', '.join(missing)} games in this range."
        # Riot's match data carries no hit or damage breakdown for some
        # modes (free-for-all deathmatch at least). Say so, rather than leave
        # an unexplained gap - but only where the data really is absent.
        blind = [s.label for s in series
                 if s.mode in trends.NO_ROUND_PRACTICE_MODES
                 and s.games and not s.games_with_data]
        if blind:
            body += (f"\n-# Riot doesn't publish the data {stat.label} needs for "
                     f"{' or '.join(blind)} games, so it can't be charted there. "
                     f"K/D and kills per game work in every mode.")

    footer_bits = []
    if puuids and all_rows:
        rich_note = _rich_backfill_note(state, rows, puuids)
        if rich_note:
            footer_bits.append(rich_note)
        if sync_failed:
            footer_bits.append("⚠️ Couldn't refresh from the Valorant API - showing saved games")
        if state.granularity != 'game' and series:
            footer_bits.append(f"Days and weeks follow {TRENDS_TIMEZONE} time")
    footer = '\n'.join(f"-# {bit}" for bit in footer_bits)

    # --- layout -------------------------------------------------------------
    view = discord.ui.LayoutView(timeout=None)
    card = discord.ui.Container(accent_colour=_ACCENT)
    card.add_item(discord.ui.TextDisplay(header))
    files: List[discord.File] = []
    if chart is not None:
        files.append(discord.File(chart, filename=CHART_FILENAME))
        card.add_item(discord.ui.MediaGallery(
            discord.MediaGalleryItem(
                f"attachment://{CHART_FILENAME}",
                description=f"{stat.label} trend for {name}: {gran_label.lower()}, "
                            f"{range_label.lower()}")))
    card.add_item(discord.ui.TextDisplay(body))
    card.add_item(discord.ui.Separator())
    for row in _control_rows(state):
        card.add_item(row)
    if footer:
        card.add_item(discord.ui.TextDisplay(footer))
    view.add_item(card)
    view.place = menu.Place('trends', state.target_id, state.encode() if files else None)
    return view, files


def _rich_backfill_note(state: TrendState, rows: List[dict], puuids: List[str]) -> str:
    """Kick off round-analysis backfill when the stat needs it; describe it."""
    if state.stat not in trends.RICH_STATS:
        return ''
    if state.stat in trends.SIDE_STATS:
        pending = [r for r in rows if trends.needs_analysis(r)]
    else:
        pending = [r for r in rows if not r.get('has_rich') and r.get('rounds_played')]
    if not pending:
        return ''
    valorant_client.schedule_rich_backfill(pending)
    stat = trends.STATS[state.stat]
    return (f"⏳ {stat.label} needs full match analysis: {len(pending)} of these games "
            f"aren't analysed yet. The newest are being done now - press 🔄 in a minute")


def _control_rows(state: TrendState) -> List[discord.ui.ActionRow]:
    stat_row = discord.ui.ActionRow()
    stat_row.add_item(StatSelect(state))
    mode_row = discord.ui.ActionRow()
    mode_row.add_item(ModeSelect(state))
    gran_row = discord.ui.ActionRow()
    for key in trends.GRANULARITIES:
        gran_row.add_item(TrendButton(state, 'g', key))
    gran_row.add_item(TrendButton(state, 'f', 'now'))
    range_row = discord.ui.ActionRow()
    for key in trends.RANGES:
        range_row.add_item(TrendButton(state, 'r', key))
    player_row = discord.ui.ActionRow()
    player_row.add_item(PlayerSelect(state))
    return [stat_row, mode_row, gran_row, range_row, player_row]


# ---------------------------------------------------------------------------
# Responding to a control
# ---------------------------------------------------------------------------

def _owner_id(interaction: discord.Interaction) -> Optional[int]:
    """Who ran the command that produced this message, when Discord says so."""
    message = interaction.message
    meta = getattr(message, 'interaction_metadata', None) if message else None
    user = getattr(meta, 'user', None)
    return user.id if user else None


PATIENCE = .4                   # seconds before saying that something takes a while

# Message id -> the control press being answered on it, while one is.
_latest: Dict[int, 'Turn'] = {}


class Turn:
    """One answer in the making. A newer one on the same message replaces it."""

    def __init__(self) -> None:
        self.building: Optional[asyncio.Future] = None      # only if it may be given up
        self.replaced = False

    def take(self, message_id: int) -> None:
        before = _latest.get(message_id)
        _latest[message_id] = self
        if before:
            before.replaced = True
            if before.building:
                before.building.cancel()

    def end(self, message_id: int) -> None:
        if _latest.get(message_id) is self:
            del _latest[message_id]


Builder = Callable[[], Awaitable[Tuple[discord.ui.LayoutView, List[discord.File]]]]


def with_menu(build: Optional[Builder], interaction: discord.Interaction) -> Optional[Builder]:
    """What builds the same card with the menu under it, for this person only."""
    async def built():
        return menu.attach(await build(), interaction.user.id)
    return build and built


async def privately(interaction: discord.Interaction, build: Builder,
                    meanwhile: Optional[Builder] = None) -> None:
    """Answer with a new message only whoever asked can see, with the menu under it."""
    await interaction.response.defer(ephemeral=True, thinking=True)
    try:
        await post(partial(interaction.followup.send, ephemeral=True),
                   with_menu(build, interaction), with_menu(meanwhile, interaction))
    except Exception as e:
        log_error("opening a private card", e)
        await interaction.followup.send(
            "Couldn't open that just now. Try again in a moment.", ephemeral=True)


async def show(interaction: discord.Interaction, build: Builder,
               meanwhile: Optional[Builder] = None, shared: bool = False) -> None:
    """Answer a control with the message ``build`` produces.

    The command's author (or anyone, on a message with no recorded author)
    updates the message in place. Everyone else gets their own private copy so
    one person exploring doesn't change what the channel sees. A ``shared``
    message is the channel's, so there everyone updates it in place.

    A card only one person sees gets the menu under it (``menu.attach``).

    A slow ``build`` can come with ``meanwhile``, a message to show in place
    while it takes longer than ``PATIENCE``. Using another control in that
    time wins over the slow one, which is given up.
    """
    owner = _owner_id(interaction)
    message = interaction.message
    in_place = (shared or owner is None or owner == interaction.user.id
                or bool(message and message.flags.ephemeral))
    if not in_place or (message and message.flags.ephemeral):
        build, meanwhile = with_menu(build, interaction), with_menu(meanwhile, interaction)
    turn = Turn()
    if in_place and message:
        turn.take(message.id)

    async def update(view, files):
        if not turn.replaced:
            await interaction.edit_original_response(view=view, attachments=files)
    try:
        if not in_place:
            await interaction.response.defer(ephemeral=True, thinking=True)
            view, files = await build()
            await interaction.followup.send(
                view=view, ephemeral=True, **({'files': files} if files else {}))
            return
        await interaction.response.defer()
        result = asyncio.ensure_future(build())
        if meanwhile:
            turn.building = result
            if not (await asyncio.wait({result}, timeout=PATIENCE))[0]:
                await update(*await meanwhile())
        await update(*await result)
    except asyncio.CancelledError:
        if not turn.replaced:
            raise
    except Exception as e:
        log_error("updating stats view", e)
        try:
            await interaction.followup.send(
                "Couldn't update the chart. Try again in a moment.", ephemeral=True)
        except discord.HTTPException:
            pass
    finally:
        if message:
            turn.end(message.id)


async def post(send, build: Builder, meanwhile: Optional[Builder] = None) -> discord.Message:
    """Post the message ``build`` produces with ``send``. As in ``show``, a slow
    one comes with ``meanwhile``: that is posted first and turns into the other,
    unless somebody uses one of its controls before then."""
    result = asyncio.ensure_future(build())
    try:
        first = result
        if meanwhile and not (await asyncio.wait({result}, timeout=PATIENCE))[0]:
            first = asyncio.ensure_future(meanwhile())
        view, files = await first
        message = await send(view=view, **({'files': files} if files else {}))
        if first is result:
            return message
    except BaseException:
        result.cancel()
        raise
    turn = Turn()
    turn.take(message.id)
    turn.building = result
    try:
        view, files = await result
        if not turn.replaced:
            await message.edit(view=view, attachments=files)
    except asyncio.CancelledError:
        if not turn.replaced:
            raise
    except Exception as e:
        log_error("finishing a card", e)
    finally:
        turn.end(message.id)
    return message


async def apply_state(interaction: discord.Interaction, state: TrendState,
                      force_sync: bool = False) -> None:
    """Show ``state`` in response to a trends control."""
    await show(interaction, lambda: build_trend_message(
        state, interaction.guild, interaction.client, sync=True, force_sync=force_sync))


class StatSelect(discord.ui.DynamicItem[discord.ui.Select],
                 template=r'shooty:trend:s:' + _STATE_RE):
    def __init__(self, state: TrendState) -> None:
        self.state = state
        super().__init__(discord.ui.Select(
            custom_id=f"shooty:trend:s:{state.encode()}",
            placeholder="Stat",
            options=[discord.SelectOption(label=s.label, value=s.key,
                                          description=s.description,
                                          default=(s.key == state.stat))
                     for s in trends.STATS.values()],
        ))

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(TrendState.decode(match))

    async def callback(self, interaction: discord.Interaction) -> None:
        values = (interaction.data or {}).get('values') or []
        stat = values[0] if values and values[0] in trends.STATS else self.state.stat
        await apply_state(interaction, self.state._replace(stat=stat))


class ModeSelect(discord.ui.DynamicItem[discord.ui.Select],
                 template=r'shooty:trend:m:' + _STATE_RE):
    def __init__(self, state: TrendState) -> None:
        self.state = state
        super().__init__(discord.ui.Select(
            custom_id=f"shooty:trend:m:{state.encode()}",
            placeholder="Game modes",
            min_values=1,
            max_values=len(_MODE_ORDER),
            options=[discord.SelectOption(label=trends.MODES[m], value=m,
                                          default=(m in state.modes))
                     for m in _MODE_ORDER],
        ))

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(TrendState.decode(match))

    async def callback(self, interaction: discord.Interaction) -> None:
        values = (interaction.data or {}).get('values') or []
        # Keep the canonical order so a mode's line and summary position are
        # stable however the options were ticked.
        modes = tuple(m for m in _MODE_ORDER if m in values) or self.state.modes
        await apply_state(interaction, self.state._replace(modes=modes))


class PlayerSelect(discord.ui.DynamicItem[discord.ui.UserSelect],
                   template=r'shooty:trend:u:' + _STATE_RE):
    def __init__(self, state: TrendState) -> None:
        self.state = state
        super().__init__(discord.ui.UserSelect(
            custom_id=f"shooty:trend:u:{state.encode()}",
            placeholder="Player",
            default_values=[discord.Object(id=state.target_id)],
        ))

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(TrendState.decode(match))

    async def callback(self, interaction: discord.Interaction) -> None:
        values = (interaction.data or {}).get('values') or []
        try:
            target = int(values[0]) if values else self.state.target_id
        except (TypeError, ValueError):
            target = self.state.target_id
        await apply_state(interaction, self.state._replace(target_id=target))


# Button kinds: g = granularity, r = range, f = refresh from the API.
_BUTTON_LABELS = {
    'g': trends.GRANULARITIES,
    'r': {key: label for key, (label, _) in trends.RANGES.items()},
}


class TrendButton(discord.ui.DynamicItem[discord.ui.Button],
                  template=r'shooty:trend:(?P<kind>[grf])-(?P<value>\w+):' + _STATE_RE):
    def __init__(self, state: TrendState, kind: str, value: str) -> None:
        self.state = state
        self.kind = kind
        self.value = value
        if kind == 'f':
            button = discord.ui.Button(label="Refresh", emoji="🔄",
                                       style=discord.ButtonStyle.secondary)
        else:
            current = state.granularity if kind == 'g' else state.range
            selected = value == current
            button = discord.ui.Button(
                label=_BUTTON_LABELS[kind].get(value, value),
                style=(discord.ButtonStyle.primary if selected
                       else discord.ButtonStyle.secondary),
                # The active choice is shown, not clickable.
                disabled=selected)
        button.custom_id = f"shooty:trend:{kind}-{value}:{state.encode()}"
        super().__init__(button)

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(TrendState.decode(match), match['kind'], match['value'])

    async def callback(self, interaction: discord.Interaction) -> None:
        state = self.state
        if self.kind == 'g' and self.value in trends.GRANULARITIES:
            state = state._replace(granularity=self.value)
        elif self.kind == 'r' and self.value in trends.RANGES:
            state = state._replace(range=self.value)
        await apply_state(interaction, state, force_sync=(self.kind == 'f'))


DYNAMIC_ITEMS = (StatSelect, ModeSelect, PlayerSelect, TrendButton)

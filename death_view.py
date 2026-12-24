"""Where a player keeps dying, as a part of their private cards.

``My review`` has it for the map that was just played (``coach_view``) and the page
``My maps`` for any (``maps_view``). Both only when something stands out: see
``death_spots`` for when it does, and ``death_map`` for the picture.
"""

import asyncio
import threading
from collections import OrderedDict
from datetime import datetime
from typing import Collection, List, Mapping, NamedTuple, Optional, Tuple

import discord

import chart_runtime
import death_map
import replay_store
from card_art import Art
from database import database_manager
from death_spots import Battles, Fight, Found
from match_card import printable
from position_geometry import geometry_cache
from replay_assets import assets
from replay_ground import Ground
from replay_view import _plain
from round_replay import clock
from trend_view import _timezone

PICTURE = "deaths.jpg"
KEPT = 3                        # maps whose games stay in memory

_battles: 'OrderedDict[str, Tuple[List[str], Battles]]' = OrderedDict()
_reading = threading.Lock()


class Habits(NamedTuple):
    """What stands out about a player on a map, and the games it was looked for in."""
    map: str
    found: Found
    battles: Battles

    @property
    def any(self) -> bool:
        return bool(self.found.habit or self.found.own)


def _battles_on(name: str) -> Optional[Battles]:
    """Every saved ranked game on a map, or None without its picture or the names of
    its places. Read again only after another game there. Blocking."""
    with _reading:
        matches = replay_store.ranked_on(database_manager, name)
        kept = _battles.pop(name, None)
        if kept is None or kept[0] != matches:
            art = assets.map_art(name)
            callouts = next((m['callouts'] for m in geometry_cache.snapshot()['maps']
                             if m['displayName'] == name), None)
            if art is None or not callouts:
                return None
            replays = ((match, replay_store.load(database_manager, match)) for match in matches)
            kept = matches, Battles([r for r in replays if r[1]], Ground(art), callouts)
        _battles[name] = kept
        while len(_battles) > KEPT:
            _battles.popitem(last=False)
        return kept[1]


def habits(name: str, puuids: Collection[str]) -> Optional[Habits]:
    """What stands out on a map about whoever has these accounts, or None while there
    is no picture of it. Blocking."""
    battles = _battles_on(name)
    return Habits(name, battles.of(puuids), battles) if battles else None


def rounds(shown: Habits, first: str, limit: int, without: Collection[Tuple[str, int]] = ()
           ) -> List[Fight]:
    """Deaths of the habit to watch, a round each: those of the match ``first`` before
    the newest others."""
    newest = {(f.match, f.round): f for f in reversed(shown.found.habit.deaths)
              if (f.match, f.round) not in without} if shown.found.habit else {}
    return sorted(newest.values(), key=lambda f: f.match != first)[:limit]


def about(shown: Habits, death: Fight, played: Mapping[str, datetime], here: str = "") -> str:
    """What to say next to a round, with the day unless it is of the match ``here``.
    ``played`` has when each was."""
    at = played.get(death.match)
    day = at.astimezone(_timezone()) if at and death.match != here else None
    where, _ = shown.battles.named([death.shot_from])
    return (f"🔍 **{f'{day:%b} {day.day}, round' if day else 'Round'} {death.round}, "
            f"{clock(death.t)}**, {'won' if death.won else 'lost'}\n"
            f"{death.weapon or 'Killed'} from {where}{', alone' if death.alone else ''}.")


async def picture(shown: Habits, player: str) -> Tuple[discord.ui.MediaGallery, discord.File]:
    """For a card about ``player``."""
    name, (where, found, battles) = printable(player) or "This player", shown
    art = await asyncio.to_thread(Art(agents=[found.agent]).fetch, assets)
    drawn = await chart_runtime.render_cached(
        ('deaths', where, name, found), death_map.render, found, battles, name, art)
    return (discord.ui.MediaGallery(discord.MediaGalleryItem(
        f"attachment://{PICTURE}",
        description=death_map.in_words(found, battles, player, where)[:1024])),
        discord.File(drawn, filename=PICTURE))


def headline(shown: Habits, match_id: str) -> str:
    """The habit in a line for the review of a match, and something to think about."""
    habit = shown.found.habit
    again = sum(f.match == match_id for f in habit.deaths)
    return (f"**Keeps dying in {_plain(habit.name)}.** "
            + {0: "Not once this game.", 1: "Once more this game.", 2: "Twice more this game."}.get(
                again, f"{again} more times this game.")
            + f"\n-# {question(shown.found)}")


def question(found: Found) -> str:
    deaths = found.habit.deaths
    if sum(f.alone for f in deaths) >= death_map.MOSTLY * len(deaths):
        return "Who could be close enough to trade there?"
    return ("Is there another way in?" if found.habit.side == "atk" else
            "Where else could that be held from?")

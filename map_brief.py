"""What to know about a map before a game there: everybody's numbers and the squad's.

``build`` makes the brief for the people about to play, from what is on disk.
``warm`` gets what everybody's games say about some maps if that isn't there yet, and
``keep_fresh`` does it for all the maps being played, a few files a day.
"""

import asyncio
import math
from collections import Counter
from io import BytesIO
from typing import Any, Dict, List, NamedTuple, Optional, Sequence

import discord

import chart_runtime
import map_card
import replay_store
from database import database_manager
from map_facts import (ATTACK, CAREFUL, DEFENSE, Everybody, Hold, Line, Ours, Places, brief, games,
                       percent, plan)
from position_geometry import geometry_cache
from replay_assets import MAP_PIXELS, assets
from replay_ground import CELL, Ground, ground_for
from utils import log_error
from vstats import CELLS, GENERAL, about, code_of, everyone, tier_of

GAMES = 40                      # the newest ones on a map count; people change
LATELY = 60                     # games, whose maps are being played
RANKS_FROM = 10                 # games, for how good the squad is


class Known(NamedTuple):
    """All there is to say about one map. Its places are in the pixels of its art."""
    name: str
    ground: Ground
    places: Places
    ours: Ours
    everybody: Everybody
    heat: Dict[str, bytes]      # by side: where everybody dies early, as a picture


# ---------------------------------------------------------------------------
# What is known
# ---------------------------------------------------------------------------

def _entry(name: str) -> Optional[Dict[str, Any]]:
    return next((m for m in geometry_cache.snapshot()["maps"] if m["displayName"] == name), None)


def tier(puuids: Sequence[str]) -> str:
    """The group of ranks most of the squad's games are in."""
    puuids, found = set(puuids), Counter()
    for match_id, _ in replay_store.played(database_manager, list(puuids))[:RANKS_FROM]:
        replay = replay_store.load(database_manager, match_id)
        found.update(tier_of(line.get("rank")) for player, line
                     in zip(replay["players"], replay["totals"]) if player[0] in puuids)
    found.pop(None, None)
    return found.most_common(1)[0][0] if found else "mid"


def _hottest(heat: bytes, places: Places, pixels: int) -> str:
    """The place with the most of a heat map in it."""
    from PIL import Image
    values = Image.open(BytesIO(heat)).load()
    sums: Counter = Counter()
    for x in range(CELLS):
        for y in range(CELLS):
            if values[x, y]:
                sums[places.name(((x + .5) * pixels / CELLS, (y + .5) * pixels / CELLS))] += values[x, y]
    return sums.most_common(1)[0][0]


def _hold(cells: Sequence[int], places: Places) -> Hold:
    size = MAP_PIXELS / CELLS
    spots = [(size * (x + .5), size * (y + .5)) for x, y in zip(cells[::2], cells[1::2])]
    middle = tuple(sum(side) / len(spots) for side in zip(*spots))
    at = min(spots, key=lambda spot: math.dist(spot, middle))
    return Hold(places.name(at), at, tuple(spots), size)


def known(name: str, puuids: Sequence[str], least: int, replays=None) -> Optional[Known]:
    """What ``puuids`` did on a map with at least that many of them together, or only in
    these ``replays``, and what everybody does there. None without the map. Blocking."""
    entry, ground = _entry(name), ground_for(name, assets)
    if entry is None or ground is None:
        return None
    code, ranks = code_of(entry["mapUrl"]), tier(puuids)
    places = Places(entry["callouts"], ground.place, everyone.spots(code))
    if replays is None:
        there = [match_id for match_id, where
                 in replay_store.played(database_manager, puuids, least) if where == name]
        replays = [replay_store.load(database_manager, match_id) for match_id in there[:GAMES]]
    ours = games(replays, puuids, places)
    heat = {side: picture for side in (ATTACK, DEFENSE)
            for picture in [everyone.falls(code, side, ranks)] if picture}
    seen = {p[1] for replay in replays for p in replay["players"]}
    wins = everyone.agents(code, ranks)
    return Known(name, ground, places, ours, Everybody(
        everyone.attack(code, ranks), everyone.plants(code, ranks),
        {side: [_hold(cells, places) for _, cells in found] for side in (ATTACK, DEFENSE)
         for found in [everyone.holds(code, side, ranks)] if found},
        {side: _hottest(picture, places, MAP_PIXELS) for side, picture in heat.items()},
        {agent: wins[key] for agent in seen for key in [assets.agent_id(agent)] if key in wins}), heat)


# ---------------------------------------------------------------------------
# The brief
# ---------------------------------------------------------------------------

class Brief(NamedTuple):
    """A map's brief as a picture and in words."""
    picture: bytes
    title: str
    lines: Sequence[Line]

    def file(self) -> discord.File:
        return discord.File(BytesIO(self.picture), "map.jpg")

    def in_words(self) -> str:
        said = [f"**{self.title}**"]
        for line in self.lines:
            said.append(f"{line.side.capitalize()}: {line.title}. {'. '.join(line.words)}.")
        return "\n".join(said)

    @property
    def alt(self) -> str:
        return self.in_words().replace("**", "")[:1024]


async def _draw(found: Known, said: Sequence[Line], played: str) -> Optional[Brief]:
    if not said:
        return None
    marks = []
    for line in said:
        falls = [fall for fall in found.ours.halves[line.side].falls
                 if line.kind == CAREFUL and fall.place == line.place]
        inside = [fall.at for fall in falls] + [
            spot for hold in found.everybody.holds.get(line.side, ()) if hold.at == line.at
            for spot in hold.spots]
        marks.append(map_card.Mark(
            found.places.cells(line.place, found.ground.walk, CELL, inside) if line.place else frozenset(),
            tuple((fall.shot or fall.at, fall.at) for fall in falls)))
    sheet = map_card.Sheet(found.name, played, tuple(said), tuple(marks),
                           tuple(found.places.sites.items()))
    picture = await chart_runtime.render_cached(("map", sheet), map_card.render, sheet, found.ground)
    return Brief(picture.getvalue(), f"{found.name}: {played}", said)


async def draw(found: Known, together: bool) -> Optional[Brief]:
    """The brief of what is known, or None when that says nothing."""
    ours = found.ours
    return await _draw(found, brief(ours, found.everybody, found.places),
                       f"{ours.won} of {ours.games} won{' together' if together else ''}"
                       if ours.games else "No games there yet")


async def draw_side(found: Known, side: str) -> Optional[Brief]:
    """The plan for one side of the map, or None without one."""
    half = found.ours.halves[side]
    return await _draw(found, plan(found.ours, found.everybody, found.places, side),
                       f"{percent(half.won / half.rounds)} of {half.rounds} rounds won"
                       if half.rounds else "No rounds there yet")


async def look_back(replay: Dict[str, Any], team: str) -> BytesIO:
    """One match on its map: what a team made of the spike, and where it died early."""
    puuids = [p[0] for p in replay["players"] if p[2] == team]
    found = await asyncio.to_thread(known, replay["map"], puuids, 1, [replay])
    if found is None:
        raise LookupError(f"nothing is known about the map {replay['map']}")
    ours, planted = found.ours.halves, []
    for title, side in (("We planted", ATTACK), ("They planted", DEFENSE)):
        sites = []
        for name in sorted(found.places.sites):
            rounds = tuple((p.round, p.won) for p in ours[side].plants if p.site == name)
            after = found.everybody.plants.get(name)
            if rounds:
                sites.append(map_card.Site(name, rounds, after and (
                    after[1] if side == ATTACK else 1 - after[1])))
        planted.append((title, tuple(sites)))
    falls = [fall for half in ours.values() for fall in half.falls]
    early = [f"{len(falls) or 'None'} in the first 10 seconds"]
    place, count = Counter(f.place for f in falls).most_common(1)[0] if falls else ("", 0)
    if count > 1:
        early.append(f"{count} in {place}")
    match = map_card.Match(tuple(planted), tuple(early), tuple((f.shot or f.at, f.at) for f in falls),
                           tuple(found.places.sites.items()))
    return await chart_runtime.render_cached(("look back", found.name, match), map_card.render_match,
                                             match, found.ground)


def accounts(members: Sequence[Any]) -> List[List[str]]:
    """The PUUIDs of each of these people who has linked an account."""
    links = database_manager.get_linked_accounts(list(database_manager.get_linked_puuids()))
    found = ([link["puuid"] for link in links if int(link["discord_id"]) == member.id]
             for member in members)
    return [puuids for puuids in found if puuids]


async def build(map_name: str, members: Sequence[Any], bot) -> Optional[Brief]:
    """What these Discord members should know about a map before they play it. None
    when there is nothing worth saying. It asks nobody for anything: see ``warm``."""
    people = await asyncio.to_thread(accounts, members)
    if not people:
        return None
    least = min(2, len(people))
    found = await asyncio.to_thread(known, map_name, sum(people, []), least)
    return await draw(found, least > 1) if found else None


# ---------------------------------------------------------------------------
# Getting everybody's numbers
# ---------------------------------------------------------------------------

def _refresh(maps: Optional[Sequence[str]], renew: bool) -> None:
    puuids = list(database_manager.get_linked_puuids())
    if not puuids:
        return
    geometry_cache.refresh()
    if maps is None:
        maps = dict.fromkeys(where for _, where in
                             replay_store.played(database_manager, puuids)[:LATELY])
    ranks, things = tier(puuids), list(GENERAL)
    for name in maps:
        entry = _entry(name)
        if entry:
            def art(name=name):
                found = assets.map_art(name)
                return found and found.image
            things += about(code_of(entry["mapUrl"]), ranks, art)
    if everyone.due(things, renew):
        act = replay_store.newest_act(database_manager)
        if act:
            everyone.refresh(act, things, renew)


async def warm(maps: Sequence[str]) -> None:
    """Get what everybody's games say about these maps, if it isn't here yet: about a
    second for each of up to twelve files. Never raises."""
    try:
        await asyncio.to_thread(_refresh, maps, False)
    except Exception as e:
        log_error("getting everybody's numbers for a map", e)


async def keep_fresh() -> None:
    """The same for all maps the squad has played lately, and the oldest anew."""
    await asyncio.to_thread(_refresh, None, True)

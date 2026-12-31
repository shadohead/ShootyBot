"""Fills the video library with past matches while nothing else goes on.

It works from the newest match back, one at a time and only with what is saved
here, and stops where the library is full. Everything it asks of the studio
waits for whatever else is asked for. A match somebody restarted the bot in the
middle of is picked up here too, since its remaining rounds are simply missing.
"""

import asyncio
import logging
import time
from typing import Dict, List, NamedTuple, Optional

import discord

import replay_store
import replay_video
import stage_video
from database import database_manager
from replay_library import title
from replay_studio import IDLE, Studio, studio
from replay_view import cast_for
from round_replay import Cast, Story, tell
from utils import log_error
from valorant_client import valorant_client

ROUND_BYTES = 1_500_000         # about what one on the map takes, to see if a match still fits
TOGETHER = 2                    # linked players here who make it this server's match
RETRY_SECONDS = 86_400          # before trying a match again that couldn't be made


class Wanted(NamedTuple):
    number: int
    cast: Cast


class Filler:
    def __init__(self, client: discord.Client, makers: Optional[Studio] = None) -> None:
        self._client = client
        self._studio = makers or studio
        self._gave_up: Dict[str, float] = {}

    def _busy(self) -> bool:
        """On a small machine drawing would be felt by whoever is playing."""
        return self._studio.workers == 1 and self._client.count_active_sessions() > 0

    def _casts(self, replay: dict) -> List[Cast]:
        """The match as each server with somebody from it sees it, the servers
        it belongs to first. Two servers with the same names count once."""
        linked = {a['puuid']: a['discord_id'] for a in database_manager.get_linked_accounts(
            [p[0] for p in replay['players']])}
        found = []
        for guild in self._client.guilds:
            here = sum(guild.get_member(uid) is not None for uid in set(linked.values()))
            if here:
                found.append((here >= TOGETHER, cast_for(replay, guild, self._client)))
        return found

    def _look(self, match_id: str):
        """What is missing for a match: (replay, wanted videos), or None when it
        can't be told without asking Henrik. Runs in a thread."""
        replay = replay_store.saved(database_manager, match_id,
                                    valorant_client._attacking_team_by_round)
        if replay is None:
            return None
        numbers = [n for n, r in enumerate(replay['rounds'], 1) if r['e']]
        casts = self._casts(replay)
        known, missing = set(), {}
        for ours, cast in casts:
            for number in numbers:
                name = title(match_id, number, cast)
                if ours and name not in known and not self._studio.library.has(match_id, name):
                    missing[name] = Wanted(number, cast)
                known.add(name)
        if any(ours for ours, _ in casts):
            # Names change; what was made for the old ones only takes up room.
            self._studio.library.keep_only(match_id, known)
        return replay, list(missing.values())

    async def _make(self, match_id: str, start: float, replay: dict,
                    wanted: List[Wanted]) -> Optional[int]:
        """Make the missing videos, a few at a time. How many it made, or None
        when it had to stop for a session."""
        made, step = 0, self._studio.idle_workers
        for at in range(0, len(wanted), step):
            if self._busy():
                return None
            stories: List[Story] = [tell(replay, w.number, w.cast) for w in wanted[at:at + step]]
            videos = await asyncio.gather(*(
                self._studio.video(match_id, replay, story, w.cast, IDLE, used=start)
                for story, w in zip(stories, wanted[at:at + step])))
            made += sum(video is not None for video in videos)
        return made

    async def fill(self) -> int:
        """One pass over the saved matches. Returns how many videos it made."""
        if not replay_video.available():
            return 0
        total = matches = 0
        for match_id, start in await asyncio.to_thread(replay_store.newest, database_manager):
            if self._busy():
                break
            if time.monotonic() < self._gave_up.get(match_id, 0):
                continue
            made, wanted = 0, None
            try:
                found = await asyncio.to_thread(self._look, match_id)
                if found:
                    replay, wanted = found
                    each = (stage_video.MAX_BYTES if stage_video.available(replay['map'])
                            else ROUND_BYTES)
                    if wanted and not await asyncio.to_thread(
                            self._studio.library.fits, len(wanted) * each, start):
                        break           # and everything after it is older still
                    made = await self._make(match_id, start, replay, wanted)
                    if made is None:
                        break
            except Exception as e:
                log_error("filling the video library", e)
            if wanted is None or made < len(wanted):
                self._gave_up[match_id] = time.monotonic() + RETRY_SECONDS
            total += made
            matches += made > 0
        if total:
            logging.info(f"Made {total} round videos of {matches} saved matches")
        return total

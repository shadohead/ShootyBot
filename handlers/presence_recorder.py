"""Notes every new kind of Valorant presence, to find out what it can tell."""

import asyncio
import logging
from typing import Dict, Set

from discord.ext import commands

import presence_notes
from database import database_manager
from utils import log_error


class PresenceRecorder(commands.Cog):
    def __init__(self) -> None:
        self._noted: Dict[str, int] = {}            # kind to how many people, as saved
        self._people: Dict[str, Set[int]] = {}      # who that was since the start, never saved

    async def cog_load(self) -> None:
        self._noted = await asyncio.to_thread(presence_notes.load, database_manager)

    @commands.Cog.listener()
    async def on_presence_update(self, before, after) -> None:
        """Comes with every round a player's Discord shows, and once per server."""
        if after.bot:
            return
        for note in presence_notes.describe(after):
            count = self._noted.get(note.kind)
            if count is None and len(self._noted) >= presence_notes.MAX_NOTES:
                continue
            people = self._people.setdefault(note.kind, set())
            people.add(after.id)
            if len(people) <= (count or 0):
                continue
            self._noted[note.kind] = len(people)
            if count is None:
                logging.info(f"New kind of Valorant presence: {note.example}")
            try:
                await asyncio.to_thread(presence_notes.save, database_manager, note, len(people))
            except Exception as e:
                log_error("noting a presence", e)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(PresenceRecorder())

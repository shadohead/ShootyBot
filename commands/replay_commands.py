"""``/shootymatch``: a match with everything that was posted about it, and the
background job that makes the videos of past matches."""

import asyncio
from typing import List, Optional, Tuple

import discord
from discord import app_commands
from discord.ext import commands, tasks

import config
import trends
from base_commands import BaseCommandCog
from database import database_manager
from match_tracker import get_match_tracker
from replay_filler import Filler
from replay_posts import find_rounds, finish, follow, recap_view, thread_deleted
from replay_studio import studio
from round_replay import ROUND_MODES
from trend_view import load_player_data, missing_history_text
from utils import SEND_ERRORS
from valorant_client import valorant_client

_SETTLE_SECONDS = 60            # after connecting, before going back to older matches


class ReplayCommands(BaseCommandCog):
    """Matches and their rounds."""

    async def cog_load(self) -> None:
        await super().cog_load()
        self.filler = Filler(self.bot)
        self.finish_threads.start()
        self.fill_library.start()

    async def cog_unload(self) -> None:
        self.finish_threads.cancel()
        self.fill_library.cancel()
        await studio.close()
        await super().cog_unload()

    @tasks.loop(minutes=10)
    async def finish_threads(self) -> None:
        """Go on with what a restart or a lost connection cut short. Apart from
        the library, which can take hours to fill."""
        try:
            await finish(self.bot)
        except Exception as e:
            self.logger.error(f"Error finishing the threads of matches: {e}")

    @tasks.loop(minutes=20)
    async def fill_library(self) -> None:
        """Make the videos of older matches."""
        try:
            if config.REPLAY_VIDEOS_GB > 0:
                await self.filler.fill()
        except Exception as e:
            self.logger.error(f"Error making missing videos: {e}")

    @finish_threads.before_loop
    @fill_library.before_loop
    async def _settle(self) -> None:
        await self.bot.wait_until_ready()
        await asyncio.sleep(_SETTLE_SECONDS)

    @commands.Cog.listener()
    async def on_raw_thread_delete(self, payload: discord.RawThreadDeleteEvent) -> None:
        await thread_deleted(payload.thread_id, self.bot.get_channel(payload.parent_id))

    @commands.hybrid_command(
        name="shootymatch",
        aliases=["shootylastmatch", "shootyreplay"],
        description="Bring back a match: its card, and a video of every round"
    )
    @app_commands.describe(
        member="Whose match (default: yours)",
        games_ago="0 is the latest match, 1 the one before it, and so on",
    )
    @commands.guild_only()
    async def match(self, ctx: commands.Context, member: Optional[discord.Member] = None,
                    games_ago: commands.Range[int, 0, 50] = 0) -> None:
        """Post a match as it was posted when it ended. Its rounds are posted
        only once: if they have a thread here, the recap leads there."""
        try:
            await self.defer_if_slash(ctx)
            name, matches, missing = await self._matches(ctx, member)
            if missing:
                await self.send_error_embed(ctx, "No matches", missing)
                return
            if games_ago >= len(matches):
                await self.send_error_embed(
                    ctx, "No such match",
                    f"{name} has {len(matches)} saved "
                    f"{'match' if len(matches) == 1 else 'matches'} with rounds.")
                return
            match_id = matches[games_ago]
            recap, link = await asyncio.gather(
                get_match_tracker(self.bot).recap_of(ctx.guild, match_id),
                find_rounds(match_id, ctx.guild))
            if recap is None:
                await self.send_error_embed(ctx, "No details", "Valorant's match details "
                                            "couldn't be loaded. Try again in a moment.")
                return
            sent = await ctx.send(**{**recap.message(), 'view': recap_view(match_id, link)})
            if link is None:
                # The answer to a slash command can't get a thread, so take the
                # message as anyone else would see it.
                try:
                    seen = await ctx.channel.fetch_message(sent.id)
                except SEND_ERRORS as e:        # its button is still there to open them
                    self.logger.warning(f"No rounds under a match in {ctx.channel}: {e}")
                    return
                await follow([seen], match_id, ctx.guild, self.bot)
        except Exception as e:
            self.logger.error(f"Error in shootymatch command: {e}")
            await self.send_error_embed(ctx, "Error Opening Match", str(e))

    async def _matches(self, ctx: commands.Context, member: Optional[discord.Member]
                       ) -> Tuple[str, List[str], Optional[str]]:
        """(whose they are, match ids from the newest, what to say when there are
        none). Someone without an account gets the server's matches."""
        target = member or ctx.author
        data = await load_player_data(target.id, ctx.guild, self.bot)
        name, rows, missing = data.name, data.rows, missing_history_text(data)
        if missing and not member and not data.accounts:
            puuids = [a['puuid'] for m in ctx.guild.members if not m.bot
                      for a in valorant_client.get_all_linked_accounts(m.id) if a.get('puuid')]
            rows = database_manager.get_trend_rows(puuids) if puuids else []
            name, missing = "This server", missing if not rows else None
        return name, list(dict.fromkeys(
            r['match_id'] for r in reversed(rows)
            if trends.normalize_mode(r.get('mode')) in ROUND_MODES)), missing


async def setup(bot: commands.Bot) -> None:
    """Setup function for the cog."""
    await bot.add_cog(ReplayCommands(bot))

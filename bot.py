import logging
import sys
import os
import time
from logging.handlers import RotatingFileHandler
from typing import Dict, List, Optional
import discord
from discord.ext import commands, tasks
import asyncio

import chart_runtime
from channel_game import channel_games
from config import BOT_TOKEN, COMMAND_PREFIX, LOG_LEVEL, MESSAGES, APP_VERSION
from context_manager import context_manager
from database import database_manager
from handlers.reaction_handler import restore_party_state_from_reactions
from match_tracker import MatchTracker
from night_recaps import NightRecaps
from coach_view import DYNAMIC_ITEMS as COACH_DYNAMIC_ITEMS
from accounts_view import DYNAMIC_ITEMS as ACCOUNT_DYNAMIC_ITEMS
from games_view import DYNAMIC_ITEMS as GAMES_DYNAMIC_ITEMS
from live_view import DYNAMIC_ITEMS as LIVE_DYNAMIC_ITEMS
from maps_view import DYNAMIC_ITEMS as MAPS_DYNAMIC_ITEMS
from our_maps_view import DYNAMIC_ITEMS as OUR_MAPS_DYNAMIC_ITEMS
from menu import DYNAMIC_ITEMS as MENU_DYNAMIC_ITEMS, menu_opener
from match_view import DYNAMIC_ITEMS as MATCH_DYNAMIC_ITEMS
from chart_runtime import warm_up as warm_up_charts
from faceoff_view import DYNAMIC_ITEMS as FACEOFF_DYNAMIC_ITEMS
from insight_view import DYNAMIC_ITEMS as INSIGHT_DYNAMIC_ITEMS
from player_view import DYNAMIC_ITEMS as PLAYER_DYNAMIC_ITEMS
from queue_view import DYNAMIC_ITEMS as QUEUE_DYNAMIC_ITEMS
from replay_posts import DYNAMIC_ITEMS as REPLAY_DYNAMIC_ITEMS
from session_view import DYNAMIC_ITEMS as SESSION_DYNAMIC_ITEMS
from setup_view import DYNAMIC_ITEMS as SETUP_DYNAMIC_ITEMS
from stack_view import DYNAMIC_ITEMS as STACK_DYNAMIC_ITEMS
from trend_view import DYNAMIC_ITEMS as TREND_DYNAMIC_ITEMS
from utils import log_error
from valorant_view import DYNAMIC_ITEMS as VALORANT_DYNAMIC_ITEMS
from year_view import DYNAMIC_ITEMS as YEAR_DYNAMIC_ITEMS


class ShootyBot(commands.Bot):
    """Main bot class for ShootyBot."""

    def __init__(self):
        # Set up intents
        intents = discord.Intents.all()
        intents.members = True

        # Initialize bot
        super().__init__(
            command_prefix=COMMAND_PREFIX,
            intents=intents,
            help_command=None,  # We use custom help
        )

        self.nights = NightRecaps(self)
        self.match_tracker: Optional[MatchTracker] = None
        self._cogs_loaded: bool = False
        self._party_state_restored: bool = False
        # Create asyncio primitives on the running loop (Pi uses Python 3.9).
        self._ready_lock = None
        self._party_state_ready = None
        # What the status line last said, so clicks don't resend the same one.
        self._presence_name: Optional[str] = None
        self.health_check_file = ".bot_health"
        # Marker read by the auto-updater (run_python_script.sh) so it can defer
        # a restart while a session is in progress and not interrupt players.
        self.active_session_file = ".active_session"

    def count_active_sessions(self) -> int:
        """Count channels whose stack is actually mid-session.

        Used to decide whether an auto-update may restart now. Only stacks that
        are playing Valorant count (see ``MatchTracker.is_stack_in_progress``): a
        queue for something else, one that is just gathering, or one that was
        abandoned without playing loses nothing on a restart, and counting it
        would wedge the update guard for as long as the queue lingers. Without a
        running match tracker, fall back to counting any queue for Valorant.
        """
        return sum(self.match_tracker is None
                   or self.match_tracker.is_stack_in_progress(channel.id, context.users)
                   for guild in self.guilds for channel, context in channel_games.queues(guild))

    @tasks.loop(minutes=2)
    async def health_check_task(self) -> None:
        """Update health + active-session marker files every 2 minutes."""
        now = str(int(time.time()))
        try:
            with open(self.health_check_file, "w") as f:
                f.write(now)
        except Exception as e:
            logging.error(f"Failed to update health check file: {e}")

        # Write "<active_count> <timestamp>" so the updater can both read the
        # count and tell whether the marker is fresh (bot still alive).
        try:
            with open(self.active_session_file, "w") as f:
                f.write(f"{self.count_active_sessions()} {now}")
        except Exception as e:
            logging.error(f"Failed to update active-session file: {e}")

        # Nobody has to do anything for a queue to be too old to count.
        await self.update_status_with_queue_count()

    @health_check_task.before_loop
    async def before_health_check(self) -> None:
        """Wait until bot is ready before starting health checks."""
        await self.wait_until_ready()

    @tasks.loop(hours=6)
    async def storage_monitoring_task(self) -> None:
        """Monitor storage usage and log statistics every 6 hours."""
        try:
            stats = database_manager.get_henrik_storage_stats()
            logging.info(
                f"📊 Henrik storage: {stats['stored_matches']} matches, "
                f"{stats['stored_accounts']} accounts "
                f"({stats['matches_size_mb'] + stats['accounts_size_mb']:.1f}MB total)"
            )

        except Exception as e:
            logging.error(f"Failed to monitor storage: {e}")

    @storage_monitoring_task.before_loop
    async def before_storage_monitoring(self) -> None:
        """Wait until bot is ready before starting storage monitoring."""
        await self.wait_until_ready()

    def setup_logging(self) -> None:
        """Configure logging with proper formatting."""
        log_format = "%(asctime)s - %(name)s - %(levelname)s - %(message)s"
        logging.basicConfig(
            level=getattr(logging, LOG_LEVEL.upper()),
            format=log_format,
            handlers=[
                logging.StreamHandler(sys.stdout),
                RotatingFileHandler("shooty_bot.log", maxBytes=10_000_000, backupCount=1,
                                    encoding="utf-8"),
            ],
            force=True,
        )

        # Reduce Discord.py logging verbosity
        discord_logger = logging.getLogger("discord")
        discord_logger.setLevel(logging.INFO)

    async def setup_hook(self) -> None:
        """Called when bot is setting up."""
        self._ready_lock = asyncio.Lock()
        self._party_state_ready = asyncio.Event()
        await self.load_cogs()
        # Every control carries all of its state in its custom id, so what was
        # posted before a restart still works after it.
        self.add_dynamic_items(
            *MENU_DYNAMIC_ITEMS, *QUEUE_DYNAMIC_ITEMS, *SETUP_DYNAMIC_ITEMS,
            *VALORANT_DYNAMIC_ITEMS, *ACCOUNT_DYNAMIC_ITEMS, *PLAYER_DYNAMIC_ITEMS,
            *GAMES_DYNAMIC_ITEMS, *MAPS_DYNAMIC_ITEMS, *MATCH_DYNAMIC_ITEMS, *TREND_DYNAMIC_ITEMS,
            *INSIGHT_DYNAMIC_ITEMS, *STACK_DYNAMIC_ITEMS, *REPLAY_DYNAMIC_ITEMS,
            *COACH_DYNAMIC_ITEMS, *SESSION_DYNAMIC_ITEMS, *YEAR_DYNAMIC_ITEMS,
            *FACEOFF_DYNAMIC_ITEMS, *OUR_MAPS_DYNAMIC_ITEMS, *LIVE_DYNAMIC_ITEMS)
        # Finish warming the shared Agg renderer before accepting interactions.
        try:
            await chart_runtime.render(warm_up_charts)
        except Exception as e:
            log_error("warming chart renderer", e)

    async def on_ready(self) -> None:
        # READY can recur after a gateway reconnect. Never rebuild live state
        # or start a second tracker on an already initialized bot.
        if self._ready_lock is None:
            self._ready_lock = asyncio.Lock()
        if self._party_state_ready is None:
            self._party_state_ready = asyncio.Event()
        async with self._ready_lock:
            await self._initialize_ready()

    async def _initialize_ready(self) -> None:
        """Called when bot is ready."""
        logging.info(f"Bot logged in as {self.user} (ID: {self.user.id})")
        logging.info(f"Connected to {len(self.guilds)} guilds")
        logging.info(f"ShootyBot v{APP_VERSION} is starting up...")

        # Set bot presence. A new gateway session starts without one.
        self._presence_name = None
        await self.change_presence(
            activity=discord.Game(name=f"/shooty | v{APP_VERSION}")
        )

        # Sync commands
        await self.sync_commands()

        # Before anything asks what a channel is for.
        await channel_games.learn()

        # Recover durable queue state once, reconciling offline reactions.
        # Reconnects must preserve already-live state and tracker tasks.
        try:
            if not self._party_state_restored:
                await restore_party_state_from_reactions(self)
                self._party_state_restored = True
            await self.update_status_with_queue_count()
        except Exception as e:
            log_error("restoring party state on startup", e)
        finally:
            self._party_state_ready.set()

        # Start match tracker
        if self.match_tracker is None:
            await self.start_match_tracker()

        # Start health check task
        if not self.health_check_task.is_running():
            self.health_check_task.start()
            logging.info("💗 Health monitoring started")

        # Start storage monitoring task
        if not self.storage_monitoring_task.is_running():
            self.storage_monitoring_task.start()
            logging.info("📊 Storage monitoring started")

        logging.info("🤖 ShootyBot is fully operational!")

    async def sync_commands(self) -> None:
        """Sync slash commands to all guilds."""
        successful_syncs = 0
        failed_syncs = 0

        for guild in self.guilds:
            try:
                synced = await self.tree.sync(guild=guild)
                logging.info(f"Synced {len(synced)} commands to {guild.name}")
                successful_syncs += 1
            except Exception as e:
                log_error(f"syncing commands to {guild.name}", e)
                failed_syncs += 1

        # Also sync globally for DMs
        try:
            global_synced = await self.tree.sync()
            logging.info(f"Synced {len(global_synced)} commands globally")
        except Exception as e:
            log_error("syncing global commands", e)

        logging.info(
            f"Command sync complete: {successful_syncs} succeeded, {failed_syncs} failed"
        )

    async def start_match_tracker(self) -> None:
        """Start the Valorant match tracker."""
        try:
            self.match_tracker = MatchTracker(self, self.nights)
            self.loop.create_task(self.match_tracker.start_tracking())
            logging.info("🎯 Match tracker started successfully")
        except Exception as e:
            log_error("starting match tracker", e)
            logging.warning("Bot will continue without match tracking")

    async def update_status_with_queue_count(self) -> None:
        """Say in the bot's status how many people are queued and in voice.

        Everyone counts once, however many queues they are in, and only in queues
        that are still open to join (``ShootyContext.is_open``)."""
        try:
            coming: Dict[int, int] = {}         # everyone queued, and with how many
            for channel_id, context in context_manager.contexts.items():
                if context.is_open() and self.get_channel(channel_id):
                    for user in context.users:
                        coming[user.id] = max(coming.get(user.id, 0),
                                              1 + context.get_plus_ones(user))
            total_queued = sum(coming.values())
            # Several channels can be set to the same voice channel.
            total_voice = sum({context.voice_channel_id: context.get_voice_channel_user_count()
                               for context in context_manager.contexts.values()}.values())

            # Update status based on queue state
            if total_queued > 0:
                if total_voice > 0:
                    activity = discord.Game(
                        name=f"{total_queued} queued, {total_voice} in voice | /shooty"
                    )
                else:
                    activity = discord.Game(
                        name=f"{total_queued} queued | /shooty"
                    )
            elif total_voice > 0:
                activity = discord.Game(
                    name=f"{total_voice} in voice | /shooty"
                )
            else:
                activity = discord.Game(name=f"/shooty | v{APP_VERSION}")

            if activity.name == self._presence_name:
                return
            await self.change_presence(activity=activity)
            self._presence_name = activity.name

        except Exception as e:
            log_error("updating bot status", e)

    async def on_message(self, message: discord.Message) -> None:
        """Handle incoming messages."""
        # Ignore DMs for now
        if message.guild is None:
            return

        # Process commands first
        await self.process_commands(message)

        # Only /st and 🔄 assign the active message. Never infer it from a
        # message's content here: a /sts reply is not the queue.

    async def on_command_error(
        self, ctx: commands.Context, error: commands.CommandError
    ) -> None:
        """Global command error handler."""
        # Most commands became pages of the menu
        if isinstance(error, commands.CommandNotFound):
            if any(
                ctx.message.content.startswith(prefix) for prefix in ["$shooty", "$st"]
            ):
                await ctx.reply(view=menu_opener(MESSAGES["COMMAND_MOVED"]), mention_author=False)
            return

        # Helper function to safely send messages
        async def safe_send(message: str):
            try:
                if hasattr(ctx, 'interaction') and ctx.interaction:
                    if not ctx.interaction.response.is_done():
                        await ctx.send(message)
                else:
                    await ctx.send(message)
            except discord.HTTPException:
                pass

        # Handle missing permissions
        if isinstance(error, commands.MissingPermissions):
            await safe_send("❌ You don't have permission to use this command.")
            return

        # Handle missing required argument
        if isinstance(error, commands.MissingRequiredArgument):
            await safe_send(f"❌ Missing required argument: `{error.param.name}`")
            return

        # Handle bad argument
        if isinstance(error, commands.BadArgument):
            await safe_send(f"❌ Invalid argument: {str(error)}")
            return

        # Handle command on cooldown
        if isinstance(error, commands.CommandOnCooldown):
            await safe_send(f"⏱️ Command on cooldown. Try again in {error.retry_after:.1f}s")
            return

        # Log unhandled errors
        command_name = ctx.command.qualified_name if ctx.command else "Unknown"
        log_error(f"executing command '{command_name}'", error)

        # Send generic error message only if interaction hasn't been handled
        await safe_send("❌ An error occurred while processing this command.")

    async def load_cogs(self) -> None:
        """Load all command cogs."""
        if self._cogs_loaded:
            return

        cogs: List[str] = [
            "commands.session_commands",
            "commands.party_commands",
            "commands.admin_commands",
            "commands.menu_commands",
            "commands.faceoff_commands",
            "handlers.reaction_handler",
            "handlers.schedule",
            "handlers.queue_controls",
            "handlers.history_sync",
            "handlers.replay_jobs",
            "handlers.year_recaps",
            "handlers.presence_recorder",
            "handlers.map_numbers",
            "handlers.live_matches",
        ]

        loaded = 0
        failed = 0

        for cog in cogs:
            try:
                await self.load_extension(cog)
                logging.info(f"✅ Loaded cog: {cog}")
                loaded += 1
            except Exception as e:
                log_error(f"loading cog {cog}", e)
                failed += 1

        self._cogs_loaded = True
        logging.info(f"Cog loading complete: {loaded} loaded, {failed} failed")

        if failed > 0 and loaded == 0:
            raise RuntimeError("Failed to load any cogs")

    async def close(self) -> None:
        """Gracefully shut down the bot."""
        logging.info("Shutting down ShootyBot...")

        # Stop match tracker if running
        if self.match_tracker and hasattr(self.match_tracker, "stop_tracking"):
            self.match_tracker.stop_tracking()
            logging.info("Match tracker stopped")

        # Save any pending data
        try:
            context_manager.save_all_contexts()
            logging.info("All contexts saved")
        except Exception as e:
            log_error("saving contexts during shutdown", e)

        await super().close()
        logging.info("ShootyBot shutdown complete")


def other_instance() -> Optional[int]:
    """The process id of another bot running from this folder, if there is one.

    Other programs on the same computer can have a bot.py too, so the name
    alone says nothing."""
    import psutil
    here = os.path.realpath(os.getcwd())
    for proc in psutil.process_iter(['pid', 'name', 'cmdline']):
        try:
            if (proc.info['pid'] != os.getpid()
                    and 'python' in (proc.info['name'] or '').lower()
                    and any(os.path.basename(arg) == 'bot.py' for arg in proc.info['cmdline'] or ())
                    and os.path.realpath(proc.cwd()) == here):
                return proc.info['pid']
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass
    return None


async def main() -> None:
    """Main bot startup function."""
    running = other_instance()
    if running:
        print(f"\n⚠️  Another bot instance is already running (PID: {running})")
        print("Run './run_python_script.sh --start' to restart the bot properly")
        sys.exit(1)

    bot = ShootyBot()
    bot.setup_logging()

    async with bot:
        await bot.start(BOT_TOKEN)


def check_requirements() -> bool:
    """Check if all requirements are met."""
    if not BOT_TOKEN:
        print("\n❌ Error: BOT_TOKEN not found!")
        print("\nPlease configure the bot token using one of these methods:")
        print("  1. Set BOT_TOKEN environment variable")
        print("  2. Create a .env file with BOT_TOKEN=your_token_here")
        print("  3. Copy example.DiscordConfig.py to DiscordConfig.py and update it")
        print("\nFor more information, see the README.md file.")
        return False

    if not COMMAND_PREFIX:
        print("\n❌ Error: COMMAND_PREFIX not configured!")
        return False

    return True


if __name__ == "__main__":
    # Check requirements
    if not check_requirements():
        sys.exit(1)

    # Print startup banner
    print(f"\n🤖 ShootyBot v{APP_VERSION}")
    print(f"Command Prefix: {COMMAND_PREFIX}")
    print(f"Log Level: {LOG_LEVEL}")
    print("Starting up...\n")

    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\n👋 Bot shutdown requested by user")
    except Exception as e:
        print(f"\n💥 Bot crashed: {e}")
        logging.exception("Fatal error:")
        sys.exit(1)

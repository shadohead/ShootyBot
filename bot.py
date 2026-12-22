import logging
import sys
import os
import time
from typing import List, Optional
import discord
from discord.ext import commands, tasks
import asyncio

import chart_runtime
from config import BOT_TOKEN, COMMAND_PREFIX, LOG_LEVEL, MESSAGES, APP_VERSION, DB_MATCH_STORAGE_WARN_MB, DB_PLAYER_STATS_WARN_MB
from context_manager import context_manager
from handlers.reaction_handler import restore_party_state_from_reactions
from match_tracker import get_match_tracker
from coach_view import DYNAMIC_ITEMS as COACH_DYNAMIC_ITEMS
from help_view import DYNAMIC_ITEMS as HELP_DYNAMIC_ITEMS
from match_view import DYNAMIC_ITEMS as MATCH_DYNAMIC_ITEMS
from chart_runtime import warm_up as warm_up_charts
from insight_view import DYNAMIC_ITEMS as INSIGHT_DYNAMIC_ITEMS
from player_view import DYNAMIC_ITEMS as PLAYER_DYNAMIC_ITEMS
from queue_view import DYNAMIC_ITEMS as QUEUE_DYNAMIC_ITEMS
from replay_view import DYNAMIC_ITEMS as REPLAY_DYNAMIC_ITEMS
from session_view import DYNAMIC_ITEMS as SESSION_DYNAMIC_ITEMS
from setup_view import DYNAMIC_ITEMS as SETUP_DYNAMIC_ITEMS
from stack_view import DYNAMIC_ITEMS as STACK_DYNAMIC_ITEMS
from trend_view import DYNAMIC_ITEMS as TREND_DYNAMIC_ITEMS
from utils import log_error
from valorant_client import get_valorant_client
from valorant_view import DYNAMIC_ITEMS as VALORANT_DYNAMIC_ITEMS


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

        self.match_tracker: Optional[object] = None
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
        are playing count (see ``MatchTracker.is_stack_in_progress``): a queue
        that is just gathering, or was abandoned without playing, loses nothing
        on a restart (party state is rebuilt from reactions), and counting it
        would wedge the update guard for as long as the queue lingers. Without a
        running match tracker, fall back to counting any queued channel.
        """
        active = 0
        for channel_id, context in context_manager.contexts.items():
            stack_users = context.bot_soloq_user_set | context.bot_fullstack_user_set
            if not stack_users:
                continue
            if self.match_tracker is None or self.match_tracker.is_stack_in_progress(
                    channel_id, stack_users):
                active += 1
        return active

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

    @health_check_task.before_loop
    async def before_health_check(self) -> None:
        """Wait until bot is ready before starting health checks."""
        await self.wait_until_ready()

    @tasks.loop(hours=6)
    async def storage_monitoring_task(self) -> None:
        """Monitor storage usage and log statistics every 6 hours."""
        try:
            valorant_client = get_valorant_client()
            stats = valorant_client.get_storage_stats()

            total_size = stats.get("total_size_mb", 0)
            logging.info(
                f"📊 Henrik storage: {stats['stored_matches']} matches, "
                f"{stats['stored_player_stats']} player stats, "
                f"{stats['stored_accounts']} accounts "
                f"({total_size:.1f}MB total)"
            )

            # Log if approaching size limits
            if stats.get("matches_size_mb", 0) > DB_MATCH_STORAGE_WARN_MB:
                logging.warning(
                    f"⚠️ Match storage approaching limit: {stats['matches_size_mb']:.1f}MB"
                )
            if stats.get("player_stats_size_mb", 0) > DB_PLAYER_STATS_WARN_MB:
                logging.warning(
                    f"⚠️ Player stats storage approaching limit: {stats['player_stats_size_mb']:.1f}MB"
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
                logging.FileHandler("shooty_bot.log", encoding="utf-8"),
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
        # The queue's buttons and settings, plus the help, setup and Valorant controls.
        self.add_dynamic_items(*QUEUE_DYNAMIC_ITEMS, *HELP_DYNAMIC_ITEMS,
                               *SETUP_DYNAMIC_ITEMS, *VALORANT_DYNAMIC_ITEMS)
        # The views of /shootystats and the choices of /shootyleaderboard.
        self.add_dynamic_items(*PLAYER_DYNAMIC_ITEMS)
        # The recap's stats button and the match page it opens.
        self.add_dynamic_items(*MATCH_DYNAMIC_ITEMS)
        # Trend chart controls carry their whole state in their custom ids, so
        # every /shootytrends message stays interactive across restarts.
        self.add_dynamic_items(*TREND_DYNAMIC_ITEMS)
        # Same for the /shootyinsights card.
        self.add_dynamic_items(*INSIGHT_DYNAMIC_ITEMS)
        # Same for the /shootystack card.
        self.add_dynamic_items(*STACK_DYNAMIC_ITEMS)
        # Same for the /shootyreplay card and the recap's Replay button.
        self.add_dynamic_items(*REPLAY_DYNAMIC_ITEMS)
        # The coaching cards and the recap's My review button.
        self.add_dynamic_items(*COACH_DYNAMIC_ITEMS)
        # The list of /shootyhistory and the way back to it.
        self.add_dynamic_items(*SESSION_DYNAMIC_ITEMS)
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
            activity=discord.Game(name=f"{COMMAND_PREFIX}shooty | v{APP_VERSION}")
        )

        # Sync commands
        await self.sync_commands()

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
            self.match_tracker = get_match_tracker(self)
            self.loop.create_task(self.match_tracker.start_tracking())
            logging.info("🎯 Match tracker started successfully")
        except Exception as e:
            log_error("starting match tracker", e)
            logging.warning("Bot will continue without match tracking")

    async def update_status_with_queue_count(self) -> None:
        """Update bot status with total queue count and voice chat users across all channels."""
        try:
            total_queued = 0
            total_voice = 0
            total_max_size = 0
            active_channels = 0

            # Calculate total across all active contexts
            for context in context_manager.contexts.values():
                unique_count = context.get_unique_user_count()
                if unique_count > 0:
                    total_queued += unique_count
                    total_max_size += context.get_party_max_size()
                    active_channels += 1
                
                # Count users in voice channel for this context
                voice_count = context.get_voice_channel_user_count()
                total_voice += voice_count

            # Update status based on queue state
            if total_queued > 0:
                if total_voice > 0:
                    activity = discord.Game(
                        name=f"{total_queued} queued, {total_voice} in voice | {COMMAND_PREFIX}shooty"
                    )
                else:
                    activity = discord.Game(
                        name=f"{total_queued} queued | {COMMAND_PREFIX}shooty"
                    )
            elif total_voice > 0:
                activity = discord.Game(
                    name=f"{total_voice} in voice | {COMMAND_PREFIX}shooty"
                )
            else:
                activity = discord.Game(name=f"{COMMAND_PREFIX}shooty | v{APP_VERSION}")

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
        # Handle command not found for shooty commands
        if isinstance(error, commands.CommandNotFound):
            if any(
                ctx.message.content.startswith(prefix) for prefix in ["$shooty", "$st"]
            ):
                await ctx.send(MESSAGES["COMMAND_NOT_FOUND"])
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
            "commands.valorant_commands",
            "commands.trend_commands",
            "commands.replay_commands",
            "commands.coach_commands",
            "handlers.reaction_handler",
            "handlers.schedule",
            "handlers.queue_controls",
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

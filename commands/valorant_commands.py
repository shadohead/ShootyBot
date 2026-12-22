from typing import List, Optional
import discord
from discord import app_commands
from discord.ext import commands
from base_commands import BaseCommandCog
from valorant_client import valorant_client
from data_manager import data_manager
from datetime import datetime
from match_tracker import get_match_tracker
from player_view import BOARDS, board_builders, board_key, compare_builders, player_builders
from trend_view import post
from utils import log_error
from valorant_view import link_view


async def board_autocomplete(interaction: discord.Interaction, current: str
                             ) -> List[app_commands.Choice[str]]:
    """The stats and guns a leaderboard can be about."""
    wanted = (current or "").lower()
    return [app_commands.Choice(name=label, value=key) for key, label in BOARDS
            if wanted in label.lower() or wanted in key.lower()][:25]


async def own_username_autocomplete(interaction: discord.Interaction, current: str
                                    ) -> List[app_commands.Choice[str]]:
    """The caller's linked accounts, by name."""
    wanted = (current or "").lower()
    accounts = valorant_client.get_all_linked_accounts(interaction.user.id)
    return [app_commands.Choice(name=f"{a['username']}#{a['tag']}"[:100], value=a['username'])
            for a in accounts if wanted in a['username'].lower()][:25]


async def own_tag_autocomplete(interaction: discord.Interaction, current: str
                               ) -> List[app_commands.Choice[str]]:
    """The tags that go with the username already chosen."""
    wanted = (current or "").lower().lstrip("#")
    chosen = (getattr(interaction.namespace, 'username', None) or "").lower()
    accounts = valorant_client.get_all_linked_accounts(interaction.user.id)
    return [app_commands.Choice(name=f"{a['username']}#{a['tag']}"[:100], value=a['tag'])
            for a in accounts
            if wanted in a['tag'].lower() and (not chosen or a['username'].lower() == chosen)][:25]


class ValorantCommands(BaseCommandCog):
    """Commands for Valorant integration and account management"""

    def __init__(self, bot: commands.Bot) -> None:
        super().__init__(bot)
        self.match_tracker = get_match_tracker(bot)
        # Right-click a member > Apps. Cogs can't declare these with a decorator.
        self._user_menus = [
            app_commands.ContextMenu(name=name, callback=callback)
            for name, callback in (("Shooty stats", self._stats_menu),
                                   ("Stat trends", self._trends_menu),
                                   ("Compare with me", self._compare_menu))]
        for menu in self._user_menus:
            menu.guild_only = True

    async def cog_load(self) -> None:
        await super().cog_load()
        for menu in self._user_menus:
            self.bot.tree.add_command(menu)

    async def cog_unload(self) -> None:
        for menu in self._user_menus:
            self.bot.tree.remove_command(menu.name, type=menu.type)
        await super().cog_unload()

    @staticmethod
    async def _peek(interaction: discord.Interaction) -> commands.Context:
        """A context for running a command as a private peek: everything the
        command sends after this deferral is visible only to the caller."""
        ctx = await commands.Context.from_interaction(interaction)
        await ctx.defer(ephemeral=True)
        return ctx

    async def _stats_menu(self, interaction: discord.Interaction, member: discord.Member) -> None:
        await self.player_stats.callback(self, await self._peek(interaction), member)

    async def _trends_menu(self, interaction: discord.Interaction, member: discord.Member) -> None:
        trends_cog = self.bot.get_cog('TrendCommands')
        await trends_cog.stat_trends.callback(trends_cog, await self._peek(interaction), member)

    async def _compare_menu(self, interaction: discord.Interaction, member: discord.Member) -> None:
        await self.compare_players.callback(self, await self._peek(interaction), member)
    
    @commands.hybrid_command(
        name="shootylink",
        description="Link your Valorant account (e.g., /shootylink username tag)"
    )
    async def link_valorant(self, ctx: commands.Context, username: str, tag: str) -> None:
        """Link a Valorant account to Discord user"""
        await self.defer_if_slash(ctx)
        await self.link_account(ctx, ctx.author, username, tag)

    async def link_account(self, target, user, username: str, tag: str) -> None:
        """Link ``user``'s account and report to ``target`` (a context or an
        already deferred interaction)."""
        try:
            self.logger.info(f"Linking Valorant account {username}#{tag} for user {user.id}")
            
            result = await valorant_client.link_account(user.id, username, tag)
            
            if result['success']:
                thumbnail = result.get('card', {}).get('large')
                await self.send_embed(
                    target,
                    "✅ Valorant Account Linked",
                    f"Successfully linked **{result['username']}#{result['tag']}**",
                    color=0x00ff00,
                    thumbnail=thumbnail
                )
            else:
                await self.send_error_embed(
                    target,
                    "Link Failed",
                    f"Could not link account: {result['error']}"
                )
                
        except Exception as e:
            self.logger.error(f"Error linking account: {e}")
            await self.send_error_embed(target, "Error Linking Account", str(e))
    
    @commands.hybrid_command(
        name="shootymanuallink", 
        description="Manually link Valorant account without API verification"
    )
    async def manual_link_valorant(self, ctx: commands.Context, username: str, tag: str) -> None:
        """Manually link a Valorant account (no verification)"""
        try:
            # Store account info without API verification
            user_data = data_manager.get_user(ctx.author.id)
            user_data.link_valorant_account(username, tag, f"manual_{username}_{tag}")
            data_manager.save_user(ctx.author.id)
            
            await self.send_success_embed(
                ctx,
                "Valorant Account Linked (Manual)",
                f"Manually linked **{username}#{tag}**\n*Note: Account not verified due to API limitations*"
            )
            
        except Exception as e:
            self.logger.error(f"Error in manual link: {e}")
            await self.send_error_embed(ctx, "Error Linking Account", str(e))
    
    @commands.hybrid_command(
        name="shootyunlink",
        description="Unlink your Valorant account"
    )
    async def unlink_valorant(self, ctx: commands.Context) -> None:
        """Unlink Valorant account from Discord user"""
        try:
            success = await valorant_client.unlink_account(ctx.author.id)
            
            if success:
                await self.send_success_embed(
                    ctx,
                    "Account Unlinked",
                    "Your Valorant account has been unlinked"
                )
            else:
                await self.send_error_embed(
                    ctx,
                    "Unlink Failed", 
                    "Could not unlink your account"
                )
        except Exception as e:
            self.logger.error(f"Error in unlink command: {e}")
            await self.send_error_embed(ctx, "Error Unlinking Account", str(e))
    
    @commands.hybrid_command(
        name="shootyinfo",
        description="Information about Valorant integration and API status"
    )
    async def valorant_info(self, ctx: commands.Context) -> None:
        """Show information about Valorant integration"""
        fields = [
            {
                "name": "📊 Available Features",
                "value": "• Link multiple accounts (`/shootylink`, `/shootyaddalt`)\n• Account management (`/shootylist`, `/shootyprimary`, `/shootyremove`)\n• Discord presence detection\n• Session stats tracking\n• In-game status display (🎮 emoji)",
                "inline": False
            },
            {
                "name": "⚠️ API Status",
                "value": "Henrik's Valorant API now requires authentication.\nAccount verification is temporarily disabled.\nUse `/shootymanuallink` for now.",
                "inline": False
            },
            {
                "name": "🔑 To Enable Full Features",
                "value": "1. Get API key from [docs.henrikdev.xyz](https://docs.henrikdev.xyz)\n2. Add `HENRIK_API_KEY=your_key` to .env file\n3. Restart bot to enable `/shootylink` verification",
                "inline": False
            }
        ]
        
        await self.send_embed(
            ctx,
            "🎯 Valorant Integration Info",
            "Current status of Valorant features in ShootyBot",
            color=0xff4655,
            fields=fields
        )
    
    @commands.hybrid_command(
        name="shootyaddalt",
        description="Add an additional Valorant account (e.g., /shootyaddalt username tag)"
    )
    async def add_alt_account(self, ctx: commands.Context, username: str, tag: str) -> None:
        """Add an additional Valorant account"""
        await self.defer_if_slash(ctx)
        await self.link_alt_account(ctx, ctx.author, username, tag)

    async def link_alt_account(self, target, user, username: str, tag: str) -> None:
        """``link_account``, keeping the user's current primary account."""
        try:
            self.logger.info(f"Adding alt Valorant account {username}#{tag} for user {user.id}")
            
            # Get current accounts count
            user_data = data_manager.get_user(user.id)
            current_accounts = len(user_data.get_all_accounts())
            
            if current_accounts >= 5:  # Limit to 5 accounts per user
                await self.send_error_embed(
                    target,
                    "Account Limit Reached",
                    "You can only link up to 5 Valorant accounts. Use `/shootyremove` to remove an account first."
                )
                return
            
            result = await valorant_client.link_account(user.id, username, tag)
            
            if result['success']:
                # Link as non-primary account
                user_data.link_valorant_account(result['username'], result['tag'], result['puuid'], set_primary=False)
                data_manager.save_user(user.id)
                
                thumbnail = result.get('card', {}).get('large')
                await self.send_embed(
                    target,
                    "✅ Alt Account Added",
                    f"Added **{result['username']}#{result['tag']}** as alternate account",
                    color=0x00ff00,
                    thumbnail=thumbnail
                )
            else:
                await self.send_error_embed(
                    target,
                    "Failed to Add Alt Account",
                    f"Could not add account: {result['error']}"
                )
                
        except Exception as e:
            self.logger.error(f"Error adding alt account: {e}")
            await self.send_error_embed(target, "Error Adding Alt Account", str(e))
    
    @commands.hybrid_command(
        name="shootylist",
        description="List all your linked Valorant accounts"
    )
    async def list_accounts(self, ctx: commands.Context, member: Optional[discord.Member] = None) -> None:
        """List all linked Valorant accounts"""
        target_user = member or ctx.author
        accounts = valorant_client.get_all_linked_accounts(target_user.id)
        
        if not accounts:
            await self.send_embed(
                ctx,
                "📋 Valorant Accounts",
                f"{target_user.display_name} has no linked Valorant accounts",
                color=0x808080,
                view=link_view()
            )
        else:
            account_list = []
            for i, account in enumerate(accounts, 1):
                primary_marker = " 🌟" if account.get('primary', False) else ""
                account_list.append(f"{i}. **{account['username']}#{account['tag']}**{primary_marker}")
            
            await self.send_embed(
                ctx,
                f"📋 {target_user.display_name}'s Valorant Accounts",
                "\n".join(account_list),
                color=0xff4655,
                footer="🌟 = Primary Account",
                view=link_view() if target_user == ctx.author else None
            )
    
    @commands.hybrid_command(
        name="shootyprimary",
        description="Set a Valorant account as your primary (e.g., /shootyprimary username tag)"
    )
    @app_commands.autocomplete(username=own_username_autocomplete, tag=own_tag_autocomplete)
    async def set_primary_account(self, ctx: commands.Context, username: str, tag: str) -> None:
        """Set a Valorant account as primary"""
        try:
            user_data = data_manager.get_user(ctx.author.id)
            
            if user_data.set_primary_account(username, tag):
                data_manager.save_user(ctx.author.id)
                await self.send_success_embed(
                    ctx,
                    "Primary Account Set",
                    f"**{username}#{tag}** is now your primary Valorant account"
                )
            else:
                await self.send_error_embed(
                    ctx,
                    "Account Not Found",
                    f"Could not find **{username}#{tag}** in your linked accounts"
                )
        except Exception as e:
            self.logger.error(f"Error in set primary account: {e}")
            await self.send_error_embed(ctx, "Error Setting Primary Account", str(e))
    
    @commands.hybrid_command(
        name="shootyremove",
        description="Remove a linked Valorant account (e.g., /shootyremove username tag)"
    )
    @app_commands.autocomplete(username=own_username_autocomplete, tag=own_tag_autocomplete)
    async def remove_account(self, ctx: commands.Context, username: str, tag: str) -> None:
        """Remove a linked Valorant account"""
        try:
            user_data = data_manager.get_user(ctx.author.id)
            
            if user_data.remove_valorant_account(username, tag):
                data_manager.save_user(ctx.author.id)
                await self.send_success_embed(
                    ctx,
                    "Account Removed",
                    f"Removed **{username}#{tag}** from your linked accounts"
                )
            else:
                await self.send_error_embed(
                    ctx,
                    "Account Not Found",
                    f"Could not find **{username}#{tag}** in your linked accounts"
                )
        except Exception as e:
            self.logger.error(f"Error in remove account: {e}")
            await self.send_error_embed(ctx, "Error Removing Account", str(e))
    
    @commands.hybrid_command(
        name="shootywho",
        description="Show who is currently playing Valorant in this server"
    )
    async def who_playing(self, ctx: commands.Context) -> None:
        """Show members currently playing Valorant"""
        playing_members = valorant_client.get_playing_members(ctx.guild)
        
        if not playing_members:
            await self.send_embed(
                ctx,
                "🎮 Valorant Players",
                "No one is currently playing Valorant",
                color=0x808080
            )
        else:
            # Create list of playing members with their linked accounts
            player_list = []
            for member in playing_members:
                linked_account = valorant_client.get_linked_account(member.id)
                if linked_account:
                    player_list.append(f"🎯 **{member.display_name}** ({linked_account['username']}#{linked_account['tag']})")
                else:
                    player_list.append(f"🎯 **{member.display_name}** (no linked account)")
            
            await self.send_embed(
                ctx,
                "🎮 Currently Playing Valorant",
                "\n".join(player_list),
                color=0xff4655
            )
    
    async def _post(self, ctx: commands.Context, builders) -> None:
        """Post a picture, from saved games first when the rest takes a while."""
        try:
            await self.defer_if_slash(ctx)
            await post(ctx.send, *builders)
        except Exception as e:
            log_error(f"posting {ctx.command}", e)
            await self.send_error_embed(ctx, "Couldn't Show That", "Try again in a moment.")

    @commands.hybrid_command(
        name="shootystats",
        aliases=["shootystatsdetailed", "shootyrank", "shootyfun", "shootystatshelp"],
        description="A player's rank, last games, stats, agents, maps, guns and records"
    )
    @app_commands.describe(member="Whose stats to show (default: you)")
    async def player_stats(self, ctx: commands.Context,
                           member: Optional[discord.Member] = None) -> None:
        """Show a player's card."""
        view = "arsenal" if ctx.invoked_with == "shootyfun" else "overview"
        await self._post(ctx, player_builders((member or ctx.author).id, view, ctx.guild,
                                              self.bot))

    @commands.hybrid_command(
        name="shootycompare",
        description="Two players next to each other"
    )
    @app_commands.describe(player1="The first player", player2="The second one (default: you)")
    async def compare_players(self, ctx: commands.Context, player1: discord.Member,
                              player2: Optional[discord.Member] = None) -> None:
        """Compare two players' competitive stats."""
        player2 = player2 or ctx.author
        if player1.id == player2.id:
            await self.send_error_embed(ctx, "Pick Two Players",
                                        "Choose two different players to compare.")
            return
        await self._post(ctx, compare_builders((player1.id, player2.id), ctx.guild, self.bot))

    @commands.hybrid_command(
        name="shootyleaderboard",
        aliases=["shootyweaponstats"],
        description="Rank this server's players by a stat or by kills with a gun"
    )
    @commands.guild_only()
    @app_commands.describe(rank_by="A stat or a gun (default: KDA)")
    @app_commands.autocomplete(rank_by=board_autocomplete)
    async def leaderboard(self, ctx: commands.Context, *, rank_by: str = "kda") -> None:
        """Rank the server's players."""
        key = board_key(rank_by)
        if key is None:
            names = [label for _, label in BOARDS]
            await self.send_error_embed(ctx, "Unknown Stat or Gun",
                                        f"Pick one of: {', '.join(names)}")
            return
        await self._post(ctx, board_builders(key, ctx.guild, self.bot))

    @commands.hybrid_command(
        name="shootyhistory",
        description="Show session history for this channel"
    )
    async def session_history(self, ctx: commands.Context, limit: int = 5) -> None:
        """Show recent session history for the channel"""
        if limit > 10:
            limit = 10
        
        recent_sessions = data_manager.get_channel_sessions(ctx.channel.id, limit)
        
        if not recent_sessions:
            await self.send_embed(
                ctx,
                "📋 Session History",
                "No sessions found for this channel",
                color=0x808080
            )
        else:
            fields = []
            for i, session in enumerate(recent_sessions):
                start_time = datetime.fromisoformat(session.start_time)
                formatted_time = start_time.strftime("%m/%d/%Y %H:%M")
                
                # Get starter's name
                starter = ctx.guild.get_member(session.started_by)
                starter_name = starter.display_name if starter else "Unknown User"
                
                # Session info
                participants_count = len(session.participants)
                duration = f"{session.duration_minutes}m" if session.end_time else "ongoing"
                
                fields.append({
                    "name": f"Session {i+1} - {formatted_time}",
                    "value": f"Started by: {starter_name}\nParticipants: {participants_count}\nDuration: {duration}",
                    "inline": True
                })
            
            await self.send_embed(
                ctx,
                f"📋 Recent Sessions ({len(recent_sessions)})",
                color=0xff4655,
                fields=fields
            )
    
    @commands.hybrid_command(
        name="shootylastmatch",
        description="Show stats from the most recent match involving Discord members"
    )
    async def last_match(self, ctx: commands.Context, member: Optional[discord.Member] = None, fresh: bool = False) -> None:
        """Show the most recent match stats
        
        Args:
            member: Optional Discord member to check specifically 
            fresh: If True, force fresh data from API (bypass cache)
        """
        try:
            await self.defer_if_slash(ctx)
            
            # Use manual check to find recent match
            recap = await self.match_tracker.manual_check_recent_match(ctx.guild, member, force_fresh=fresh)
            
            if recap:
                await ctx.send(**recap.message())
            else:
                await self.send_embed(
                    ctx,
                    "🔍 No Recent Matches",
                    "No recent matches found with Discord members from this server.",
                    color=0x808080
                )
                    
        except Exception as e:
            self.logger.error(f"Error in shootylastmatch command: {e}")
            await self.send_error_embed(ctx, "Error Fetching Last Match", str(e))
    
    @commands.hybrid_command(
        name="shootymatchtracker",
        description="Control the automatic match tracking system"
    )
    @app_commands.choices(action=[app_commands.Choice(name=name.title(), value=name)
                                  for name in ("status", "start", "stop")])
    @commands.has_permissions(administrator=True)
    async def match_tracker_control(self, ctx: commands.Context, action: str = "status") -> None:
        """Control match tracking (start/stop/status)"""
        try:
            if action.lower() == "start":
                if not self.match_tracker.running:
                    # Start the tracker in background
                    self.bot.loop.create_task(self.match_tracker.start_tracking())
                    await self.send_success_embed(
                        ctx,
                        "Match Tracker Started",
                        "Auto-detection of completed matches is now enabled.\nThe bot will check every 5 minutes for new matches."
                    )
                else:
                    await self.send_info_embed(
                        ctx,
                        "Already Running",
                        "Match tracker is already running."
                    )
                    
            elif action.lower() == "stop":
                self.match_tracker.stop_tracking()
                await self.send_embed(
                    ctx,
                    "⏹️ Match Tracker Stopped",
                    "Auto-detection has been disabled.\nYou can still use `/shootylastmatch` for manual checks.",
                    color=0xff4655
                )
                
            else:  # status
                status = "🟢 Running" if self.match_tracker.running else "🔴 Stopped"
                tracked_count = len(self.match_tracker.tracked_members)
                
                fields = [
                    {"name": "Status", "value": status, "inline": True},
                    {"name": "Tracked Members", "value": str(tracked_count), "inline": True},
                    {"name": "Check Interval", "value": f"{self.match_tracker.check_interval // 60} minutes", "inline": True}
                ]
                
                if ctx.guild.id in self.match_tracker.recent_matches:
                    recent_count = len(self.match_tracker.recent_matches[ctx.guild.id])
                    fields.append({"name": "Recent Matches (Last 2h)", "value": str(recent_count), "inline": True})
                
                await self.send_embed(
                    ctx,
                    "📊 Match Tracker Status",
                    color=0x00ff00 if self.match_tracker.running else 0xff0000,
                    fields=fields
                )
            
        except Exception as e:
            self.logger.error(f"Error in shootymatchtracker command: {e}")
            await self.send_error_embed(ctx, "Error Controlling Match Tracker", str(e))


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(ValorantCommands(bot))
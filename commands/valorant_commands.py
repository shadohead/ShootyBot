import asyncio
from typing import List, Optional
import discord
from discord import app_commands
from discord.ext import commands
from base_commands import BaseCommandCog
from valorant_client import valorant_client
from data_manager import data_manager
from datetime import datetime
from match_tracker import get_match_tracker
from match_stats_display import recap_view_from_embed
from config import VALORANT_WEAPON_LIST
from valorant_view import leaderboard_view, link_view


# Shown wherever a stat was never measured. A missing value is not a zero.
UNAVAILABLE = "-"


def format_stat(value: Optional[float], spec: str = ".1f", suffix: str = "") -> str:
    """Format an aggregate stat, or "-" when it is unavailable (None)."""
    if value is None:
        return UNAVAILABLE
    return f"{value:{spec}}{suffix}"


def has_round_analysis(stats: dict) -> bool:
    """Whether the aggregate holds any round-analysed match. Without one the
    round-derived counts (first kills, multikills, clutches) are unmeasured,
    not zero."""
    return stats.get('analysed_matches', 1) > 0


def multikill_rounds(stats: dict, minimum_kills: int = 3) -> Optional[int]:
    """Rounds with at least ``minimum_kills`` kills (2 to 5); None when no
    match was round-analysed."""
    if not has_round_analysis(stats):
        return None
    multikills = stats.get('multikills') or {}
    return sum(multikills.get(f'{kills}k', 0) or 0 for kills in range(minimum_kills, 6))


def result_marker(won: Optional[bool]) -> str:
    """W / L for a decided game, D for an undecided one (a draw)."""
    if won is None:
        return 'D'
    return 'W' if won else 'L'


def win_rate_label(win_rate: Optional[float]) -> str:
    """"60%WR", or "no decided games" when every game was a draw."""
    return "no decided games" if win_rate is None else f"{win_rate:.0f}%WR"


def badge_lines(ratings: dict, keys: tuple) -> List[str]:
    """The awarded badges among ``keys``; an unmeasured badge is left out."""
    return [ratings[key] for key in keys if ratings.get(key)]


# Leaderboard stat types: key -> (title, value getter, formatter). A getter
# returns None when the member has no measured value, which keeps them off
# that board instead of ranking them at zero.
LEADERBOARD_STATS = {
    'kda': ("KDA Ratio", lambda s: s.get('kda_ratio'), lambda x: f"{x:.2f}"),
    'kd': ("K/D Ratio", lambda s: s.get('kd_ratio'), lambda x: f"{x:.2f}"),
    'winrate': ("Win Rate", lambda s: s.get('win_rate'), lambda x: f"{x:.1f}%"),
    'headshot': ("Headshot %", lambda s: s.get('headshot_percentage'), lambda x: f"{x:.1f}%"),
    'acs': ("Average Combat Score", lambda s: s.get('acs'), lambda x: f"{x:.0f}"),
    'clutch': ("Clutch Success Rate", lambda s: s.get('clutch_success_rate'), lambda x: f"{x:.1f}%"),
    'multikill': ("Multi-Kill Rounds (2+ kills)", lambda s: multikill_rounds(s, 2),
                  lambda x: f"{x:.1f}".rstrip('0').rstrip('.')),
}


async def weapon_autocomplete(
    interaction: discord.Interaction, current: str
) -> List[app_commands.Choice[str]]:
    """Autocomplete handler for weapon names in the weapon leaderboard command."""
    current = (current or "").lower()
    matches = [w for w in VALORANT_WEAPON_LIST if current in w.lower()]
    return [app_commands.Choice(name=weapon, value=weapon) for weapon in matches[:25]]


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


async def account_autocomplete(interaction: discord.Interaction, current: str
                               ) -> List[app_commands.Choice[str]]:
    """Linked accounts of the member the command is about."""
    wanted = (current or "").lower()
    member = getattr(interaction.namespace, 'member', None) or interaction.user
    accounts = valorant_client.get_all_linked_accounts(member.id)
    return [app_commands.Choice(name=f"{a['username']}#{a['tag']}"[:100], value=a['username'])
            for a in accounts if wanted in a['username'].lower()][:25]


class ValorantCommands(BaseCommandCog):
    """Commands for Valorant integration and account management"""

    def __init__(self, bot: commands.Bot) -> None:
        super().__init__(bot)
        self.match_tracker = get_match_tracker(bot)
        # Right-click a member > Apps. Cogs can't declare these with a decorator.
        self._user_menus = [
            app_commands.ContextMenu(name=name, callback=callback)
            for name, callback in (("Shooty stats", self._stats_menu),
                                   ("Valorant rank", self._rank_menu),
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
        await self.valorant_stats.callback(self, await self._peek(interaction), member)

    async def _rank_menu(self, interaction: discord.Interaction, member: discord.Member) -> None:
        await self.valorant_rank.callback(self, await self._peek(interaction), member)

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
    
    @commands.hybrid_command(
        name="shootystats",
        description="Show your Shooty session stats"
    )
    async def valorant_stats(self, ctx: commands.Context, member: Optional[discord.Member] = None) -> None:
        """Show user's session statistics"""
        target_user = member or ctx.author
        user_data = data_manager.get_user(target_user.id)
        
        # Get linked accounts info
        all_accounts = valorant_client.get_all_linked_accounts(target_user.id)
        
        # Get recent sessions
        recent_sessions = data_manager.get_user_sessions(target_user.id, limit=5)
        
        fields = []
        
        # Add linked accounts info with tracker.gg links
        if all_accounts:
            if len(all_accounts) == 1:
                account = all_accounts[0]
                # Create tracker.gg URL
                tracker_url = f"https://tracker.gg/valorant/profile/riot/{account['username']}%23{account['tag']}/overview"
                fields.append({
                    "name": "🎯 Valorant Account",
                    "value": f"{account['username']}#{account['tag']}\n🔗 [View on Tracker.gg]({tracker_url})",
                    "inline": False
                })
            else:
                account_list = []
                for account in all_accounts:
                    primary_marker = " 🌟" if account.get('primary', False) else ""
                    tracker_url = f"https://tracker.gg/valorant/profile/riot/{account['username']}%23{account['tag']}/overview"
                    account_list.append(f"• {account['username']}#{account['tag']}{primary_marker}\n  🔗 [Tracker.gg]({tracker_url})")
                
                fields.append({
                    "name": f"🎯 Valorant Accounts ({len(all_accounts)})",
                    "value": "\n".join(account_list),
                    "inline": False
                })
        else:
            fields.append({
                "name": "🎯 Valorant Accounts",
                "value": "None linked (use `/shootylink` to link)",
                "inline": False
            })
        
        # Add session stats
        fields.append({
            "name": "📈 Session Stats",
            "value": f"Total Sessions: **{user_data.total_sessions}**\nGames Played: **{user_data.total_games_played}**",
            "inline": True
        })
        
        # Add playing status
        if valorant_client.is_playing_valorant(target_user):
            fields.append({
                "name": "🎮 Current Status",
                "value": "**Currently Playing Valorant!**",
                "inline": True
            })
        
        # Add recent sessions
        if recent_sessions:
            session_list = []
            for session in recent_sessions[:3]:
                start_time = datetime.fromisoformat(session.start_time)
                formatted_time = start_time.strftime("%m/%d %H:%M")
                participants_count = len(session.participants)
                if session.end_time:
                    session_list.append(f"• {formatted_time} - {participants_count} players ({session.duration_minutes}m)")
                else:
                    session_list.append(f"• {formatted_time} - {participants_count} players (ongoing)")
            
            fields.append({
                "name": "📋 Recent Sessions",
                "value": "\n".join(session_list) or "No recent sessions",
                "inline": False
            })
        
        await self.send_embed(
            ctx,
            f"📊 Stats for {target_user.display_name}",
            color=0xff4655,
            fields=fields,
            view=None if all_accounts else link_view()
        )
    
    @commands.hybrid_command(
        name="shootystatsdetailed",
        description="Show detailed Valorant match statistics (KDA, KAST, headshot %, etc.)"
    )
    @app_commands.autocomplete(account_name=account_autocomplete)
    async def detailed_valorant_stats(self, ctx: commands.Context, member: Optional[discord.Member] = None, account_name: Optional[str] = None) -> None:
        """Show detailed Valorant statistics from match history"""
        target_user = member or ctx.author
        
        try:
            await self.defer_if_slash(ctx)
            
            # Get user's Valorant accounts
            accounts = valorant_client.get_all_linked_accounts(target_user.id)
            
            if not accounts:
                await self.send_error_embed(
                    ctx,
                    "No Linked Accounts",
                    f"{target_user.display_name} has no linked Valorant accounts",
                    view=link_view()
                )
                return
            
            # Select which account to analyze
            selected_account = None
            if account_name:
                # Find specific account
                for account in accounts:
                    if account['username'].lower() == account_name.lower():
                        selected_account = account
                        break
                if not selected_account:
                    await self.send_error_embed(
                        ctx,
                        "Account Not Found",
                        f"Could not find account '{account_name}' for {target_user.display_name}"
                    )
                    return
            else:
                # Use primary account
                selected_account = valorant_client.get_linked_account(target_user.id)
                if not selected_account:
                    selected_account = accounts[0]
            
            # Aggregate stats over recent competitive matches (incremental:
            # only unseen matches are fetched, the rest come from SQLite)
            stats = await valorant_client.get_player_stats(
                selected_account['username'],
                selected_account['tag'],
                size=20,  # Analyze last 20 matches
                mode='competitive'  # Only analyze competitive matches
            )

            if stats is None:
                await self.send_error_embed(
                    ctx,
                    "No Match Data",
                    "Could not fetch match history. Account may be private or no recent matches found."
                )
                return

            if not stats or stats.get('total_matches', 0) == 0:
                await self.send_error_embed(
                    ctx,
                    "No Stats Available",
                    "No valid match data found for analysis"
                )
                return
            
            # Get performance ratings first
            performance_ratings = stats.get('performance_ratings', {})
            analysed = has_round_analysis(stats)

            # Create tracker.gg URL for this account
            tracker_url = f"https://tracker.gg/valorant/profile/riot/{selected_account['username']}%23{selected_account['tag']}/overview"
            
            # Create detailed stats embed
            await self.send_embed(
                ctx,
                f"📊 Detailed Stats: {selected_account['username']}#{selected_account['tag']}",
                f"Analysis from last {stats['total_matches']} competitive matches\n🔗 [View on Tracker.gg]({tracker_url})",
                color=0xff4655,
                fields=[
                    {
                        "name": "📊 Core Performance",
                        "value": f"**ACS:** {format_stat(stats.get('acs'), '.0f')} *(combat score)*\n"
                                f"**KD Ratio:** {format_stat(stats.get('kd_ratio'), '.2f')}\n"
                                f"**KDA Ratio:** {format_stat(stats.get('kda_ratio'), '.2f')}\n"
                                f"**KAST:** {format_stat(stats.get('kast_percentage'), '.1f', '%')} *(impact %)*",
                        "inline": True
                    },
                    {
                        "name": "🏆 Performance Badges",
                        "value": "\n".join(
                            badge_lines(performance_ratings, ('fragger', 'support', 'accuracy'))
                        ) + "\n\n*Badges based on your combat stats*" if performance_ratings else "No badges yet",
                        "inline": True
                    } if performance_ratings else None,
                    {
                        "name": "💥 Damage",
                        "value": f"**ADR:** {format_stat(stats.get('adr'), '.0f')} *(per round)*\n"
                                f"**DD (Δ):** {format_stat(stats.get('damage_delta_per_round'), '+.0f')} *(dealt-taken per round)*\n"
                                f"**Damage/Game:** {format_stat(stats.get('avg_damage_made'), '.0f')}\n"
                                f"**Headshot %:** {format_stat(stats.get('headshot_percentage'), '.1f', '%')}",
                        "inline": True
                    },
                    {
                        "name": "🏆 Match Results",
                        "value": f"**Win Rate:** {format_stat(stats.get('win_rate'), '.1f', '%')}\n"
                                f"**Wins:** {stats.get('wins', 0)}\n"
                                f"**Losses:** {stats.get('losses', 0)}\n"
                                + (f"**Draws:** {stats['undecided_matches']}\n"
                                   if stats.get('undecided_matches') else "")
                                + f"**Total Matches:** {stats.get('total_matches', 0)}",
                        "inline": True
                    },
                    {
                        "name": "📈 Averages",
                        "value": f"**Kills:** {stats.get('avg_kills', 0):.1f}\n"
                              f"**Deaths:** {stats.get('avg_deaths', 0):.1f}\n"
                              f"**Assists:** {stats.get('avg_assists', 0):.1f}\n"
                              f"**Score:** {stats.get('avg_score', 0):.0f}",
                        "inline": True
                    },
                    {
                        "name": "🦸 Most Played Agents",
                        "value": "\n".join([f"{agent} ({count})" for agent, count in sorted(stats.get('agents_played', {}).items(), key=lambda x: x[1], reverse=True)[:3]]) or "No agent data",
                        "inline": True
                    },
                    {
                        "name": "🗺️ Most Played Maps",
                        "value": "\n".join([f"{map_name} ({count})" for map_name, count in sorted(stats.get('maps_played', {}).items(), key=lambda x: x[1], reverse=True)[:3]]) or "No map data",
                        "inline": True
                    },
                    {
                        "name": "🔥 Advanced Stats",
                        "value": f"**First Kills:** {stats.get('first_bloods', 0) if analysed else UNAVAILABLE}\n"
                                f"**First Deaths:** {stats.get('first_deaths', 0) if analysed else UNAVAILABLE}\n"
                                f"**Multi-Kills:** {format_stat(multikill_rounds(stats), 'd')} *(3+ kill rounds)*\n"
                                f"**FB Rate:** {format_stat(stats.get('first_blood_rate'), '.1f', '%')}",
                        "inline": True
                    },
                    {
                        "name": "⚡ Streaks & Special Stats",
                        "value": "\n".join([
                            f"🔥 **Win Streak:** {stats.get('current_win_streak', 0)}" if stats.get('current_win_streak', 0) > 0 else f"💔 **Loss Streak:** {stats.get('current_loss_streak', 0)}" if stats.get('current_loss_streak', 0) > 0 else "⚖️ **Balanced**",
                            f"**Best Streak:** {stats.get('max_win_streak', 0)}W",
                            f"**First Blood Rate:** {format_stat(stats.get('first_blood_rate'), '.1f', '%')}",
                            f"**Clutch Success:** {format_stat(stats.get('clutch_success_rate'), '.1f', '%')}"
                        ]),
                        "inline": True
                    },
                    {
                        "name": "📋 Recent Matches",
                        "value": "\n".join([f"{result_marker(match['won'])} {match['kills']}/{match['deaths']}/{match['assists']} | {format_stat(match['damage_made'] / match['rounds_played'] if match['rounds_played'] else None, '.0f')} ADR ({match['agent']})" for match in stats.get('recent_matches', [])[:5]]) or "No recent match data",
                        "inline": False
                    } if stats.get('recent_matches') else None,
                    {
                        "name": "🎭 Player Style",
                        "value": "\n".join(badge_lines(performance_ratings, ('survival', 'clutch')))
                                + "\n\n*Your playstyle based on survival & clutch stats*",
                        "inline": False
                    } if performance_ratings and (performance_ratings.get('survival') or performance_ratings.get('clutch')) else None
                ],
                footer="📊 Competitive match analysis • /shootystatshelp for details"
            )
                
        except Exception as e:
            self.logger.error(f"Error in shootystatsdetailed command: {e}")
            await self.send_error_embed(ctx, "Error Fetching Detailed Stats", str(e))

    @commands.hybrid_command(
        name="shootyrank",
        description="Show current Valorant rank, RR, and last game's RR change"
    )
    @app_commands.autocomplete(account_name=account_autocomplete)
    async def valorant_rank(self, ctx: commands.Context, member: Optional[discord.Member] = None,
                            account_name: Optional[str] = None) -> None:
        """Show a player's current competitive rank and RR."""
        target_user = member or ctx.author

        try:
            await self.defer_if_slash(ctx)

            accounts = valorant_client.get_all_linked_accounts(target_user.id)
            if not accounts:
                await self.send_error_embed(
                    ctx, "No Linked Accounts",
                    f"{target_user.display_name} has no linked Valorant accounts",
                    view=link_view()
                )
                return

            # Select which account to check
            selected_account = None
            if account_name:
                for account in accounts:
                    if account['username'].lower() == account_name.lower():
                        selected_account = account
                        break
                if not selected_account:
                    await self.send_error_embed(
                        ctx, "Account Not Found",
                        f"Could not find account '{account_name}' for {target_user.display_name}"
                    )
                    return
            else:
                selected_account = valorant_client.get_linked_account(target_user.id) or accounts[0]

            mmr = await valorant_client.get_mmr(selected_account['username'], selected_account['tag'],
                                                puuid=selected_account.get('puuid'))
            if not mmr or not mmr.get('tier'):
                await self.send_error_embed(
                    ctx, "No Rank Data",
                    "Could not fetch rank. The account may be private, unranked, or the API is unavailable."
                )
                return

            rr = mmr.get('rr')
            change = mmr.get('rr_change')
            peak = mmr.get('peak')
            elo = mmr.get('elo')

            lines = [f"{mmr.get('emoji', '')} **{mmr['tier']}**" + (f" — **{rr} RR**" if rr is not None else "")]
            if change is not None:
                if change > 0:
                    lines.append(f"🟢 **+{change} RR** last game")
                elif change < 0:
                    lines.append(f"🔴 **{change} RR** last game")
                else:
                    lines.append("⚪ **±0 RR** last game")
            if peak:
                lines.append(f"🏔️ Peak: **{peak}**")
            if elo is not None:
                lines.append(f"📊 Elo: **{elo}**")

            tracker_url = f"https://tracker.gg/valorant/profile/riot/{selected_account['username']}%23{selected_account['tag']}/overview"

            await self.send_embed(
                ctx,
                f"{mmr.get('emoji', '')} Rank: {selected_account['username']}#{selected_account['tag']}",
                "\n".join(lines) + f"\n\n🔗 [View on Tracker.gg]({tracker_url})",
                color=0xff4655
            )

        except Exception as e:
            self.logger.error(f"Error in shootyrank command: {e}")
            await self.send_error_embed(ctx, "Error Fetching Rank", str(e))

    @commands.hybrid_command(
        name="shootycompare",
        description="Compare two players' Valorant stats head-to-head"
    )
    async def compare_players(self, ctx: commands.Context, player1: discord.Member,
                              player2: Optional[discord.Member] = None) -> None:
        """Head-to-head comparison of two players' competitive stats."""
        try:
            await self.defer_if_slash(ctx)

            # Default the second player to the command author
            if player2 is None:
                player2 = ctx.author

            if player1.id == player2.id:
                await self.send_error_embed(
                    ctx, "Pick Two Players",
                    "Please choose two different players to compare."
                )
                return

            # Gather stats for both players
            results = []
            for member in (player1, player2):
                account = (valorant_client.get_linked_account(member.id)
                           or next(iter(valorant_client.get_all_linked_accounts(member.id)), None))
                if not account:
                    await self.send_error_embed(
                        ctx, "No Linked Accounts",
                        f"{member.display_name} has no linked Valorant accounts",
                        view=link_view()
                    )
                    return

                stats = await valorant_client.get_player_stats(
                    account['username'], account['tag'], size=20, mode='competitive'
                )
                if stats is None:
                    await self.send_error_embed(
                        ctx, "No Match Data",
                        f"Could not fetch competitive match history for {member.display_name}."
                    )
                    return

                if not stats or stats.get('total_matches', 0) == 0:
                    await self.send_error_embed(
                        ctx, "No Stats Available",
                        f"No competitive match data found for {member.display_name}."
                    )
                    return

                results.append({'member': member, 'account': account, 'stats': stats})

            a, b = results[0], results[1]

            # Comparison rows: (label, value getter, formatter), higher is better
            # for all. A getter returns None for a stat that was never measured.
            rows = [
                ("ACS", lambda s: s.get('acs'), lambda v: f"{v:.0f}"),
                ("K/D", lambda s: s.get('kd_ratio'), lambda v: f"{v:.2f}"),
                ("KDA", lambda s: s.get('kda_ratio'), lambda v: f"{v:.2f}"),
                ("KAST", lambda s: s.get('kast_percentage'), lambda v: f"{v:.0f}%"),
                ("ADR", lambda s: s.get('adr'), lambda v: f"{v:.0f}"),
                ("HS%", lambda s: s.get('headshot_percentage'), lambda v: f"{v:.1f}%"),
                ("Win%", lambda s: s.get('win_rate'), lambda v: f"{v:.0f}%"),
                ("FB%", lambda s: s.get('first_blood_rate'), lambda v: f"{v:.1f}%"),
                ("Clutch%", lambda s: s.get('clutch_success_rate'), lambda v: f"{v:.0f}%"),
            ]

            name_a = a['member'].display_name[:9]
            name_b = b['member'].display_name[:9]
            header = f"{'Stat':<9}{name_a:<11}{name_b:<11}"
            table_lines = [header, "─" * len(header)]

            a_wins = b_wins = 0
            for label, getter, fmt in rows:
                va = getter(a['stats'])
                vb = getter(b['stats'])
                sa = UNAVAILABLE if va is None else fmt(va)
                sb = UNAVAILABLE if vb is None else fmt(vb)
                # A category is only awarded when both sides were measured
                if va is None or vb is None:
                    pass
                elif va > vb:
                    sa += " ★"
                    a_wins += 1
                elif vb > va:
                    sb += " ★"
                    b_wins += 1
                table_lines.append(f"{label:<9}{sa:<11}{sb:<11}")

            table = "```\n" + "\n".join(table_lines) + "\n```"

            if a_wins > b_wins:
                verdict = f"🏆 **{a['member'].display_name}** leads {a_wins}–{b_wins} categories"
                color = 0x00ff66
            elif b_wins > a_wins:
                verdict = f"🏆 **{b['member'].display_name}** leads {b_wins}–{a_wins} categories"
                color = 0x00ff66
            else:
                verdict = f"🤝 Dead even — {a_wins}–{b_wins}"
                color = 0xffaa00

            embed = discord.Embed(
                title="⚔️ Head-to-Head",
                description=f"**{a['member'].display_name}** vs **{b['member'].display_name}**\n{table}",
                color=color
            )
            embed.add_field(name="Verdict", value=verdict, inline=False)

            # Current ranks (best-effort)
            rank_a = await valorant_client.get_mmr(a['account']['username'], a['account']['tag'],
                                                   puuid=a['account'].get('puuid'))
            rank_b = await valorant_client.get_mmr(b['account']['username'], b['account']['tag'],
                                                   puuid=b['account'].get('puuid'))
            if (rank_a and rank_a.get('tier')) or (rank_b and rank_b.get('tier')):
                ra = f"{rank_a.get('emoji', '')} {rank_a['tier']}" if rank_a and rank_a.get('tier') else "Unranked"
                rb = f"{rank_b.get('emoji', '')} {rank_b['tier']}" if rank_b and rank_b.get('tier') else "Unranked"
                embed.add_field(
                    name="Current Rank",
                    value=f"**{a['member'].display_name}:** {ra}\n**{b['member'].display_name}:** {rb}",
                    inline=False
                )

            embed.set_footer(
                text=f"Last {a['stats']['total_matches']} vs {b['stats']['total_matches']} comp games • ★ = category leader"
            )
            await ctx.send(embed=embed)

        except Exception as e:
            self.logger.error(f"Error in shootycompare command: {e}")
            await self.send_error_embed(ctx, "Error Comparing Players", str(e))

    # Cap concurrent Henrik API requests so leaderboards don't trip rate limits
    _LEADERBOARD_CONCURRENCY = 5

    async def _gather_member_stats(self, guild: discord.Guild, size: int = 10) -> List[dict]:
        """Fetch Valorant stats for every member with a linked account, concurrently.

        Results are cached at the client/DB layer, so warm runs make no API calls;
        cold runs are bounded by a semaphore to respect Henrik API rate limits.

        Returns a list of dicts: {'member', 'account', 'stats'}.
        """
        semaphore = asyncio.Semaphore(self._LEADERBOARD_CONCURRENCY)

        async def fetch(member: discord.Member, account: dict) -> Optional[dict]:
            async with semaphore:
                try:
                    stats = await valorant_client.get_player_stats(
                        account['username'], account['tag'], size=size, mode='competitive'
                    )
                    if not stats:
                        return None
                    return {'member': member, 'account': account, 'stats': stats}
                except Exception as e:
                    self.logger.warning(f"Error getting stats for {member.display_name}: {e}")
                    return None

        tasks = []
        for member in guild.members:
            if member.bot:
                continue
            account = valorant_client.get_linked_account(member.id)
            if not account:
                continue
            tasks.append(fetch(member, account))

        results = await asyncio.gather(*tasks)
        return [r for r in results if r is not None]

    @commands.hybrid_command(
        name="shootyleaderboard",
        description="Show server leaderboard for Valorant stats (kda, kd, winrate, headshot, acs)"
    )
    @app_commands.choices(stat_type=[app_commands.Choice(name=title, value=key)
                                     for key, (title, _, _) in LEADERBOARD_STATS.items()])
    async def valorant_leaderboard(self, ctx: commands.Context, stat_type: str = "kda") -> None:
        """Show server leaderboard for various Valorant stats"""
        await self.defer_if_slash(ctx)
        
        stat_key = stat_type.lower()
        if stat_key not in LEADERBOARD_STATS:
            await self.send_error_embed(
                ctx,
                "Invalid Stat Type",
                f"Valid options: {', '.join(LEADERBOARD_STATS)}"
            )
            return
        
        try:
            await ctx.send(embed=await self._build_leaderboard(ctx.guild, stat_key),
                           view=self._leaderboard_view(stat_key))
        except Exception as e:
            self.logger.error(f"Error in leaderboard command: {e}")
            await self.send_error_embed(
                ctx,
                "Leaderboard Error",
                "Sorry, there was an error generating the leaderboard. Please try again later."
            )

    @staticmethod
    def _leaderboard_view(stat_key: str) -> discord.ui.View:
        return leaderboard_view(stat_key, {key: title for key, (title, _, _)
                                           in LEADERBOARD_STATS.items()})

    async def switch_leaderboard(self, interaction: discord.Interaction, stat_key: str) -> None:
        """Show another stat on a posted leaderboard."""
        await interaction.response.defer()
        try:
            if stat_key not in LEADERBOARD_STATS:
                stat_key = 'kda'
            await interaction.edit_original_response(
                embed=await self._build_leaderboard(interaction.guild, stat_key),
                view=self._leaderboard_view(stat_key))
        except Exception as e:
            self.logger.error(f"Error switching leaderboard: {e}")
            await interaction.followup.send(
                "Couldn't load that leaderboard. Try again in a moment.", ephemeral=True)

    async def _build_leaderboard(self, guild: discord.Guild, stat_key: str) -> discord.Embed:
        """The server's ranking for one of ``LEADERBOARD_STATS``."""
        # Collect stats for all members with linked accounts (concurrently)
        all_member_stats = await self._gather_member_stats(guild, size=10)
        # Minimum 3 matches for leaderboard
        member_stats = [
            m for m in all_member_stats if m['stats'].get('total_matches', 0) >= 3
        ]

        if not member_stats:
            return discord.Embed(
                title="🏆 Server Valorant Leaderboard",
                description="No qualifying players found (need 3+ recent matches)",
                color=0x808080
            )
        
        # Rank by the requested stat. Members without a measured value for
        # it are left off the board rather than ranked at zero.
        title_stat, stat_value, format_func = LEADERBOARD_STATS[stat_key]
        ranked = [(player_data, stat_value(player_data['stats'])) for player_data in member_stats]
        ranked = [(player_data, value) for player_data, value in ranked if value is not None]
        ranked.sort(key=lambda entry: entry[1], reverse=True)

        if not ranked:
            return discord.Embed(
                title=f"🏆 Server Leaderboard: {title_stat}",
                description="No player has this stat measured in their recent matches yet",
                color=0x808080
            )

        # Create leaderboard embed
        embed = discord.Embed(
            title=f"🏆 Server Leaderboard: {title_stat}",
            description=f"Top {min(10, len(ranked))} players based on recent matches",
            color=0xff4655
        )

        # Add top players
        leaderboard_text = []
        for i, (player_data, value) in enumerate(ranked[:10]):
            member = player_data['member']
            stats = player_data['stats']

            # Add rank emoji
            rank_emoji = "🥇" if i == 0 else "🥈" if i == 1 else "🥉" if i == 2 else f"{i+1}."

            # Additional context stats
            matches = stats.get('total_matches', 0)
            if stat_key in ["kda", "kd"]:
                context = f"({stats.get('avg_kills', 0):.1f}K avg, {matches}G)"
            elif stat_key == "winrate":
                context = f"({stats.get('wins', 0)}W-{stats.get('losses', 0)}L, {matches}G)"
            elif stat_key == "acs":
                context = f"({stats.get('kd_ratio', 0):.2f} KD, {matches}G)"
            elif stat_key == "multikill":
                mk_breakdown = stats.get('multikills', {})
                aces = mk_breakdown.get('5k', 0)
                context = f"({aces} aces, {matches}G)" if aces > 0 else f"({matches}G)"
            else:
                context = f"({matches}G)"

            leaderboard_text.append(
                f"{rank_emoji} **{member.display_name}** - {format_func(value)} {context}"
            )

        embed.add_field(
            name="🎆 Top Performers",
            value="\n".join(leaderboard_text),
            inline=False
        )

        # Server stats: the average member's value (a mean over the ranked
        # members, not a pooled total)
        total_matches = sum(p['stats'].get('total_matches', 0) for p, _ in ranked)
        total_players = len(ranked)
        avg_stat = sum(value for _, value in ranked) / total_players

        embed.add_field(
            name="📊 Server Stats",
            value=f"**Players:** {total_players}\n**Total Matches:** {total_matches}\n**Server Average:** {format_func(avg_stat)}",
            inline=True
        )

        # Add motivational message based on competition
        if len(ranked) >= 5:
            top_value = ranked[0][1]

            if ((stat_key in ['kda', 'kd'] and top_value >= 2.0) or
                (stat_key == 'winrate' and top_value >= 70) or
                (stat_key == 'headshot' and top_value >= 30) or
                (stat_key == 'acs' and top_value >= 250) or
                (stat_key == 'clutch' and top_value >= 50) or
                (stat_key == 'multikill' and top_value >= 5)):
                embed.add_field(
                    name="🔥 Competition Level",
                    value="**FIERCE COMPETITION!** 🏆\nThis server has some serious talent!",
                    inline=True
                )

        embed.set_footer(text="Use /shootystatsdetailed for tracker.gg links")
        return embed
    
    @commands.hybrid_command(
        name="shootyweaponstats",
        description="Server leaderboard of kills with a specific weapon (e.g., /shootyweaponstats Vandal)"
    )
    @app_commands.describe(weapon="The Valorant weapon to rank players by (start typing for suggestions)")
    @app_commands.autocomplete(weapon=weapon_autocomplete)
    async def weapon_leaderboard(self, ctx: commands.Context, *, weapon: str) -> None:
        """Show a server leaderboard ranking players by kills with a given weapon."""
        await self.defer_if_slash(ctx)

        # Resolve the requested weapon to a canonical name (case-insensitive)
        requested = weapon.strip()
        canonical_weapon = next(
            (w for w in VALORANT_WEAPON_LIST if w.lower() == requested.lower()),
            None
        )
        if not canonical_weapon:
            await self.send_error_embed(
                ctx,
                "Unknown Weapon",
                f"'{requested}' isn't a recognized weapon.\n"
                f"Valid weapons: {', '.join(VALORANT_WEAPON_LIST)}"
            )
            return

        try:
            # Collect stats for all members with linked accounts (concurrently),
            # then tally kills with the requested weapon
            all_member_stats = await self._gather_member_stats(ctx.guild, size=10)

            member_stats = []
            for entry in all_member_stats:
                stats = entry['stats']
                # Match weapon names case-insensitively against the player's tally
                weapon_kills = {
                    name.lower(): count
                    for name, count in stats.get('weapon_kills', {}).items()
                }
                kills = weapon_kills.get(canonical_weapon.lower(), 0)

                if kills > 0:
                    member_stats.append({
                        'member': entry['member'],
                        'kills': kills,
                        'matches': stats.get('total_matches', 0)
                    })

            if not member_stats:
                await self.send_embed(
                    ctx,
                    f"🔫 Server {canonical_weapon} Leaderboard",
                    f"No recent kills with the **{canonical_weapon}** found among linked players.",
                    color=0x808080
                )
                return

            # Sort by weapon kills (descending)
            member_stats.sort(key=lambda x: x['kills'], reverse=True)

            embed = discord.Embed(
                title=f"🔫 Server Leaderboard: {canonical_weapon} Kills",
                description=f"Top {min(10, len(member_stats))} players by **{canonical_weapon}** kills "
                            f"(based on each player's recent competitive matches)",
                color=0xff4655
            )

            leaderboard_text = []
            for i, player_data in enumerate(member_stats[:10]):
                member = player_data['member']
                kills = player_data['kills']
                matches = player_data['matches']
                rank_emoji = "🥇" if i == 0 else "🥈" if i == 1 else "🥉" if i == 2 else f"{i+1}."
                leaderboard_text.append(
                    f"{rank_emoji} **{member.display_name}** - {kills} kills ({matches}G)"
                )

            embed.add_field(
                name="🎯 Top Fraggers",
                value="\n".join(leaderboard_text),
                inline=False
            )

            total_weapon_kills = sum(p['kills'] for p in member_stats)
            embed.add_field(
                name="📊 Server Stats",
                value=f"**Players:** {len(member_stats)}\n**Total {canonical_weapon} Kills:** {total_weapon_kills}",
                inline=True
            )

            embed.set_footer(
                text="🔄 Try other weapons with /shootyweaponstats <weapon> • "
                     "Stats reflect each player's recent matches"
            )

            await ctx.send(embed=embed)

        except Exception as e:
            self.logger.error(f"Error in weapon leaderboard command: {e}")
            await self.send_error_embed(
                ctx,
                "Weapon Leaderboard Error",
                "Sorry, there was an error generating the weapon leaderboard. Please try again later."
            )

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
            embed = await self.match_tracker.manual_check_recent_match(ctx.guild, member, force_fresh=fresh)
            
            if embed:
                await ctx.send(embed=embed, view=recap_view_from_embed(embed))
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

    @commands.hybrid_command(
        name="shootystatshelp",
        description="Explains what all the Valorant statistics and badges mean"
    )
    async def stats_help(self, ctx: commands.Context) -> None:
        """Show detailed explanations of all statistics and badges"""
        embed = discord.Embed(
            title="📊 Valorant Statistics Guide",
            description="Understanding your performance metrics and badges",
            color=0xff4655
        )
        
        # Core stats explanation
        embed.add_field(
            name="📈 Core Performance Metrics",
            value=(
                "**ACS** - Average Combat Score per round\n"
                "**ADR** - Average Damage per Round\n"
                "**DD (Δ)** - Damage Delta (damage dealt - taken, per round)\n"
                "**KD** - Kill/Death ratio\n"
                "**KDA** - (Kills + Assists) / Deaths\n"
                "**KAST** - % rounds with Kill/Assist/Survived/Traded"
            ),
            inline=False
        )
        
        # Badge explanations
        embed.add_field(
            name="🔥 Fragger Badges",
            value=(
                "**🔥 Demon Fragger** - 20+ avg kills (Top tier)\n"
                "**💀 Elite Fragger** - 15-19 avg kills (Excellent)\n"
                "**⚡ Solid Fragger** - 12-14 avg kills (Good)\n"
                "**🎯 Entry Fragger** - <12 avg kills (Standard)"
            ),
            inline=True
        )
        
        embed.add_field(
            name="🤝 Support Badges",
            value=(
                "**👑 Support King** - 8+ avg assists (Amazing)\n"
                "**🤝 Team Player** - 6-7 avg assists (Great)\n"
                "**✨ Helper** - 4-5 avg assists (Good)\n"
                "**🔫 Solo Player** - <4 avg assists (Independent)"
            ),
            inline=True
        )
        
        embed.add_field(
            name="🎯 Accuracy Badges",
            value=(
                "**🎯 Headshot Machine** - 35%+ of hits are headshots\n"
                "**🔥 Sharp Shooter** - 25-34% headshots\n"
                "*No badge below 25%: shots fired are not in the match data, "
                "so shot accuracy cannot be judged*"
            ),
            inline=True
        )
        
        embed.add_field(
            name="🛡️ Survival Badges",
            value=(
                "**🛡️ Untouchable** - 80%+ survival rate\n"
                "**🏃 Escape Artist** - 70-79% survival\n"
                "**💪 Survivor** - 60-69% survival\n"
                "**💥 Risk Taker** - <60% survival"
            ),
            inline=True
        )
        
        embed.add_field(
            name="💎 Clutch Badges",
            value=(
                "**🏆 Clutch God** - 5+ clutches, 60%+ success\n"
                "**⭐ Clutch King** - 3+ clutches, 50%+ success\n"
                "**💎 Clutch Player** - 1+ clutches won\n"
                "**🎲 Learning Clutches** - No clutches yet"
            ),
            inline=True
        )
        
        embed.add_field(
            name="📊 Other Key Stats",
            value=(
                "**First Blood Rate** - % of rounds where you got first blood\n"
                "**Entry Success** - First kills / (first kills + first deaths)\n"
                "**Win/Loss Streaks** - Current & best streaks\n"
                "**Multi-kills** - 2K/3K/4K/ACE counts (enemy kills in one round)\n"
                "**Map/Agent Performance** - Win rates by map/agent (draws excluded)\n"
                "**-** means the stat was not measured for those matches"
            ),
            inline=False
        )
        
        embed.set_footer(text="Use /shootystatsdetailed to see your full stats breakdown!")
        
        await ctx.send(embed=embed)
    
    @commands.hybrid_command(
        name="shootyfun",
        description="Show fun and quirky Valorant stats with achievements"
    )
    async def fun_valorant_stats(self, ctx: commands.Context, member: Optional[discord.Member] = None) -> None:
        """Show fun stats, achievements, and quirky metrics"""
        target_user = member or ctx.author
        
        try:
            await self.defer_if_slash(ctx)
            
            # Get user's Valorant accounts
            accounts = valorant_client.get_all_linked_accounts(target_user.id)
            
            if not accounts:
                await self.send_error_embed(
                    ctx,
                    "No Linked Accounts",
                    f"{target_user.display_name} has no linked Valorant accounts",
                    view=link_view()
                )
                return
            
            # Use primary account
            selected_account = valorant_client.get_linked_account(target_user.id)
            if not selected_account:
                selected_account = accounts[0]
            
            # Aggregate competitive stats (incremental fetch + SQLite rows)
            stats = await valorant_client.get_player_stats(
                selected_account['username'],
                selected_account['tag'],
                size=20,
                mode='competitive'
            )

            if stats is None:
                await self.send_error_embed(
                    ctx,
                    "No Match Data",
                    "Could not fetch match history for fun stats analysis."
                )
                return

            if not stats or stats.get('total_matches', 0) == 0:
                await self.send_error_embed(
                    ctx,
                    "No Stats Available",
                    "No valid match data found for fun stats analysis"
                )
                return
            
            # Create tracker.gg URL for this account
            tracker_url = f"https://tracker.gg/valorant/profile/riot/{selected_account['username']}%23{selected_account['tag']}/overview"
            
            # Create fun stats embed
            embed = discord.Embed(
                title=f"🎉 Fun Stats: {selected_account['username']}#{selected_account['tag']}",
                description=f"Last {stats['total_matches']} competitive matches\n🔗 [View on Tracker.gg]({tracker_url})",
                color=0xff4655
            )
            
            # Performance Ratings/Badges
            performance_ratings = stats.get('performance_ratings', {})
            # Only awarded badges are listed: one whose inputs were never
            # measured (survival, accuracy, clutch) is simply absent.
            ratings_text = "\n".join(badge_lines(
                performance_ratings, ('fragger', 'support', 'survival', 'accuracy', 'clutch')))
            if ratings_text:
                embed.add_field(
                    name="🏆 Your Player Archetype",
                    value=ratings_text,
                    inline=False
                )
            
            # Multi-Kill Achievements
            multikills = stats.get('multikills', {})
            mk_lines = []
            for mk_type, count in multikills.items():
                if count > 0:
                    if mk_type == '5k':
                        mk_lines.append(f"🔥 **ACE COUNT:** {count} (Legendary!)")
                    elif mk_type == '4k':
                        mk_lines.append(f"💀 **4K COUNT:** {count} (Impressive!)")
                    elif mk_type == '3k':
                        mk_lines.append(f"⚡ **3K COUNT:** {count} (Nice!)")
                    elif mk_type == '2k':
                        mk_lines.append(f"✨ **2K COUNT:** {count}")
            
            analysed = has_round_analysis(stats)
            if not analysed:
                mk_text = f"{UNAVAILABLE} (no round data analysed yet)"
            else:
                mk_text = "\n".join(mk_lines) if mk_lines else "No multi-kills yet... time to pop off! 💪"
            embed.add_field(
                name="🔥 Multi-Kill Hall of Fame",
                value=mk_text,
                inline=True
            )
            
            # Streaks and Momentum
            current_win_streak = stats.get('current_win_streak', 0)
            current_loss_streak = stats.get('current_loss_streak', 0)
            max_win_streak = stats.get('max_win_streak', 0)
            max_loss_streak = stats.get('max_loss_streak', 0)
            
            streak_lines = []
            if current_win_streak > 0:
                if current_win_streak >= 5:
                    streak_lines.append(f"🔥🔥 **HOT STREAK:** {current_win_streak}W (ON FIRE!)")
                else:
                    streak_lines.append(f"🔥 **Current Win Streak:** {current_win_streak}")
            elif current_loss_streak > 0:
                if current_loss_streak >= 3:
                    streak_lines.append(f"💔💔 **Rough Patch:** {current_loss_streak}L (Shake it off!)")
                else:
                    streak_lines.append(f"💔 **Current Loss Streak:** {current_loss_streak}")
            else:
                streak_lines.append("⚖️ **Balanced** (Breaking even)")
            
            streak_lines.append(f"🏆 **Best Win Streak:** {max_win_streak}")
            if max_loss_streak > 0:
                streak_lines.append(f"😅 **Worst Loss Streak:** {max_loss_streak}")
            
            embed.add_field(
                name="📈 Momentum Tracker",
                value="\n".join(streak_lines),
                inline=True
            )
            
            # Clutch Performance
            clutches_won = stats.get('clutches_won', {})
            clutches_attempted = stats.get('clutches_attempted', {})
            clutch_success_rate = stats.get('clutch_success_rate')

            clutch_lines = []
            total_clutches_won = sum(clutches_won.values())
            if not analysed:
                clutch_lines.append(f"{UNAVAILABLE} (no round data analysed yet)")
            elif total_clutches_won > 0:
                clutch_lines.append(f"🥇 **Total Clutches Won:** {total_clutches_won}")
                clutch_lines.append(
                    f"📊 **Clutch Success Rate:** {format_stat(clutch_success_rate, '.1f', '%')}")
                
                for situation, won in clutches_won.items():
                    if won > 0:
                        attempted = clutches_attempted.get(situation, 0)
                        clutch_lines.append(f"⚔️ **{situation.upper()}:** {won}/{attempted}")
            else:
                clutch_lines.append("🎯 **No clutches yet** - Your moment awaits!")
            
            embed.add_field(
                name="🔥 Clutch Master Status",
                value="\n".join(clutch_lines),
                inline=False
            )
            
            # Specialty Stats
            first_bloods = stats.get('first_bloods', 0)
            first_deaths = stats.get('first_deaths', 0)
            entry_success_rate = stats.get('entry_success_rate')
            survival_rate = stats.get('survival_rate')
            accuracy = stats.get('accuracy')
            headshot_percentage = stats.get('headshot_percentage')

            # Entry success is opening duels won: first kills against first
            # kills plus first deaths (not first kills per round).
            entry_detail = (f" ({first_bloods} first kills, {first_deaths} first deaths)"
                            if entry_success_rate is not None else " (opening duels)")
            specialty_lines = [
                f"🎯 **Entry Success:** {format_stat(entry_success_rate, '.1f', '%')}{entry_detail}",
                f"🛡️ **Survival Rate:** {format_stat(survival_rate, '.1f', '%')} (Staying alive)",
            ]
            # Shot accuracy needs shots fired, which the match data does not
            # carry: the line only appears once it is measured.
            if accuracy is not None:
                specialty_lines.append(f"🔫 **Shot Accuracy:** {accuracy:.1f}%")
            specialty_lines.append(
                f"🎯 **Headshot Rate:** {format_stat(headshot_percentage, '.1f', '%')}")

            # Damage delta: damage dealt minus damage taken, per round (the
            # same DD as /shootystatsdetailed)
            damage_delta = stats.get('damage_delta_per_round')
            if damage_delta is None:
                pass
            elif damage_delta > 50:
                specialty_lines.append(f"💥 **Damage Dealer:** {damage_delta:+.0f} damage delta per round")
            elif damage_delta < -25:
                specialty_lines.append(f"🛡️ **Damage Sponge:** {damage_delta:+.0f} damage delta per round")
            else:
                specialty_lines.append(f"⚖️ **Balanced Fighter:** {damage_delta:+.0f} damage delta per round")

            embed.add_field(
                name="📊 Specialty Stats",
                value="\n".join(specialty_lines),
                inline=False
            )
            
            # Agent Mastery
            agent_performance = stats.get('agent_performance', {})
            if agent_performance:
                # Win rate is over decided games (a draw is not a loss)
                def decided_games(perf: dict) -> int:
                    return perf.get('decided', perf['matches'])

                best_agents = sorted(agent_performance.items(),
                                   key=lambda x: (x[1]['wins']/max(decided_games(x[1]), 1), x[1]['matches']),
                                   reverse=True)[:3]

                agent_lines = []
                for agent, perf in best_agents:
                    decided = decided_games(perf)
                    win_rate = (perf['wins'] / decided) * 100 if decided else None
                    avg_kills = perf['kills'] / max(perf['matches'], 1)
                    agent_lines.append(f"**{agent}:** {win_rate_label(win_rate)}, {avg_kills:.1f}K avg ({perf['matches']}G)")
                
                embed.add_field(
                    name="🦸 Agent Mastery Top 3",
                    value="\n".join(agent_lines),
                    inline=True
                )
            
            # Map Performance
            map_performance = stats.get('map_performance', {})
            if map_performance:
                def decided_map_games(perf: dict) -> int:
                    return perf.get('decided', perf['matches'])

                best_maps = sorted(map_performance.items(),
                                 key=lambda x: (x[1]['wins']/max(decided_map_games(x[1]), 1), x[1]['matches']),
                                 reverse=True)[:3]

                map_lines = []
                for map_name, perf in best_maps:
                    decided = decided_map_games(perf)
                    win_rate = (perf['wins'] / decided) * 100 if decided else None
                    # ADR is damage per round: the map's damage over its rounds
                    map_rounds = perf.get('rounds') or 0
                    map_adr = perf.get('round_damage', 0) / map_rounds if map_rounds else None
                    map_lines.append(f"**{map_name}:** {win_rate_label(win_rate)}, {format_stat(map_adr, '.0f')} ADR ({perf['matches']}G)")
                
                embed.add_field(
                    name="🗺️ Favorite Maps",
                    value="\n".join(map_lines),
                    inline=True
                )
            
            embed.set_footer(text="🎉 Fun stats that make you unique! • ShootyBot")
            
            await ctx.send(embed=embed)
                
        except Exception as e:
            self.logger.error(f"Error in shootyfun command: {e}")
            await self.send_error_embed(ctx, "Error Fetching Fun Stats", str(e))

async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(ValorantCommands(bot))
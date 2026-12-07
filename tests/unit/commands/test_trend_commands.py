"""/shootytrends and /shootyinsights commands and the background history sync."""

from unittest.mock import AsyncMock, MagicMock, patch

import discord
import pytest
from discord.ext import commands

import trends
from commands.trend_commands import TrendCommands
from insight_view import VIEWS, InsightState
from trend_view import TrendState


@pytest.fixture
def cog():
    instance = TrendCommands(MagicMock(spec=commands.Bot))
    instance.logger = MagicMock()
    instance.send_error_embed = AsyncMock()
    instance.defer_if_slash = AsyncMock()
    return instance


@pytest.fixture
def ctx():
    context = MagicMock(spec=commands.Context)
    context.author = MagicMock(spec=discord.Member)
    context.author.id = 111
    context.guild = MagicMock(spec=discord.Guild)
    context.send = AsyncMock()
    return context


class TestShootyInsights:
    async def test_defaults_to_caller_and_win_factors(self, cog, ctx):
        with patch('commands.trend_commands.build_insight_message',
                   AsyncMock(return_value=('view', ['file']))) as build:
            await cog.stat_insights.callback(cog, ctx)

        assert build.call_args.args[0] == InsightState(target_id=111, view='factors')
        cog.defer_if_slash.assert_awaited_once()
        ctx.send.assert_awaited_once_with(view='view', files=['file'])

    async def test_member_and_view_by_label(self, cog, ctx):
        member = MagicMock(spec=discord.Member)
        member.id = 222
        with patch('commands.trend_commands.build_insight_message',
                   AsyncMock(return_value=('view', []))) as build:
            await cog.stat_insights.callback(cog, ctx, member, 'Warm-up effect')
        # No chart, no attachment argument at all
        ctx.send.assert_awaited_once_with(view='view')
        assert build.call_args.args[0] == InsightState(target_id=222, view='warmup')

    async def test_unknown_view_is_rejected(self, cog, ctx):
        with patch('commands.trend_commands.build_insight_message', AsyncMock()) as build:
            await cog.stat_insights.callback(cog, ctx, None, 'vibes')
        build.assert_not_called()
        cog.send_error_embed.assert_awaited_once()
        assert cog.send_error_embed.call_args.args[1] == "Unknown view"

    async def test_failure_is_reported(self, cog, ctx):
        with patch('commands.trend_commands.build_insight_message',
                   AsyncMock(side_effect=RuntimeError('boom'))):
            await cog.stat_insights.callback(cog, ctx)
        assert cog.send_error_embed.call_args.args[1:] == ("Error Building Insights", 'boom')

    @pytest.mark.parametrize('value,expected', [
        ('link', 'link'), (' Stat vs stat ', 'link'), ('', None), ('nope', None)])
    def test_resolve_view(self, value, expected):
        assert TrendCommands._resolve_view(value) == expected

    def test_every_view_is_a_slash_choice(self):
        choices = TrendCommands.stat_insights.app_command._params['view'].choices
        assert [c.value for c in choices] == list(VIEWS)


class TestShootyTrends:
    async def test_defaults_to_caller_headshots_and_practice_modes(self, cog, ctx):
        with patch('commands.trend_commands.build_trend_message',
                   AsyncMock(return_value=('view', ['file']))) as build:
            await cog.stat_trends.callback(cog, ctx)

        assert build.call_args.args[0] == TrendState(
            target_id=111, stat='hs', modes=trends.DEFAULT_MODES)
        cog.defer_if_slash.assert_awaited_once()
        ctx.send.assert_awaited_once_with(view='view', files=['file'])

    async def test_member_stat_and_mode_arguments(self, cog, ctx):
        member = MagicMock(spec=discord.Member)
        member.id = 222
        with patch('commands.trend_commands.build_trend_message',
                   AsyncMock(return_value=('view', []))) as build:
            await cog.stat_trends.callback(cog, ctx, member, 'K/D', 'Team Deathmatch')
        # No chart, no attachment argument at all
        ctx.send.assert_awaited_once_with(view='view')
        assert build.call_args.args[0] == TrendState(
            target_id=222, stat='kd', modes=('teamdeathmatch',))

    @pytest.mark.parametrize('mode,expected', [
        ('all', tuple(trends.MODES)), ('practice', trends.DEFAULT_MODES),
        ('deathmatch', ('deathmatch',)), ('nonsense', trends.DEFAULT_MODES),
    ])
    def test_resolve_modes(self, mode, expected):
        assert TrendCommands._resolve_modes(mode) == expected

    async def test_unknown_stat_is_rejected_with_the_options(self, cog, ctx):
        with patch('commands.trend_commands.build_trend_message', AsyncMock()) as build:
            await cog.stat_trends.callback(cog, ctx, None, 'vibes')
        build.assert_not_called()
        assert '`hs`' in cog.send_error_embed.call_args.args[2]

    async def test_failure_reports_an_error(self, cog, ctx):
        with patch('commands.trend_commands.build_trend_message',
                   AsyncMock(side_effect=RuntimeError('boom'))):
            await cog.stat_trends.callback(cog, ctx)
        cog.send_error_embed.assert_awaited_once()
        ctx.send.assert_not_called()

    def test_slash_choices_cover_every_stat(self):
        assert len(trends.STATS) <= 25  # Discord's limit for choices and select options


class TestBackgroundSync:
    async def test_syncs_each_tracked_account(self, cog):
        accounts = [{'username': 'a', 'tag': '1', 'puuid': 'p1'},
                    {'username': 'b', 'tag': '2', 'puuid': 'p2'}]
        with patch('commands.trend_commands.database_manager') as db, \
                patch('commands.trend_commands.valorant_client') as client, \
                patch('commands.trend_commands.asyncio.sleep', AsyncMock()) as sleep:
            db.get_trend_tracked_accounts.return_value = accounts
            client.sync_light_matches = AsyncMock(return_value=0)
            await cog.sync_tracked_players.coro(cog)
        assert [c.args[0] for c in client.sync_light_matches.call_args_list] == accounts
        assert sleep.await_count == 2

    async def test_errors_do_not_kill_the_loop(self, cog):
        with patch('commands.trend_commands.database_manager') as db:
            db.get_trend_tracked_accounts.side_effect = RuntimeError('db down')
            await cog.sync_tracked_players.coro(cog)
        cog.logger.error.assert_called_once()

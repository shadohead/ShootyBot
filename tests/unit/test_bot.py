"""Tests for bot.py main bot functionality"""
import pytest
import asyncio
import logging
import sys
from unittest.mock import Mock, MagicMock, patch, AsyncMock, PropertyMock
from discord.ext import commands

# Import bot components
from bot import ShootyBot, check_requirements


class TestShootyBotInit:
    """Test ShootyBot initialization"""

    def test_init_sets_correct_attributes(self):
        """Test that bot initializes with correct attributes"""
        bot = ShootyBot()

        assert bot.match_tracker is None
        assert bot._cogs_loaded is False
        assert bot.health_check_file == ".bot_health"
        assert bot.active_session_file == ".active_session"
        assert bot.command_prefix is not None

    def test_init_sets_all_intents(self):
        """Test that bot has all intents enabled"""
        bot = ShootyBot()
        # Bot should have intents configured
        assert bot.intents is not None


class TestHealthCheckTask:
    """Test health check functionality"""

    @pytest.mark.asyncio
    async def test_health_check_creates_files(self):
        """Test that health check writes the health and active-session files"""
        bot = ShootyBot()

        # Mock the file operations
        with patch('builtins.open', create=True) as mock_open:
            mock_file = MagicMock()
            mock_open.return_value.__enter__.return_value = mock_file
            with patch.object(bot, 'count_active_sessions', return_value=0):
                await bot.health_check_task()

            opened = [c.args[0] for c in mock_open.call_args_list]
            assert ".bot_health" in opened
            assert ".active_session" in opened
            # Should write a timestamp / active marker
            assert mock_file.write.called

    @pytest.mark.asyncio
    async def test_health_check_handles_errors(self):
        """Test that health check handles file errors gracefully"""
        bot = ShootyBot()

        with patch('builtins.open', side_effect=PermissionError("Access denied")):
            with patch('logging.error') as mock_log:
                # Should not raise exception
                await bot.health_check_task()
                mock_log.assert_called()


class TestCountActiveSessions:
    """Test the active-session counter used to defer auto-updates"""

    @pytest.fixture
    def bot(self):
        """Channels 1 and 2 are for Valorant and have somebody in their queue."""
        bot = ShootyBot()
        queues = [(Mock(id=1), Mock(users={'a'})), (Mock(id=2), Mock(users={'b'}))]
        with patch.object(ShootyBot, 'guilds', ['server']), \
                patch('bot.channel_games', Mock(queues=lambda guild: queues)):
            yield bot

    def test_without_tracker_counts_every_queue(self, bot):
        assert bot.count_active_sessions() == 2

    def test_with_tracker_counts_only_stacks_in_progress(self, bot):
        """A queue that never started playing must not wedge the update guard."""
        bot.match_tracker = Mock()
        bot.match_tracker.is_stack_in_progress.side_effect = lambda channel_id, users: users == {'b'}
        assert bot.count_active_sessions() == 1


class TestStorageMonitoring:
    """Test storage monitoring task"""

    @pytest.mark.asyncio
    async def test_storage_monitoring_logs_stats(self):
        """Test that storage monitoring logs statistics"""
        stats = {'stored_matches': 100, 'matches_size_mb': 3.0,
                 'stored_accounts': 25, 'accounts_size_mb': 0.5}
        with patch('bot.database_manager.get_henrik_storage_stats', return_value=stats), \
                patch('logging.info') as mock_log:
            await ShootyBot().storage_monitoring_task()
        assert mock_log.call_args[0][0] == (
            '📊 Henrik storage: 100 matches, 25 accounts (3.5MB total)')


class TestSetupLogging:
    """Test logging configuration"""

    def test_the_log_file_cannot_grow_without_end(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        with patch('logging.basicConfig') as configured:
            ShootyBot().setup_logging()
        to_screen, to_file = configured.call_args.kwargs['handlers']
        assert to_screen.stream is sys.stdout
        to_file.maxBytes = 1000
        for number in range(1000):
            to_file.emit(logging.makeLogRecord({'msg': f'line {number}'}))
        to_file.close()
        written = {path.name: path.stat().st_size for path in tmp_path.iterdir()}
        assert set(written) == {'shooty_bot.log', 'shooty_bot.log.1'}
        assert max(written.values()) <= 1000


COGS = ["commands.session_commands", "commands.party_commands", "commands.admin_commands",
        "commands.menu_commands", "commands.faceoff_commands", "handlers.reaction_handler",
        "handlers.schedule", "handlers.queue_controls", "handlers.history_sync",
        "handlers.replay_jobs", "handlers.year_recaps", "handlers.presence_recorder",
        "handlers.map_numbers", "handlers.live_matches"]


class TestCogLoading:
    """Test cog loading functionality"""

    @pytest.mark.asyncio
    async def test_load_cogs_loads_all_cogs(self):
        """Test that all cogs are loaded"""
        bot = ShootyBot()

        with patch.object(bot, 'load_extension', new_callable=AsyncMock) as mock_load:
            with patch('logging.info'):
                await bot.load_cogs()

                assert [call[0][0] for call in mock_load.call_args_list] == COGS

    @pytest.mark.asyncio
    async def test_load_cogs_sets_flag(self):
        """Test that cog loading sets the loaded flag"""
        bot = ShootyBot()

        with patch.object(bot, 'load_extension', new_callable=AsyncMock):
            with patch('logging.info'):
                await bot.load_cogs()

                assert bot._cogs_loaded is True

    @pytest.mark.asyncio
    async def test_load_cogs_only_loads_once(self):
        """Test that cogs are only loaded once"""
        bot = ShootyBot()

        with patch.object(bot, 'load_extension', new_callable=AsyncMock) as mock_load:
            with patch('logging.info'):
                await bot.load_cogs()
                await bot.load_cogs()  # Second call

                # Should only load once
                assert mock_load.call_count == len(COGS)

    @pytest.mark.asyncio
    async def test_load_cogs_handles_errors(self):
        """Test that cog loading handles errors gracefully"""
        bot = ShootyBot()

        # Make one cog fail to load
        async def load_with_error(cog_name):
            if cog_name == "commands.admin_commands":
                raise Exception("Failed to load")

        with patch.object(bot, 'load_extension', side_effect=load_with_error):
            with patch('logging.info'):
                with patch('bot.log_error') as mock_error:
                    # Should not raise exception
                    await bot.load_cogs()

                    # Should log error
                    assert mock_error.called

    @pytest.mark.asyncio
    async def test_load_cogs_raises_if_all_fail(self):
        """Test that bot raises error if all cogs fail to load"""
        bot = ShootyBot()

        with patch.object(bot, 'load_extension', new_callable=AsyncMock, side_effect=Exception("Failed")):
            with patch('logging.info'):
                with patch('bot.log_error'):
                    with pytest.raises(RuntimeError, match="Failed to load any cogs"):
                        await bot.load_cogs()


class TestCommandSync:
    """Test command synchronization"""

    @pytest.mark.asyncio
    async def test_sync_commands_to_all_guilds(self):
        """Test that commands are synced to all guilds"""
        bot = ShootyBot()

        # Create mock guilds
        guild1 = MagicMock(name="Guild1")
        guild2 = MagicMock(name="Guild2")

        # Mock tree.sync (tree is a read-only property, so patch it)
        mock_synced_commands = [MagicMock(), MagicMock()]
        mock_tree = MagicMock()
        mock_tree.sync = AsyncMock(return_value=mock_synced_commands)

        # Patch the guilds property
        with patch.object(type(bot), 'tree', new_callable=PropertyMock, return_value=mock_tree):
            with patch.object(commands.Bot, 'guilds', new=[guild1, guild2]):
                with patch('logging.info'):
                    await bot.sync_commands()

                    # Should sync to both guilds + global
                    assert mock_tree.sync.call_count == 3

    @pytest.mark.asyncio
    async def test_sync_commands_handles_guild_errors(self):
        """Test that command sync handles individual guild errors"""
        bot = ShootyBot()

        guild1 = MagicMock(name="Guild1")
        guild2 = MagicMock(name="Guild2")

        # Make sync fail for first guild
        async def sync_with_error(guild=None):
            if guild == guild1:
                raise Exception("Sync failed")
            return []

        mock_tree = MagicMock()
        mock_tree.sync = AsyncMock(side_effect=sync_with_error)

        # Patch the guilds property
        with patch.object(type(bot), 'tree', new_callable=PropertyMock, return_value=mock_tree):
            with patch.object(commands.Bot, 'guilds', new=[guild1, guild2]):
                with patch('logging.info'):
                    with patch('bot.log_error') as mock_error:
                        # Should not raise exception
                        await bot.sync_commands()

                        # Should log error for failed guild
                        assert mock_error.called


class TestMatchTracker:
    """Test match tracker initialization"""

    @pytest.mark.asyncio
    async def test_start_match_tracker_success(self):
        """Test that match tracker starts successfully"""
        bot = ShootyBot()
        bot.loop = asyncio.get_event_loop()

        mock_tracker = MagicMock()
        mock_tracker.start_tracking = AsyncMock()

        with patch('bot.MatchTracker', return_value=mock_tracker):
            with patch('logging.info'):
                await bot.start_match_tracker()

                assert bot.match_tracker == mock_tracker

    @pytest.mark.asyncio
    async def test_start_match_tracker_handles_errors(self):
        """Test that match tracker handles errors gracefully"""
        bot = ShootyBot()
        bot.loop = asyncio.get_event_loop()

        with patch('bot.MatchTracker', side_effect=Exception("Tracker failed")):
            with patch('logging.warning') as mock_warn:
                with patch('bot.log_error'):
                    # Should not raise exception
                    await bot.start_match_tracker()

                    # Should log warning
                    assert mock_warn.called


class TestStatusUpdate:
    """What the bot's status says about the queues"""

    @pytest.fixture
    def says(self):
        """The status line, for queues of [user ids], [guests by user id], [people in
        voice], [voice channel], whether they are open."""
        async def _says(*queues):
            contexts = {}
            for i, (users, guests, voice, voice_channel, is_open) in enumerate(queues, 1):
                contexts[i] = Mock(users=[Mock(id=user) for user in users], voice_channel_id=voice_channel)
                contexts[i].get_plus_ones.side_effect = lambda user, guests=guests: guests.get(user.id, 0)
                contexts[i].get_voice_channel_user_count.return_value = voice
                contexts[i].is_open.return_value = is_open
            bot = ShootyBot()
            bot.change_presence = AsyncMock()
            # The bot was thrown out of the server with channel 9.
            bot.get_channel = lambda channel_id: None if channel_id == 9 else 'channel'
            with patch('bot.context_manager', Mock(contexts=contexts)):
                await bot.update_status_with_queue_count()
            return bot.change_presence.call_args[1]['activity'].name
        return _says

    async def test_everyone_counts_once(self, says):
        assert await says(([1, 2], {}, 0, None, True), ([2, 3], {}, 0, None, True)) == \
            '3 queued | /shooty'

    async def test_guests_count_with_whoever_brings_them(self, says):
        assert await says(([1, 2], {1: 2}, 0, None, True), ([1], {1: 1}, 0, None, True)) == \
            '4 queued | /shooty'

    async def test_a_queue_that_is_no_longer_open_does_not_count(self, says):
        assert await says(([1, 2, 3, 4], {}, 0, None, False), ([5], {}, 0, None, True)) == \
            '1 queued | /shooty'
        assert (await says(([1], {}, 0, None, False))).startswith('/shooty | v')

    async def test_a_voice_channel_counts_once(self, says):
        assert await says(([1], {}, 3, 7, True), ([], {}, 3, 7, False), ([], {}, 1, 8, False)) == \
            '1 queued, 4 in voice | /shooty'
        assert await says(([], {}, 3, 7, False)) == '3 in voice | /shooty'

    async def test_a_channel_the_bot_cannot_see_does_not_count(self, says):
        others = [([], {}, 0, None, False)] * 8
        assert (await says(*others, ([1, 2], {}, 0, None, True))).startswith('/shooty | v')


class TestMessageHandling:
    """Test message handling"""

    @pytest.mark.asyncio
    async def test_on_message_ignores_dms(self):
        """Test that DMs are ignored"""
        bot = ShootyBot()

        mock_message = MagicMock()
        mock_message.guild = None  # DM message

        bot.process_commands = AsyncMock()

        await bot.on_message(mock_message)

        # Should not process commands for DMs
        bot.process_commands.assert_not_called()

    @pytest.mark.asyncio
    async def test_on_message_processes_commands(self):
        """Test that guild messages are processed"""
        bot = ShootyBot()

        mock_message = MagicMock()
        mock_message.guild = MagicMock()  # Guild message
        mock_message.author = MagicMock()
        mock_message.content = "$help"

        bot.process_commands = AsyncMock()

        # Mock user property
        with patch.object(type(bot), 'user', new_callable=lambda: property(lambda self: MagicMock())):
            await bot.on_message(mock_message)

            # Should process commands
            bot.process_commands.assert_called_once_with(mock_message)


class TestErrorHandling:
    """Test command error handling"""

    @pytest.mark.asyncio
    async def test_command_not_found_for_shooty_commands(self):
        """Test that command not found is handled for shooty commands"""
        bot = ShootyBot()

        mock_ctx = MagicMock()
        mock_ctx.message.content = "$shootystats"
        mock_ctx.reply = AsyncMock()

        await bot.on_command_error(mock_ctx, commands.CommandNotFound())

        # Most commands became pages of the menu, so the answer opens that
        assert 'shooty:menu:open' in str(mock_ctx.reply.call_args.kwargs['view'].to_components())

    @pytest.mark.asyncio
    async def test_missing_permissions_error(self):
        """Test that missing permissions error is handled"""
        bot = ShootyBot()

        mock_ctx = MagicMock()
        mock_ctx.send = AsyncMock()
        mock_ctx.interaction = None

        error = commands.MissingPermissions(['administrator'])

        await bot.on_command_error(mock_ctx, error)

        # Should send permissions error
        assert mock_ctx.send.called
        assert 'permission' in str(mock_ctx.send.call_args[0][0]).lower()

    @pytest.mark.asyncio
    async def test_missing_required_argument_error(self):
        """Test that missing argument error is handled"""
        bot = ShootyBot()

        mock_ctx = MagicMock()
        mock_ctx.send = AsyncMock()
        mock_ctx.interaction = None

        # Create a proper parameter object
        param = MagicMock()
        param.name = "test_param"
        error = commands.MissingRequiredArgument(param)

        await bot.on_command_error(mock_ctx, error)

        # Should send missing argument message
        assert mock_ctx.send.called
        assert 'test_param' in str(mock_ctx.send.call_args[0][0])


class TestBotShutdown:
    """Test bot shutdown"""

    @pytest.mark.asyncio
    async def test_close_stops_match_tracker(self):
        """Test that bot close stops match tracker"""
        bot = ShootyBot()

        mock_tracker = MagicMock()
        mock_tracker.stop_tracking = MagicMock()
        bot.match_tracker = mock_tracker

        with patch.object(commands.Bot, 'close', new_callable=AsyncMock):
            with patch('bot.context_manager') as mock_cm:
                mock_cm.save_all_contexts = MagicMock()
                with patch('logging.info'):
                    await bot.close()

                    # Should stop tracker
                    mock_tracker.stop_tracking.assert_called_once()

    @pytest.mark.asyncio
    async def test_close_saves_contexts(self):
        """Test that bot close saves all contexts"""
        bot = ShootyBot()
        bot.match_tracker = None

        with patch.object(commands.Bot, 'close', new_callable=AsyncMock):
            with patch('bot.context_manager') as mock_cm:
                mock_cm.save_all_contexts = MagicMock()
                with patch('logging.info'):
                    await bot.close()

                    # Should save contexts
                    mock_cm.save_all_contexts.assert_called_once()


class TestRequirements:
    """Test requirement checking"""

    def test_check_requirements_with_token(self):
        """Test that requirements pass with valid token"""
        with patch('bot.BOT_TOKEN', 'valid_token_here'):
            with patch('bot.COMMAND_PREFIX', '$'):
                result = check_requirements()
                assert result is True

    def test_check_requirements_without_token(self):
        """Test that requirements fail without token"""
        with patch('bot.BOT_TOKEN', None):
            with patch('builtins.print'):
                result = check_requirements()
                assert result is False

    def test_check_requirements_without_prefix(self):
        """Test that requirements fail without command prefix"""
        with patch('bot.BOT_TOKEN', 'valid_token'):
            with patch('bot.COMMAND_PREFIX', None):
                with patch('builtins.print'):
                    result = check_requirements()
                    assert result is False

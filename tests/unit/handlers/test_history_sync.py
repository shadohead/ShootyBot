"""The background sync of the match history."""

from unittest.mock import AsyncMock, MagicMock, patch

from handlers.history_sync import HistorySync


async def sync():
    await HistorySync.sync_tracked_players.coro(HistorySync(MagicMock()))


async def test_syncs_each_tracked_account():
    accounts = [{'username': 'a', 'tag': '1', 'puuid': 'p1'},
                {'username': 'b', 'tag': '2', 'puuid': 'p2'}]
    with patch('handlers.history_sync.database_manager') as db, \
            patch('handlers.history_sync.valorant_client') as client, \
            patch('handlers.history_sync.asyncio.sleep', AsyncMock()) as sleep:
        db.get_trend_tracked_accounts.return_value = accounts
        client.sync_light_matches = AsyncMock(return_value=0)
        await sync()
    assert [c.args[0] for c in client.sync_light_matches.call_args_list] == accounts
    assert sleep.await_count == 2


async def test_errors_do_not_kill_the_loop():
    with patch('handlers.history_sync.database_manager') as db, \
            patch('handlers.history_sync.logger') as logger:
        db.get_trend_tracked_accounts.side_effect = RuntimeError('db down')
        await sync()
    logger.error.assert_called_once()

from unittest.mock import MagicMock, patch

import pytest

from valorant_client import ValorantClient


@pytest.mark.asyncio
@patch('valorant_client.database_manager.remove_valorant_account')
@patch('valorant_client.data_manager')
async def test_unlink_account_removes_database_rows(mock_data_manager, mock_remove_account):
    """Unlinking removes all of someone's accounts from the database."""
    user = MagicMock()
    user.get_all_accounts.return_value = [
        {'username': 'Player1', 'tag': 'NA1'},
        {'username': 'Player2', 'tag': 'EU1'}
    ]
    mock_data_manager.get_user.return_value = user

    assert await ValorantClient().unlink_account(1111)
    assert mock_remove_account.call_count == 2
    mock_remove_account.assert_any_call(1111, 'Player1', 'NA1')
    mock_remove_account.assert_any_call(1111, 'Player2', 'EU1')
    mock_data_manager.save_user.assert_called_once_with(1111)

"""Linking, switching and removing Riot accounts, over a real database."""

from unittest.mock import AsyncMock

import pytest

import accounts_view
import data_manager
from accounts_view import AccountButton, build_accounts, link
from database import DatabaseManager
from tests.layouts import controls, shown

ME = 700000000000000011


@pytest.fixture
def user(tmp_path, monkeypatch):
    """Somebody without an account, and a Henrik who knows everybody but Nobody."""
    monkeypatch.setattr(data_manager, 'database_manager', DatabaseManager(str(tmp_path / 'a.db')))
    people = data_manager.DataManager()
    monkeypatch.setattr(accounts_view, 'data_manager', people)

    async def look_up(name, tag):
        return None if name == 'Nobody' else dict(name=name.title(), tag=tag, puuid=f'of-{name.lower()}')
    monkeypatch.setattr(accounts_view.valorant_client, 'get_account_info', AsyncMock(side_effect=look_up))
    return people.get_user(ME)


def names(user):
    """The main account first."""
    accounts = sorted(user.get_all_accounts(), key=lambda a: a != user.get_primary_account())
    return [a['username'] for a in accounts]


async def test_an_alternate_never_replaces_the_main_account(user):
    """The old one was not the main one any more, and then nobody was."""
    assert await link(ME, 'first', 'NA1', False) is None
    assert await link(ME, 'second', 'NA1', True) is None
    assert names(user) == ['First', 'Second']
    assert await link(ME, 'third', 'NA1', False) is None
    assert names(user)[0] == 'Third' and len(names(user)) == 3
    assert await link(ME, 'THIRD', 'NA1', True) is None         # it is there, and stays the main one
    assert names(user)[0] == 'Third' and len(names(user)) == 3


async def test_the_first_account_is_the_main_one_whatever_is_ticked(user):
    assert await link(ME, 'first', 'NA1', True) is None
    assert names(user) == ['First']


async def test_an_account_that_was_renamed_is_still_one_account(user, monkeypatch):
    await link(ME, 'first', 'NA1', False)
    monkeypatch.setattr(accounts_view.valorant_client, 'get_account_info', AsyncMock(
        return_value=dict(name='Renamed', tag='EU', puuid='of-first')))
    assert await link(ME, 'renamed', 'EU', False) is None
    assert names(user) == ['Renamed']


async def test_what_can_go_wrong_is_said(user, monkeypatch):
    assert "Couldn't find **Nobody#NA1**" in await link(ME, 'Nobody', 'NA1', False)
    for k in range(accounts_view.MOST):
        assert await link(ME, f'a{k}', 'NA1', True) is None
    assert "5 accounts already" in await link(ME, 'another', 'NA1', True)
    assert await link(ME, 'a1', 'NA1', True) is None            # that is none more
    assert 'shooty:link' not in controls((await build_accounts(ME))[0])
    monkeypatch.setattr(accounts_view.valorant_client, 'get_account_info',
                        AsyncMock(side_effect=OSError("down")))
    assert "try again" in await link(ME, 'a1', 'NA1', True)


async def test_each_account_has_its_own_buttons(user):
    view, _ = await build_accounts(ME)
    assert "None yet" in shown(view) and list(controls(view)) == ['shooty:link']
    await link(ME, 'first', 'NA1', False)
    await link(ME, 'sec_ond', 'NA1', True)
    view, _ = await build_accounts(ME, "Done.")
    first, second = (accounts_view._key(a) for a in sorted(
        user.get_all_accounts(), key=lambda a: a != user.get_primary_account()))
    assert set(controls(view)) == {f'shooty:account:remove:{first}', f'shooty:account:main:{second}',
                                   f'shooty:account:remove:{second}', 'shooty:link'}
    assert "Done." in shown(view) and "Sec\\_Ond#NA1" in shown(view)
    assert 'of-' not in str(view.to_components())               # nobody's PUUID
    for custom_id in controls(view):
        if 'account' in custom_id:
            match = AccountButton.__discord_ui_compiled_template__.fullmatch(custom_id)
            assert (await AccountButton.from_custom_id(None, None, match)).custom_id == custom_id


async def test_changing_them(user):
    await link(ME, 'first', 'NA1', False)
    await link(ME, 'second', 'NA1', True)
    second = accounts_view._key(next(a for a in user.get_all_accounts() if a['username'] == 'Second'))
    assert "main account now" in AccountButton('main', second)._change(ME)
    assert names(user) == ['Second', 'First']
    # Without the main one, another one takes its place.
    assert "Removed" in AccountButton('remove', second)._change(ME)
    assert names(user) == ['First'] and user.get_primary_account()
    assert "gone already" in AccountButton('remove', second)._change(ME)

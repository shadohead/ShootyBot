"""A person's linked Riot accounts: add, remove, and which is the main one."""

import zlib
from typing import Dict, List, Optional

import discord

from data_manager import data_manager
from menu import Built, Place
from replay_view import _card, _plain
from trend_view import show
from utils import log_error
from valorant_client import valorant_client
from valorant_view import LinkButton

MOST = 5                        # accounts per person


def _name(account: Dict) -> str:
    return f"{account['username']}#{account['tag']}"


def _key(account: Dict) -> str:
    """Tells a person's accounts apart in a custom id, which can't hold any name."""
    return f"{zlib.crc32(_name(account).encode()):08x}"


async def build_accounts(user_id: int, note: Optional[str] = None) -> Built:
    accounts = data_manager.get_user(user_id).get_all_accounts()
    main = data_manager.get_user(user_id).get_primary_account()
    items: List[discord.ui.Item] = [discord.ui.TextDisplay(
        "### 🔗 Your Riot accounts" + (f"\n{note}" if note else ""))]
    if not accounts:
        items.append(discord.ui.TextDisplay(
            "None yet. Link one and your past games, your stats and your part in every "
            "recap show up by themselves."))
    for account in accounts:
        about = ("Your main account. Its rank is the one that's shown."
                 if account == main else "Counts towards your stats too.")
        items.append(discord.ui.TextDisplay(f"**{_plain(_name(account))}**\n-# {about}"))
        buttons = [AccountButton('remove', _key(account))]
        if account != main:
            buttons.insert(0, AccountButton('main', _key(account)))
        items.append(discord.ui.ActionRow(*buttons))
    if len(accounts) < MOST:
        if accounts:
            items.append(discord.ui.Separator())
        items.append(discord.ui.ActionRow(LinkButton(label="Add another" if accounts else None)))
    view = _card(*items)
    view.place = Place('accounts')
    return view, []


async def link(user_id: int, name: str, tag: str, alternate: bool) -> Optional[str]:
    """Link an account. Returns what went wrong, if anything did."""
    user = data_manager.get_user(user_id)
    accounts, main = user.get_all_accounts(), user.get_primary_account()
    try:
        found = await valorant_client.get_account_info(name, tag)
    except Exception as e:
        log_error("looking up a Riot account to link", e)
        found = None
    if not found or not found.get('puuid'):
        return (f"❌ Couldn't find **{_plain(name)}#{_plain(tag)}**. Check the spelling and the "
                "part after the #, or try again in a minute.")
    puuid = found['puuid']
    again = [a for a in accounts if a.get('puuid') == puuid]
    if len(accounts) - len(again) >= MOST:
        return f"❌ That's {MOST} accounts already. Remove one first."
    # The main account stays the main one when it is linked again as an alternate.
    primary = not alternate or main is None or main in again
    if not user.link_valorant_account(found.get('name') or name, found.get('tag') or tag, puuid,
                                      set_primary=primary):
        return "❌ That couldn't be saved. Try again in a moment."
    for old in again:                   # it was renamed since
        if _name(old) != f"{found.get('name') or name}#{found.get('tag') or tag}":
            user.remove_valorant_account(old['username'], old['tag'])
    return None


class AccountButton(discord.ui.DynamicItem[discord.ui.Button],
                    template=r'shooty:account:(?P<action>main|remove):(?P<key>[0-9a-f]{8})'):
    """Changes one of the accounts of whoever presses it."""

    def __init__(self, action: str, key: str) -> None:
        self.action, self.key = action, key
        super().__init__(discord.ui.Button(
            label="Make it the main one" if action == 'main' else "Remove",
            style=discord.ButtonStyle.secondary, custom_id=f"shooty:account:{action}:{key}"))

    @classmethod
    async def from_custom_id(cls, interaction, item, match) -> 'AccountButton':
        return cls(match['action'], match['key'])

    def _change(self, user_id: int) -> str:
        user = data_manager.get_user(user_id)
        account = next((a for a in user.get_all_accounts() if _key(a) == self.key), None)
        if account is None:
            return "That one is gone already."
        name = f"**{_plain(_name(account))}**"
        if self.action == 'main':
            user.set_primary_account(account['username'], account['tag'])
            return f"{name} is your main account now."
        user.remove_valorant_account(account['username'], account['tag'])
        return f"Removed {name}. Its games come back if you link it again."

    async def callback(self, interaction: discord.Interaction) -> None:
        note = self._change(interaction.user.id)
        await show(interaction, lambda: build_accounts(interaction.user.id, note))


DYNAMIC_ITEMS = (AccountButton,)

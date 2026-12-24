"""The stats card and the leaderboard, end to end."""

import contextlib
import io
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

import pytest

import data_manager as dm_module
import player_view
from tests import seasons
from tests.e2e.fake_discord import text_of, walk
from tests.e2e.test_queue import ALEX, MING, launch, server  # noqa: F401
from tests.matches import FakeArt
from valorant_client import valorant_client

GOLD = dict(tier='Gold 2', rr=48, rr_change=19, peak='Platinum 1')


def picture(message):
    return ' '.join(item['description'] for c in walk(message['components'])
                    for item in c.get('items', []))


def private(message):
    return bool(message['flags'] & 64)


@pytest.fixture
def ranked(launch, monkeypatch):                             # noqa: F811
    """The bot running, with Ming's and Alex_'s ranked games on record."""
    @contextlib.asynccontextmanager
    async def run():
        async with launch() as client:
            start = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(days=60)
            for seed, (who, name) in enumerate(((MING, 'Ming'), (ALEX, 'Alex')), 1):
                puuid = f'p-{name}'
                dm_module.data_manager.get_user(who).link_valorant_account(name, 'NA1', puuid)
                rows = seasons.season(60, seed, start=start, puuid=puuid)
                seasons.store(client.db, who, rows, puuid)
                client.db.store_player_match_stats_bulk([(puuid, r['match_id'], dict(
                    r, weapon_kills={'Vandal': 5 * seed}, clutches_attempted={'1v1': 1},
                    clutches_won={}, extra={'analysis_version': seasons.trends.ANALYSIS_VERSION,
                                            'analysis_valid': True})) for r in rows])
            yield client
    monkeypatch.setattr(valorant_client, 'sync_light_matches', AsyncMock(return_value=0))
    monkeypatch.setattr(valorant_client, 'get_mmr', AsyncMock(return_value=GOLD))
    monkeypatch.setattr(valorant_client, 'get_match_details', AsyncMock(return_value=None))
    monkeypatch.setattr(player_view, 'assets', FakeArt())
    monkeypatch.setattr(player_view.chart_runtime, 'render_cached',
                        AsyncMock(side_effect=lambda *_: io.BytesIO(b'picture')))
    return run


def options(message, part):
    """What a dropdown offers, by value."""
    return {o['value']: o['label'] for c in walk(message['components'])
            if part in (c.get('custom_id') or '') for o in c['options']}


async def test_the_menu_has_few_commands(server, launch):     # noqa: F811
    async with launch():
        assert sorted((c.get('type', 1), c['name']) for c in server.commands['global']) == [
            (1, 'faceoff'), (1, 'shooty'), (1, 'shootysetup'), (1, 'st'), (1, 'stsettings'),
            (2, 'Shooty stats')]
        setup = next(c for c in server.commands['global'] if c['name'] == 'shootysetup')
        assert int(setup['default_member_permissions']) == 1 << 4        # Manage Channels


async def test_everything_is_a_page_only_its_reader_sees(server, ranked, monkeypatch):   # noqa: F811
    monkeypatch.setattr('chart_runtime.render_cached',
                        AsyncMock(side_effect=lambda *_: io.BytesIO(b'picture')))
    async with ranked():
        state = await server.slash(MING, 'shooty')
        await server.until(lambda: state['followups'], "the menu")
        card = state['followups'][0]
        assert private(card) and picture(card).startswith('Ming, last 20 games, Gold 2 48 RR')
        await server.click(MING, card, 'player:arsenal')
        await server.until(lambda: 'Vandal: 300 kills' in picture(card), "the guns")
        assert options(card, 'menu:to')['goal'] == 'My goal'
        for page, sign in (('games', 'Ming: '), ('goal', 'pick a goal'), ('trends', 'Ming'),
                           ('insights', 'Ming'), ('stack', 'Ming, Alex_'), ('board', '1. Alex_: '),
                           ('sessions', 'Sessions'), ('accounts', 'Ming#NA1'),
                           ('help', 'By itself'), ('stats', 'Ming')):
            await server.click(MING, card, 'menu:to', [page])
            await server.until(lambda: f'menu:to:{page}:' in str(card['components']), page)
            assert sign in text_of(card) + picture(card), page
        assert not server.visible()


async def test_a_page_can_be_shown_to_everyone(server, ranked):               # noqa: F811
    async with ranked():
        state = await server.slash(MING, 'shooty')
        await server.until(lambda: state['followups'], "the menu")
        card = state['followups'][0]
        await server.click(MING, card, 'player:arsenal')
        await server.until(lambda: 'Vandal: 300 kills' in picture(card), "the guns")
        await server.click(MING, card, 'shooty:post')
        await server.until(server.visible, "the posted card")
        posted, = server.visible()
        # The way it looked, without the menu.
        assert 'Vandal: 300 kills' in picture(posted)
        assert not any(i in str(posted) for i in ('shooty:menu:to', 'shooty:post', 'shooty:menu:who'))
        # Somebody else looks around in a copy of their own, with a menu of their own.
        state = await server.click(ALEX, posted, 'player:places')
        await server.until(lambda: state['followups'], "a private copy")
        copy = state['followups'][0]
        assert private(copy) and 'Vandal' in picture(posted)
        assert 'versus' in options(copy, 'menu:to')


async def test_somebody_elses_stats(server, ranked):         # noqa: F811
    async with ranked():
        state = await server.user_menu(MING, 'Shooty stats', ALEX)
        await server.until(lambda: state['followups'], "Alex_'s stats")
        card = state['followups'][0]
        assert private(card) and picture(card).startswith('Alex_, last 20')
        await server.click(MING, card, 'menu:to', ['versus'])
        await server.until(lambda: '⚔️' in text_of(card), "the two of them")
        await server.click(MING, card, 'faceoff:stat', ['kd'])
        await server.until(lambda: '⚔️ K/D: ' in text_of(card), "another stat")
        assert options(card, 'menu:to')['mine'] == 'Back to my stats'
        await server.click(MING, card, 'shooty:post')
        await server.until(server.visible, "the posted face-off")
        posted, = server.visible()
        assert '⚔️ K/D: ' in text_of(posted) and 'menu:to' not in str(posted['components'])
        await server.click(MING, card, 'menu:to', ['mine'])
        await server.until(lambda: picture(card).startswith('Ming, last 20'), "the way back")
        await server.click(MING, card, 'menu:who', [str(ALEX)], {
            'users': {str(ALEX): server.people[ALEX]}})
        await server.until(lambda: picture(card).startswith('Alex_, last 20'), "looking somebody up")


async def test_what_is_typed_leads_to_the_menu(server, ranked):               # noqa: F811
    async with ranked():
        for typed in ('$shooty', '$shootystats', '$shootyhistory', '$shootyhelp stats'):
            seen = len(server.visible())
            await server.typed(ALEX, typed)
            await server.until(lambda: len(server.visible()) > seen, typed)
            answer = server.visible()[-1]
            # The button opens the menu of whoever presses it.
            state = await server.click(MING, answer, 'menu:open')
            await server.until(lambda: state['followups'], "the menu")
            card = state['followups'][0]
            assert private(card) and picture(card).startswith('Ming, last 20')


async def test_anyone_can_change_a_posted_leaderboard(server, ranked):        # noqa: F811
    async with ranked():
        state = await server.slash(MING, 'shooty')
        await server.until(lambda: state['followups'], "the menu")
        card = state['followups'][0]
        await server.click(MING, card, 'menu:to', ['board'])
        await server.until(lambda: picture(card).startswith('ACS'), "the leaderboard")
        await server.click(MING, card, 'shooty:post')
        await server.until(server.visible, "the posted leaderboard")
        board, = server.visible()
        await server.click(ALEX, board, 'shooty:leaderboard:gun', ['Vandal'])
        await server.until(lambda: '1. Alex_: 10.0' in picture(board), "a gun")
        assert picture(card).startswith('ACS')


# --- Riot accounts --------------------------------------------------------------

def riot(monkeypatch, *known):
    """Henrik, who knows these names."""
    async def look_up(name, tag):
        if name in known:
            return {'puuid': f'puuid-of-{name}', 'name': name, 'tag': tag}
    monkeypatch.setattr(valorant_client, 'get_account_info', look_up)
    monkeypatch.setattr(valorant_client, 'sync_light_matches', AsyncMock(return_value=0))
    monkeypatch.setattr(valorant_client, 'get_mmr', AsyncMock(return_value=None))


async def fill_in(server, uid, card, riot_id, alternate):    # noqa: F811
    _, form = (await server.click(uid, card, 'shooty:link'))['responses'][0]
    return await server.submit(uid, form, [riot_id, alternate], message=card)


async def test_accounts_are_all_in_one_place(server, launch, monkeypatch):    # noqa: F811
    riot(monkeypatch, 'Main', 'Second')
    async with launch():
        accounts = dm_module.data_manager.get_user(MING)
        state = await server.slash(MING, 'shooty')
        await server.until(lambda: state['followups'], "the menu")
        card = state['followups'][0]
        assert "hasn't linked" in text_of(card)
        await fill_in(server, MING, card, 'Typo#NA1', False)
        await server.until(lambda: "Couldn't find **Typo#NA1**" in text_of(card), "what went wrong")
        await fill_in(server, MING, card, 'Main#NA1', False)
        await server.until(lambda: 'link' not in text_of(card).lower(), "the first account's stats")
        await server.click(MING, card, 'menu:to', ['accounts'])
        await server.until(lambda: '**Main#NA1**' in text_of(card), "the accounts")
        assert not any('account:' in (c.get('custom_id') or '') and 'main' in c['custom_id']
                       for c in walk(card['components']))
        # An alternate one leaves the main one as it is.
        await fill_in(server, MING, card, 'Second#EU', True)
        await server.until(lambda: '**Second#EU**' in text_of(card), "both accounts")
        assert accounts.get_primary_account()['username'] == 'Main'
        await server.click(MING, card, 'account:main')
        await server.until(lambda: 'Second#EU** is your main account' in text_of(card), "the change")
        assert accounts.get_primary_account()['username'] == 'Second'
        gone = next(c['custom_id'] for c in walk(card['components'])
                    if 'account:remove' in (c.get('custom_id') or ''))
        await server.click(MING, card, gone)
        await server.until(lambda: 'Removed **' in text_of(card), "one is gone")
        assert len(accounts.get_all_accounts()) == 1 and not server.visible()
        assert 'puuid-of' not in str(card)


async def test_linking_from_a_message_everyone_sees(server, launch, monkeypatch):         # noqa: F811
    from tests.layouts import old_buttons
    from tests.e2e.fake_discord import CHANNEL
    riot(monkeypatch, 'Main')
    async with launch() as client:
        sent = await client.get_channel(CHANNEL).send('recap', view=old_buttons('m1', invite=True))
        recap = server.messages[sent.id]
        before = str(recap)
        state = await fill_in(server, MING, recap, 'Main#NA1', False)
        await server.until(lambda: state['followups'], "a private answer")
        assert private(state['followups'][0]) and str(recap) == before

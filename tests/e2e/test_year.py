"""A year is looked back on by itself, once, and everybody has their own."""

import contextlib
import re
from datetime import datetime, timedelta
from unittest.mock import AsyncMock, MagicMock

import pytest

import chart_runtime
import data_manager as dm_module
import player_view
import trend_view
import year_view
from tests.e2e.fake_discord import CHANNEL, GUILD, text_of, walk
from tests.e2e.test_player import picture, private
from tests.e2e.test_queue import ALEX, MING, SAM, launch, open_queue, server, settled  # noqa: F401
from tests.matches import FakeArt
from tests.years import Made
from utils import once
from valorant_client import valorant_client

# Two years ago, so that what is posted today is after it on every day of a year.
YEAR = datetime.now().year - 2
NAMES = {MING: 'Ming', ALEX: 'Alex'}
MINE, OURS = f'shooty:year:mine-{YEAR}', f'shooty:year:squad-{YEAR}'


def new_year(days=0, hour=12, minute=5):
    return trend_view._timezone().localize(
        datetime(YEAR + 1, 1, 1, hour, minute) + timedelta(days=days))


@pytest.fixture
def played(launch, monkeypatch):                             # noqa: F811
    """The bot running, with ``matches`` of Ming and Alex_ in that year on record."""
    @contextlib.asynccontextmanager
    async def run(matches=24):
        async with launch() as client:
            if matches and not client.db.get_linked_puuids():
                made = Made({MING: 'red0', ALEX: 'red1'}).evenings(YEAR, matches)
                for user, name in NAMES.items():
                    dm_module.data_manager.get_user(user).link_valorant_account(
                        name, 'NA1', made.puuids[user])
                made.store(client.db, NAMES)
            yield client
    monkeypatch.setattr(valorant_client, 'sync_light_matches', AsyncMock(return_value=0))
    monkeypatch.setattr(valorant_client, 'get_mmr', AsyncMock(return_value=None))
    monkeypatch.setattr(player_view, 'assets', FakeArt())
    monkeypatch.setattr(year_view, 'assets', FakeArt())
    monkeypatch.setattr(year_view, '_kept', {})
    monkeypatch.setattr(chart_runtime, 'render_cached',
                        AsyncMock(side_effect=lambda _, draw, *spec: draw(*spec)))
    return run


async def check(client, now=None):
    await client.get_cog('YearRecaps').check(now or new_year())


def ids(message):
    return [c['custom_id'] for c in walk(message['components']) if c.get('custom_id')]


def years(server):                                           # noqa: F811
    return [m for m in server.visible() if MINE in ids(m)]


async def test_the_year_comes_by_itself_and_once(server, played):            # noqa: F811
    async with played() as client:
        for early in (new_year(-1), new_year(hour=0), new_year(hour=11, minute=59)):
            await check(client, early)
        assert server.visible() == []
        await check(client)
        post, = server.visible()
        assert text_of(post).startswith(f'### 🎆 Our {YEAR}\n') and server.pings[-1] == set()
        words = picture(post)
        assert f'{YEAR}: 8 nights, 24 matches' in words
        assert 'Ming and Alex\\_: 24 matches together' in words or 'Ming and Alex_: 24' in words
        assert len(server.uploads[int(post['id'])]) == 5
        assert ids(post) == [MINE] and 'red0' not in str(post)
        await check(client, new_year(hour=13))
    async with played() as client:
        await check(client, new_year(1))
        assert server.visible() == [post]                    # nor after a restart


@pytest.mark.parametrize('days, posted', [(0, True), (3, True), (6.9, True), (7.1, False), (40, False)])
async def test_a_bot_that_was_off_is_a_few_days_late_at_most(server, played, days, posted):  # noqa: F811
    async with played() as client:
        await check(client, new_year(days))
        assert len(years(server)) == posted


async def test_too_little_to_tell_is_not_told(server, played):               # noqa: F811
    async with played(18) as client:
        await check(client)
        assert server.visible() == []


async def test_a_server_nobody_plays_in_stays_quiet(server, played):         # noqa: F811
    async with played(0) as client:
        await check(client)
        assert server.visible() == []


async def test_what_was_posted_but_never_noted_is_not_posted_again(server, played, monkeypatch):  # noqa: F811
    async with played() as client:
        with monkeypatch.context() as broken:
            broken.setattr(client.db, 'save_year_recap', MagicMock(side_effect=OSError))
            await check(client)
        post, = years(server)
        assert client.db.get_year_recaps(YEAR) == set()
        server.once.clear()                                  # Discord forgets after a few minutes
        await check(client, new_year(1))
        assert years(server) == [post] and client.db.get_year_recaps(YEAR) == {GUILD}


async def test_a_lost_answer_costs_nothing(server, played):                  # noqa: F811
    async with played() as client:
        server.lose_next = 1
        await check(client)
        assert len(years(server)) == 1
        await check(client)
        assert len(years(server)) == 1 and once('year', YEAR, GUILD) in server.once


async def test_it_waits_for_discord(server, played):                         # noqa: F811
    async with played() as client:
        server.fail_next += [('POST', 403)] * 2              # the pictures, and then the words
        await check(client)
        assert server.visible() == [] and client.db.get_year_recaps(YEAR) == set()
        await check(client, new_year(hour=13))
        assert len(years(server)) == 1


async def test_a_channel_without_pictures_gets_words(server, played):        # noqa: F811
    async with played() as client:
        server.fail_next.append(('POST', 403))
        await check(client)
        post, = years(server)
        assert '24 matches' in text_of(post) and 'Most kills: ' in text_of(post)
        assert not server.uploads[int(post['id'])] and client.db.get_year_recaps(YEAR) == {GUILD}


async def test_a_history_nobody_may_read_does_not_stop_it(server, played):   # noqa: F811
    async with played() as client:
        server.fail_next.append(('GET', 403))
        await check(client)
        assert len(years(server)) == 1


async def test_a_queue_for_something_else_never_gets_it(server, played):     # noqa: F811
    """Neither a queue nor a session says that a channel is for Valorant."""
    server.channel_name = 'gym'
    async with played() as client:
        queue = await open_queue(server)
        await server.react(ALEX, queue, '👍')
        await settled(client)
        await check(client)
        assert years(server) == []
        client.db.save_night_recap(GUILD, CHANNEL, 1, 'match-1')
        await check(client)                                  # but there a night's recap went
        assert len(years(server)) == 1


async def test_everybody_has_their_own(server, played):                      # noqa: F811
    async with played() as client:
        await check(client)
        post, = server.visible()
    async with played() as client:                           # it still works after a restart
        state = await server.click(ALEX, post, MINE)
        await server.until(lambda: state['followups'], "the private year")
        card, = state['followups']
        assert private(card) and f"Alex\\_'s {YEAR}" in text_of(card)
        assert 'Partner in crime: Ming, 24 matches, 16-8 together' in picture(card)
        assert server.visible() == [post] and 'Our' in text_of(post)
        assert all(len(one) <= 100 and not re.search('red[01]|puuid', one) for one in ids(card))

        await server.click(ALEX, card, OURS)
        await server.until(lambda: f'Our {YEAR}' in text_of(card), "everybody's in its place")
        await server.click(ALEX, card, MINE)
        await server.until(lambda: "Alex" in text_of(card), "the way back")
        await server.click(ALEX, card, 'shooty:post')
        await server.until(lambda: len(server.visible()) == 2, "the posted one")
        shared = server.visible()[-1]
        assert not private(shared) and picture(shared) == picture(card)
        assert not any('post' in one or 'menu' in one for one in ids(shared))

        # Under a posted one, everybody still gets their own answer.
        state = await server.click(MING, shared, OURS)
        await server.until(lambda: state['followups'], "the squad's, in private")
        assert private(state['followups'][0]) and picture(shared) == picture(card)
        await settled(client)


async def test_who_has_no_account_is_offered_to_link_one(server, played):    # noqa: F811
    async with played() as client:
        await check(client)
        post, = server.visible()
        state = await server.click(SAM, post, MINE)
        await server.until(lambda: state['followups'], "the answer")
        card, = state['followups']
        assert 'Link your Riot account' in text_of(card) and 'shooty:link' in ids(card)
        assert not any('post' in one for one in ids(card))


async def test_it_is_a_page_of_the_menu(server, played, monkeypatch):        # noqa: F811
    monkeypatch.setattr(year_view, 'current', lambda: YEAR)
    async with played():
        state = await server.slash(MING, 'shooty')
        await server.until(lambda: state['followups'], "the menu")
        card = state['followups'][0]
        await server.click(MING, card, 'menu:to', ['year'])
        await server.until(lambda: f"Ming's {YEAR}" in text_of(card), "the year")
        assert f'shooty:post:year:{MING}:mine-{YEAR}' in ids(card)
        monkeypatch.setattr(year_view, 'current', lambda: YEAR - 1)
        await server.click(MING, card, 'menu:to', ['year'])
        await server.until(lambda: 'Not enough' in text_of(card), "a year without matches")
        assert 'saw none of yours' in text_of(card) and not any('post' in one for one in ids(card))

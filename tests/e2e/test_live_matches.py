"""A match starts, and what there is to know about its map is there while it loads."""

import asyncio
import contextlib
import sys
import time
from io import BytesIO
from types import SimpleNamespace

import discord
import pytest

import data_manager as dm_module
import live_store
import map_brief
from tests import evenings, maps
from tests.e2e.fake_discord import CHANNEL, FITNESS, GUILD, text_of
from tests.e2e.test_maps import mapped  # noqa: F401
from tests.e2e.test_presence import DETECTED, in_match
from tests.e2e.test_queue import (        # noqa: F401
    ALEX, MING, SAM, launch, media, open_queue, react, server)

IN_MENU = {'application_id': '1443350165678198935', 'party': {'id': 'x', 'size': [2, 5]}}


@pytest.fixture
def live(launch, monkeypatch):                                          # noqa: F811
    """The bot with the briefs on, and Ming and Alex_ in the queue with the game open.
    ``briefs`` is every one that was made: its map, and for whom."""
    briefs = []

    async def build(map_name, members, bot):
        briefs.append((map_name, sorted(m.id for m in members)))
        return SimpleNamespace(file=lambda: discord.File(BytesIO(b'a picture'), 'brief.jpg'),
                               alt=f'All about {map_name}', in_words=lambda: f'In words: {map_name}')

    @contextlib.asynccontextmanager
    async def run(on=True, channel=CHANNEL, queued=True):
        monkeypatch.setattr('config.MAP_BRIEFS', on)
        async with launch() as client:
            cog = sys.modules['handlers.live_matches']
            monkeypatch.setattr(cog, 'SETTLE_SECONDS', 0.05)
            monkeypatch.setattr(cog, 'ASK_SECONDS', 0.1)
            for person in (evenings.NOVA._replace(id=MING), evenings.MIKA._replace(id=ALEX)):
                if not client.db.get_linked_accounts([person.puuid]):
                    evenings.history(client.db, person)
                dm_module.data_manager.get_user(person.id).link_valorant_account(
                    person.name, 'NA1', person.puuid)
            guild = client.get_guild(GUILD)
            if queued:
                client.contexts.get_context(channel).bot_soloq_user_set = {
                    guild.get_member(MING), guild.get_member(ALEX)}
            yield client
    monkeypatch.setattr(map_brief, 'build', build)
    return SimpleNamespace(run=run, briefs=briefs)


async def shows(server, client, uid, *activities):                      # noqa: F811
    await server.shows(uid, *activities)
    member = client.get_guild(GUILD).get_member(uid)
    await server.until(lambda: len(member.activities) == len(activities), "it shows")


async def ready(server, client):                                        # noqa: F811
    await shows(server, client, MING, DETECTED, IN_MENU)
    await shows(server, client, ALEX, DETECTED)


async def quiet(client):
    """Whatever a change of presence sets off is done."""
    await asyncio.sleep(0.4)
    async with client.get_cog('LiveMatches')._lock(GUILD):
        pass


def recap(client, players, began, length=2400):
    client.dispatch('match_recap', client.get_guild(GUILD), {'metadata': {
        'game_start': began, 'game_length': length}}, players)


async def test_the_brief_is_there_while_the_map_loads_and_leaves_with_the_recap(server, live):  # noqa: F811
    async with live.run() as client:
        await ready(server, client)
        assert not server.visible()
        await server.shows(MING, DETECTED, in_match('Sunset'))
        await server.until(server.visible, "the brief")
        post, = server.visible()
        assert 'brief.jpg' in media(post) and 'All about Sunset' in str(post)
        assert int(post['channel_id']) == CHANNEL
        assert post['flags'] & 4096 and not server.pings[-1]            # no notification
        # Whatever else their Discord shows of this match, it stays the only one.
        await server.shows(ALEX, DETECTED, in_match('Sunset'))
        await server.shows(MING, DETECTED)
        await server.shows(MING, DETECTED, in_match('Sunset', party={'id': 'x', 'size': [3, 5]}))
        await quiet(client)
    async with live.run() as client:
        await server.shows(ALEX, DETECTED, IN_MENU)
        await server.shows(ALEX, DETECTED, in_match('Sunset'))
        await shows(server, client, MING, DETECTED, in_match('Sunset'))
        await quiet(client)
        assert server.visible() == [post] and live.briefs == [('Sunset', [MING, ALEX])]
        # The match before this one is found late, which says nothing about this one.
        recap(client, [MING, ALEX], time.time() - 3000)
        await quiet(client)
        assert server.visible() == [post]
        recap(client, [ALEX], time.time() - 30)
        await server.until(lambda: not server.visible(), "the brief leaves")


@pytest.mark.parametrize('score, told', [('0 - 0', True), ('1 - 0', False)])
async def test_a_match_that_starts_during_a_restart(server, live, score, told):      # noqa: F811
    async with live.run() as client:
        await ready(server, client)
        queue = await open_queue(server)
        await react(server, ALEX, queue, '👍', '**2/5**')
    await server.shows(MING, DETECTED, in_match('Sunset', score))
    async with live.run(queued=False) as client:
        if told:
            await server.until(lambda: len(server.visible()) == 2, "the brief")
        await quiet(client)
        assert len(live.briefs) == told and len(server.visible()) == 1 + told


async def test_the_next_match_takes_its_place_and_a_map_comes_once_a_night(server, live):  # noqa: F811
    async with live.run() as client:
        await ready(server, client)
        for where, expected in (('Sunset', ['Sunset']), ('Bind', ['Bind']), ('Sunset', [])):
            await server.shows(MING, DETECTED, IN_MENU)
            await server.shows(MING, DETECTED, in_match(where))
            await quiet(client)
            assert [where in str(post) for post in server.visible()] == [True] * len(expected)
            noticed_earlier(client, 1800)
        assert [name for name, _ in live.briefs] == ['Sunset', 'Bind']


async def test_when_the_map_is_not_shown_anybody_can_say_it(server, live):    # noqa: F811
    async with live.run() as client:
        await ready(server, client)
        await server.shows(MING, DETECTED, in_match('Agent Select', ''))
        await server.until(server.visible, "the question")
        question, = server.visible()
        assert text_of(question) == "**Which map?**" and question['flags'] & 4096
        assert 'Ascent' in str(question['components']) and not live.briefs
    async with live.run() as client:
        await server.click(SAM, question, ':Ascent')
        await server.until(lambda: 'brief.jpg' in media(question), "the brief")
        assert server.visible() == [question] and 'Which' not in text_of(question)
        assert live.briefs == [('Ascent', [MING, ALEX])]


async def test_the_question_answers_itself_when_the_map_shows(server, live):  # noqa: F811
    async with live.run() as client:
        await ready(server, client)
        await server.shows(MING, DETECTED, in_match('Agent Select', ''))
        await server.until(server.visible, "the question")
        question, = server.visible()
        await server.shows(MING, DETECTED, in_match('Bind'))
        await server.until(lambda: 'brief.jpg' in media(question), "the brief")
        await quiet(client)
        assert server.visible() == [question] and len(live.briefs) == 1


def noticed_earlier(client, seconds):
    """Every match so far began this much longer ago."""
    with contextlib.closing(client.db._get_connection()) as conn, conn:
        conn.execute("UPDATE live_matches SET began = began - ?", (seconds,))


async def test_an_answer_after_the_first_round_is_too_late(server, live):     # noqa: F811
    async with live.run() as client:
        await ready(server, client)
        await server.shows(MING, DETECTED, in_match('Agent Select', ''))
        await server.until(server.visible, "the question")
        question, = server.visible()
        await server.shows(MING, DETECTED, {**in_match('', ''), 'details': 'Competitive 1 - 0'})
        await quiet(client)
        state = await server.click(SAM, question, ':Ascent')
        await server.until(lambda: state['followups'], "the answer")
        assert state['followups'][0]['flags'] & 64 and not server.visible() and not live.briefs


@pytest.mark.parametrize('how', ['a round is over', 'time is up'])
async def test_a_question_nobody_answers_leaves(server, live, how):           # noqa: F811
    async with live.run() as client:
        await ready(server, client)
        await server.shows(MING, DETECTED, in_match('Agent Select', ''))
        await server.until(server.visible, "the question")
        await client.get_cog('LiveMatches').tidy()
        assert server.visible()
        if how == 'time is up':
            noticed_earlier(client, 240)
        else:
            await server.shows(MING, DETECTED, {**in_match('', ''), 'details': 'Competitive 1 - 0'})
            await quiet(client)
        await client.get_cog('LiveMatches').tidy()
        assert not server.visible() and not live.briefs


@pytest.mark.parametrize('hours', [2, 13])
async def test_a_brief_leaves_without_a_recap_too(server, live, hours):       # noqa: F811
    """As after an unrated match, or when the bot was off for the rest of the evening."""
    async with live.run() as client:
        await ready(server, client)
        await server.shows(MING, DETECTED, in_match('Bind'))
        await server.until(server.visible, "the brief")
        noticed_earlier(client, 3600)               # the longest match isn't over by then
        await client.get_cog('LiveMatches').tidy()
        post, = server.visible()
        noticed_earlier(client, (hours - 1) * 3600)
    async with live.run():
        await server.until(lambda: post not in server.visible(), "the old brief leaves", timeout=5)


async def test_a_message_that_could_not_be_taken_away_is_tried_again(server, live):    # noqa: F811
    async with live.run() as client:
        await ready(server, client)
        await server.shows(MING, DETECTED, in_match('Bind'))
        await server.until(server.visible, "the brief")
        noticed_earlier(client, 7200)
        server.fail_next.append(('DELETE', 400))
        await client.get_cog('LiveMatches').tidy()
        assert server.visible()
        await client.get_cog('LiveMatches').tidy()
        assert not server.visible()


async def test_nothing_to_say_and_a_match_long_over(server, live, monkeypatch):   # noqa: F811
    async def nothing(*_):
        return None
    async with live.run() as client:
        await ready(server, client)
        monkeypatch.setattr(map_brief, 'build', nothing)
        for _ in range(2):
            await server.shows(MING, DETECTED, IN_MENU)
            await server.shows(MING, DETECTED, in_match('Agent Select', ''))
            await server.until(server.visible, "the question")
            question, = server.visible()
            state = await server.click(SAM, question, ':Ascent')
            await server.until(lambda: state['followups'], "the answer")
            assert state['followups'][0]['flags'] & 64 and not server.visible()
            monkeypatch.setattr(live_store, 'EVENING', 0)
        await server.shows(MING, DETECTED, in_match('Bind'))
        await quiet(client)
        assert not server.visible()


async def test_without_the_right_to_attach_it_goes_out_in_words(server, live):    # noqa: F811
    async with live.run() as client:
        await ready(server, client)
        server.fail_next.append(('POST', 403))
        await server.shows(MING, DETECTED, in_match('Bind'))
        await server.until(server.visible, "the brief")
        assert text_of(server.visible()[0]) == 'In words: Bind'


@pytest.mark.parametrize('case', ['off', 'late', 'alone', 'league', 'gym', 'another mode', 'not linked'])
async def test_when_nothing_is_posted(server, live, case):                  # noqa: F811
    async with live.run(on=case != 'off', channel=FITNESS if case == 'gym' else CHANNEL) as client:
        await ready(server, client)
        shown = in_match('Bind', '1 - 0' if case == 'late' else '0 - 0')
        if case == 'alone':
            shown['party'] = {'id': 'x', 'size': [1, 5]}
        if case == 'league':
            await shows(server, client, ALEX, {'name': 'League of Legends'})
        if case == 'another mode':
            shown['details'] = 'Deathmatch (Bind) 0 - 0'
        await server.shows(SAM if case == 'not linked' else MING, DETECTED, shown)
        await quiet(client)
        assert not server.visible() and not live.briefs


async def test_a_voice_channel_is_enough(server, live):                     # noqa: F811
    async with live.run(channel=FITNESS) as client:
        await ready(server, client)
        await server.join_voice(MING)
        await server.join_voice(ALEX)
        await server.shows(MING, DETECTED, in_match('Bind'))
        await server.until(server.visible, "the brief")
        assert int(server.visible()[0]['channel_id']) == CHANNEL


async def test_the_brief_is_what_is_known_about_the_map(server, mapped, monkeypatch):    # noqa: F811
    """With the real one, from their games to the message."""
    async with mapped() as client:
        monkeypatch.setattr(sys.modules['handlers.live_matches'], 'SETTLE_SECONDS', 0.05)
        guild = client.get_guild(GUILD)
        for person, puuid in ((MING, 'me'), (ALEX, 'you')):
            dm_module.data_manager.get_user(person).link_valorant_account(puuid, 'NA1', puuid)
        client.contexts.get_context(CHANNEL).bot_soloq_user_set = {
            guild.get_member(MING), guild.get_member(ALEX)}
        await ready(server, client)
        await server.shows(MING, DETECTED, in_match(maps.NAME))
        await server.until(server.visible, "the brief")
        post, = server.visible()
        assert 'map.jpg' in media(post)
        for words in ('Testmap: 6 of 6 won together', 'Attack: Plant A here. 80% won, rest of A 70%.',
                      'Defense: Hold A Site.'):
            assert words in str(post), words

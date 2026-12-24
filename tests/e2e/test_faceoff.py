"""Face-offs, end to end: asked for with a command or under a recap, and there for everybody."""

import re

import data_manager as dm_module
from match_view import build_page
from tests.e2e.fake_discord import CHANNEL, text_of, walk
from tests.e2e.test_player import options, picture, private
from tests.e2e.test_queue import ALEX, MING, SAM, launch, server  # noqa: F401
from tests.e2e.test_sessions import US, ago, labels, playing  # noqa: F401
from tests.evenings import Person, match
from valorant_client import valorant_client


def controls(message):
    return [c['custom_id'] for c in walk(message['components']) if c.get('custom_id')]


async def test_who_was_more_accurate(server, playing):                       # noqa: F811
    async with playing():
        state = await server.slash(MING, 'faceoff', player=ALEX, stat='hs')
        await server.until(lambda: state['followups'], "the answer")
        posted, = server.visible()
        assert re.match(r"### ⚔️ Headshots: \S+ beats \S+, [\d.]+% to [\d.]+%\n", text_of(posted))
        assert '2 games together' in text_of(posted) and 'Headshots: ' in picture(posted)
        assert not private(posted) and server.pings[-1] == set()
        assert 'red0' not in str(posted) and not server.rejections
    async with playing():
        # After a restart, somebody who isn't in it switches the stat, and then the games.
        await server.click(SAM, posted, 'faceoff:stat', ['all'])
        await server.until(lambda: 'Headshots:' not in text_of(posted), "everything")
        assert re.match(r"### ⚔️ (\S+ beats \S+ \d-\d|\S+ and \S+ are even)\n", text_of(posted))
        assert list(options(posted, 'faceoff:games')) == ['n', 'm', '20', 'all']
        await server.click(SAM, posted, 'faceoff:games', ['20'])
        await server.until(lambda: 'last 20 ranked games' in text_of(posted), "other games")
        await server.click(ALEX, posted, 'faceoff:games', ['n'])
        await server.until(lambda: '2 games together' in text_of(posted), "that night again")
        assert server.visible() == [posted]


async def test_three_of_them(server, playing):                               # noqa: F811
    async with playing() as client:
        sam = Person(SAM, 'Sam', 'red2')
        dm_module.data_manager.get_user(SAM).link_valorant_account('Sam', 'NA1', 'red2')
        match(client.db, [*US, sam], ago(200), (13, 9), name='three')
        state = await server.slash(MING, 'faceoff', player=ALEX, player2=SAM, player3=MING)
        await server.until(lambda: state['followups'], "the answer")
        posted, = server.visible()
        assert '1 game together' in text_of(posted) and not server.rejections
        assert all(name in picture(posted) for name in ('Ming', 'Alex_', 'Sam'))


async def test_somebody_who_never_linked(server, playing):                   # noqa: F811
    async with playing():
        state = await server.slash(MING, 'faceoff', player=SAM)
        await server.until(lambda: state['followups'], "the answer")
        posted, = server.visible()
        assert "**Sam** hasn't linked" in text_of(posted) and controls(posted) == ['shooty:link']
        state = await server.slash(MING, 'faceoff', player=MING)
        (kind, answer), = state['responses']
        assert 'always a tie' in answer['content'] and answer['flags'] & 64


async def test_the_button_under_a_session_recap(server, playing):            # noqa: F811
    async with playing():
        state = await server.slash(ALEX, 'shooty')
        await server.until(lambda: state['followups'], "the menu")
        card = state['followups'][0]
        await server.click(ALEX, card, 'menu:to', ['sessions'])
        await server.until(lambda: '1 win, 1 loss' in picture(card), "the list")
        await server.click(ALEX, card, 'session:open', ['last-week-1'])
        await server.until(lambda: 'Session recap: 1 win, 1 loss' in text_of(card), "the session")
        await server.click(ALEX, card, 'shooty:post')
        await server.until(server.visible, "the posted session")
        recap, = server.visible()
        before = str(recap)
        valorant_client.sync_light_matches.reset_mock()

        state = await server.click(MING, recap, 'faceoff:open')
        await server.until(lambda: state['followups'], "the question")
        question = state['followups'][0]
        # Ming is in it and only has to say who else.
        assert private(question) and list(options(question, 'faceoff:who').values()) == ['Alex_']
        await server.click(MING, question, 'faceoff:about', ['kast'])
        await server.until(lambda: ':kast:' in str(question['components']), "the stat")
        assert len(server.visible()) == 1
        await server.click(MING, question, 'faceoff:who', [str(ALEX)])
        await server.until(lambda: len(server.visible()) == 2, "the answer for everybody")
        posted = server.visible()[-1]
        assert '⚔️ KAST: ' in text_of(posted) and '2 games together' in text_of(posted)
        assert str(recap) == before and not server.rejections
        valorant_client.sync_light_matches.assert_not_called()


async def test_the_button_on_the_match_page(server, playing, monkeypatch):    # noqa: F811
    async with playing() as client:
        replay = match(client.db, US, ago(90), (13, 8), 'Haven', name='tonight')

        async def saved(match_id):
            return replay
        monkeypatch.setattr(valorant_client, 'get_replay', saved)
        channel = client.get_channel(CHANNEL)
        page, files = await build_page('tonight', 'scores', channel.guild, client)
        sent = await channel.send(view=page, files=files)
        shown = server.messages[sent.id]
        assert labels(shown)[-1] == 'Face-off'
        state = await server.click(SAM, shown, 'faceoff:open')
        await server.until(lambda: state['followups'], "the question")
        question = state['followups'][0]
        # Sam wasn't there and picks both of them.
        await server.click(SAM, question, 'faceoff:who', [str(MING), str(ALEX)])
        await server.until(lambda: len(server.visible()) == 2, "the answer for everybody")
        posted = server.visible()[-1]
        assert re.search(r"-# Haven, <t:\d+:D>", text_of(posted))
        assert ':m:tonight:' in str(posted['components']) and not server.rejections

"""A match recap and its page, end to end against the fake Discord."""

import asyncio
import contextlib
from unittest.mock import AsyncMock

import pytest

import chart_runtime
import match_tracker
import match_view
import rank_ups
import recap_posts
from tests.e2e.fake_discord import CHANNEL, GUILD, text_of, walk
from tests.e2e.test_queue import (  # noqa: F401
    ALEX, MING, SAM, launch, lines, media, open_queue, played, server, settled, videos)
from tests.layouts import old_buttons
from tests.matches import FakeArt, game
from valorant_client import valorant_client

RENDER = chart_runtime.render


@pytest.fixture
def recap(played, monkeypatch):  # noqa: F811
    """The bot running, with a function that posts a match as the tracker does."""
    async def post(client, match):
        monkeypatch.setattr(chart_runtime, 'render', RENDER)
        monkeypatch.setattr(match_view, 'assets', FakeArt())
        monkeypatch.setattr(recap_posts, 'RECAP_ROUNDS', False)
        monkeypatch.setattr(rank_ups, 'check', AsyncMock(return_value=({}, [])))
        valorant_client.record_match_stats_for_players(match, ['red0', 'red1'])
        guild = client.get_channel(CHANNEL).guild
        everyone = match['players']['all_players']
        await recap_posts.RecapPosts(client).post(guild, match, [
            {'member': guild.get_member(uid), 'account': {'puuid': p['puuid']}, 'player_data': p}
            for uid, p in zip((MING, ALEX), everyone)])
    return post


def views(message):
    return {c['label']: bool(c.get('disabled')) for c in walk(message['components'])
            if c['type'] == 2}


async def test_a_match_ends_and_everyone_can_look_into_it(server, played, recap):  # noqa: F811
    async with played() as client:
        await recap(client, game('rrbrrbrrrrbrrrrr', match_id='match-9'))
        post = server.visible()[-1]
        assert text_of(post).startswith("🏆 **Victory 13-3** on Testmap\n") and not server.pings[-1]
        # One picture below the other, as wide as Discord shows them.
        assert [c['type'] for c in post['components']] == [10, 12, 12, 17, 1]
        assert list(server.uploads[int(post['id'])]) == ['match-1.jpg', 'match-2.jpg']
        assert [c['label'] for c in walk(post['components']) if c['type'] == 2] == [
            'Match stats', 'My review', 'All rounds']
        before = str(post)

        # Two people look at different things at once, and the channel sees none of it.
        pages = {}
        for who in (SAM, ALEX):
            state = await server.click(who, post, 'advstats')
            await server.until(lambda: state['followups'], "the page")
            pages[who] = state['followups'][0]
            assert pages[who]['flags'] & 64 and "Testmap: Victory 13-3" in text_of(pages[who])
            assert views(pages[who])['Scores'] and 'match-scores.png' in media(pages[who])
        for label, view in (('Duels', 'duels'), ('Rounds', 'rounds'), ('Team', 'team')):
            await server.click(SAM, pages[SAM], f'shooty:match:{view}')
            await server.until(lambda: f'match-{view}.png' in media(pages[SAM]), view)
            assert [name for name, off in views(pages[SAM]).items() if off] == [label]
        assert 'match-scores.png' in media(pages[ALEX])
        assert str(post) == before and server.visible()[-1] is post


async def test_a_page_survives_a_restart(server, played, recap, monkeypatch):  # noqa: F811
    async with played() as client:
        await recap(client, game('rrb', match_id='match-9'))
        post = server.visible()[-1]
    async with played():
        monkeypatch.setattr(chart_runtime, 'render', RENDER)
        state = await server.click(SAM, post, 'advstats')
        await server.until(lambda: state['followups'], "the page")
        assert 'match-scores.png' in media(state['followups'][0])


async def test_a_recap_from_long_ago_without_a_replay_says_so(server, played):  # noqa: F811
    async with played() as client:
        sent = await client.get_channel(CHANNEL).send('recap', view=old_buttons('gone'))
        state = await server.click(SAM, server.messages[sent.id], 'advstats')
        await server.until(lambda: state['followups'], "the answer")
        assert 'No stats for this match' in text_of(state['followups'][0])
        assert state['followups'][0]['flags'] & 64


async def test_who_can_still_link_an_account_is_asked_to(server, played, recap):  # noqa: F811
    """Only while somebody without one is around, and also once the rounds are there."""
    from replay_posts import _lead_there
    async with played() as client:
        queue = await open_queue(server)
        for uid, count in ((ALEX, 2), (SAM, 3)):
            await recap(client, game('rrb', match_id=f'match-{uid}'))
            assert 'Link my Riot account' not in views(server.visible()[-1])
            await server.react(uid, queue, '👍')
            await server.until(lambda: f'**{count}/5**' in lines(queue), "joined")
        await recap(client, game('rrb', match_id='match-9'))
        post = server.visible()[-1]
        assert list(views(post)) == ['Match stats', 'My review', 'All rounds', 'Link my Riot account']
        message = await client.get_channel(CHANNEL).fetch_message(int(post['id']))
        await _lead_there(message, 'match-9', 'https://discord.com/channels/1/2')
        await server.until(lambda: 'https://discord.com/channels/1/2' in str(post), "the link")
        assert 'Link my Riot account' in views(post)
        await settled(client)


async def test_whatever_comes_later_joins_the_recap(server, played, recap, monkeypatch):  # noqa: F811
    """The link to the rounds and a rank that wasn't known yet can come at the
    same moment, and Discord only takes a recap as a whole."""
    from replay_posts import _lead_there
    async with played() as client:
        await recap(client, game('r' * 13, match_id='match-9'))
        post = server.visible()[-1]
        before, uploads = text_of(post), dict(server.uploads[int(post['id'])])
        message = await client.get_channel(CHANNEL).fetch_message(int(post['id']))
        ours = [{'member': message.guild.get_member(uid), 'account': {'puuid': puuid},
                 'player_data': {'currenttier_patched': 'Gold 1', 'puuid': puuid}}
                for uid, puuid in ((MING, 'red0'), (ALEX, 'red1'))]
        monkeypatch.setattr(rank_ups, 'RETRY_SECONDS', 0)
        monkeypatch.setattr(rank_ups, 'check', AsyncMock(side_effect=[
            ({MING: 'Gold 2'}, ours[1:]), ({ALEX: 'Gold 3'}, [])]))
        link = 'https://discord.com/channels/1/2'
        await asyncio.gather(rank_ups.follow_up([message], ours, 'match-9', {}, ours),
                             _lead_there(message, 'match-9', link))
        text = text_of(post)
        assert text.count(rank_ups.TITLE) == 1 and link in str(post['components'])
        assert text.index('**Gold 2**') < text.index('**Gold 3**') < text.index('GG')
        # Nothing else is different, and the pictures are the ones that came with it.
        assert all(line in text for line in before.split('\n'))
        assert [c['type'] for c in post['components']] == [10, 12, 12, 17, 1]
        assert server.uploads[int(post['id'])] == uploads and 'attachment_id' in str(post['components'])
        assert not any(server.pings)
        # Its buttons still work.
        state = await server.click(SAM, post, 'advstats')
        await server.until(lambda: state['followups'], "the page")


# --- when Discord doesn't answer ----------------------------------------------

@pytest.fixture
def tracked(played, recap, monkeypatch):  # noqa: F811
    """The bot running, with a tracker that has just been told about a match."""
    @contextlib.asynccontextmanager
    async def run():
        async with played() as client:
            await recap(client, game('rrbrr', match_id='match-8'))
            match = game('bbr', match_id='match-9')
            match['metadata']['game_length'] = 2400
            monkeypatch.setattr(valorant_client, 'get_match_details', AsyncMock(return_value=match))
            tracker, guild = match_tracker.MatchTracker(client), client.get_guild(GUILD)
            tracker.recent_matches[GUILD] = {}
            yield lambda: tracker._found_match(guild, 'match-9')
    return run


async def test_a_recap_discord_did_not_take_comes_later(server, tracked):  # noqa: F811
    async with tracked() as check:
        before = server.visible()
        server.fail_next += [('POST', 503)] * 2             # the card, and then the words
        assert await check() is False and server.visible() == before
        assert await check() is True
        *others, post = server.visible()
        assert others == before and text_of(post).startswith("💀 **Defeat 1-2** on Testmap\n")


@pytest.mark.parametrize('lost', [1, 2], ids=['the card', 'and the words'])
async def test_a_recap_is_there_once_when_only_the_answer_was_lost(server, tracked, lost):  # noqa: F811
    async with tracked() as check:
        before = server.visible()
        server.lose_next = lost
        while not await check():
            pass
        *others, post = server.visible()
        assert others == before and server.uploads[int(post['id'])]


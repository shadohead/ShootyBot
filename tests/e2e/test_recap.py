"""A match recap and its page, end to end against the fake Discord."""

from unittest.mock import AsyncMock

import pytest

import chart_runtime
import match_squad
import match_view
import rank_ups
import recap_posts
from tests.e2e.fake_discord import CHANNEL, text_of, walk
from tests.e2e.test_queue import (  # noqa: F401
    ALEX, MING, SAM, launch, media, played, server, videos)
from tests.matches import FakeArt, game
from valorant_client import valorant_client

RENDER = chart_runtime.render


@pytest.fixture
def recap(played, monkeypatch):  # noqa: F811
    """The bot running, with a function that posts a match as the tracker does."""
    async def post(client, match):
        monkeypatch.setattr(chart_runtime, 'render', RENDER)
        monkeypatch.setattr(match_view, 'assets', FakeArt())
        monkeypatch.setattr(recap_posts, 'context_manager', client.contexts)
        monkeypatch.setattr(recap_posts, 'database_manager', client.db)
        monkeypatch.setattr(match_squad, 'database_manager', client.db)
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
        assert post['content'] == "🏆 **Victory 13-3** on Testmap"
        assert [c['label'] for c in walk(post['components']) if c['type'] == 2] == [
            'Match stats', 'My review', 'Replay']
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
    from match_stats_display import recap_view
    async with played() as client:
        sent = await client.get_channel(CHANNEL).send('recap', view=recap_view('gone'))
        state = await server.click(SAM, server.messages[sent.id], 'advstats')
        await server.until(lambda: state['followups'], "the answer")
        assert 'No stats for this match' in text_of(state['followups'][0])
        assert state['followups'][0]['flags'] & 64


async def test_the_last_match_command_posts_the_same_recap(server, played, recap,  # noqa: F811
                                                           monkeypatch):
    match = game('rrb', match_id='match-9')
    monkeypatch.setattr(valorant_client, 'get_recent_competitive_updates',
                        AsyncMock(return_value=[{'match_id': 'match-9', 'tier': 12, 'rr': 10,
                                                 'rr_change': 5, 'tier_name': 'Gold 1'}]))
    async with played() as client:
        await recap(client, match)
        monkeypatch.setattr(valorant_client, 'get_match_details', AsyncMock(return_value=match))
        state = await server.slash(MING, 'shootylastmatch')
        await server.until(lambda: state['followups'], "the recap")
        answer = state['followups'][0]
        assert answer['content'] == "🏆 **Victory 2-1** on Testmap"
        assert 'Manual match lookup' in answer['embeds'][0]['footer']['text']

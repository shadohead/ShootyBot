"""How a match's rounds are spread over the messages of its thread."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest

import replay_posts
from replay_posts import (PAGE_BYTES, PAGE_ROUNDS, Shown, _heading, _page_card, _pages, _watch_card)
from round_picks import retold, to_watch
from round_replay import Cast, build, stories
from tests.layouts import shown
from tests.replays import raw_match

MB = 1_000_000


def match(rounds, mode='Competitive', attack=()):
    """Everyone's first kill, then nothing. ``attack`` numbers rounds red planted in."""
    replay = build(raw_match(*[('red', (5, 'red0', 'blue0'))] * rounds, mode=mode))
    for n, rnd in enumerate(replay['rounds'], 1):
        rnd['atk'] = 'red' if n in attack else 'blue'
    return replay, stories(replay, Cast(replay, {'red0': 'Ming'}))


async def pages(replay, told, sizes):
    async def video(size):
        return b'v' * size if size else None
    videos = {n: asyncio.create_task(video(size)) for n, size in sizes.items()}
    return [page async for page in _pages(replay, told, videos)]


def numbers(found):
    return [[s.story.number for s in page] for page in found]


def test_the_rounds_to_watch_are_next_to_each_other():
    """Discord does that with videos in one gallery. In one each they took a
    whole screen, one below the other."""
    replay = build(raw_match(
        ('red', *((5 + k, 'red0', f'blue{k}') for k in range(5))),
        ('blue', (1, 'red0', 'blue0'), (2, 'red0', 'blue1'),
         *((i + 10, f'blue{2 + i % 3}', f'red{i}') for i in range(5)))))
    cast = Cast(replay, {'red0': '*Ming*'})
    best = [Shown(s, b'v') for s in to_watch(replay, cast, retold(replay, cast))]
    for rounds in (best, best[:1]):
        card = _watch_card('m1', replay, cast, rounds, None)
        text, gallery, row = card.to_components()[0]['components']
        assert [text['type'], gallery['type'], row['type']] == [10, 12, 1]
        assert [i['media']['url'] for i in gallery['items']] == [
            f'attachment://round-{s.story.number}.mp4' for s in rounds]
        heading, *lines = text['content'].split('\n')
        assert heading.startswith('### Rounds to watch: Testmap, ')
        assert [line.split(':')[0] for line in lines] == ['🏅 **Round 1', '🔍 **Round 2'][:len(rounds)]
    long = [s._replace(story=s.story._replace(headlines=('*' * 3000,))) for s in best]
    assert len(shown(_watch_card('m1', replay, cast, long, None))) <= 1000


async def test_messages_hold_what_discord_takes():
    replay, told = match(30)
    sizes = {n: (n * 377_000) % (4 * MB) + 100_000 for n in range(1, 31)}
    found = await pages(replay, told, sizes)
    assert sum(numbers(found), []) == list(range(1, 31))
    for i, page in enumerate(found):
        assert sum(len(s.data) for s in page) <= PAGE_BYTES and len(page) <= PAGE_ROUNDS
        card = _page_card(replay, told, page, opens=True)
        assert card.total_children_count <= 40 and len(shown(card)) <= 4000


async def test_small_videos_stop_at_ten_files():
    replay, told = match(12)
    assert numbers(await pages(replay, told, dict.fromkeys(range(1, 13), 10))) == [
        list(range(1, 11)), [11, 12]]


async def test_a_round_that_fills_a_message_alone_gets_one():
    replay, told = match(4)
    sizes = {1: MB, 2: PAGE_BYTES, 3: MB, 4: PAGE_BYTES - MB}
    assert numbers(await pages(replay, told, sizes)) == [[1], [2], [3, 4]]


async def test_a_round_that_failed_is_left_out():
    replay, told = match(5)
    assert numbers(await pages(replay, told, {1: None, 2: 5, 4: 5, 5: None})) == [[2, 4]]
    assert await pages(replay, told, {}) == []


async def test_a_message_is_ready_before_later_rounds_are():
    replay, told = match(14)
    late = asyncio.get_running_loop().create_future()

    async def video(n):
        return await late if n > 13 else b'v'
    found = _pages(replay, told, {n: asyncio.create_task(video(n)) for n in range(1, 15)})
    assert numbers([await found.__anext__(), await found.__anext__()]) == [
        list(range(1, 11)), [11, 12]]
    late.set_result(b'v')
    assert numbers([page async for page in found]) == [[13, 14]]


async def test_each_half_starts_a_message_and_says_which_side():
    replay, told = match(26, attack=[*range(1, 13), 25])
    found = await pages(replay, told, dict.fromkeys(range(1, 27), MB))
    assert numbers(found) == [[*range(1, 10)], [10, 11, 12], [*range(13, 22)], [22, 23, 24],
                              [25, 26]]
    assert [_heading(replay, told, page[0].story.number) for page in found[::2]] == [
        '### First half, attack', '### Second half, defense', '### Overtime']


@pytest.mark.parametrize('mode, rounds, last', [
    ('Swiftplay', 9, '### Second half, defense'), ('Spike Rush', 7, None)])
def test_other_modes_have_no_overtime(mode, rounds, last):
    replay, told = match(rounds, mode)
    assert _heading(replay, told, rounds) == last


def test_a_line_says_who_won_and_what_happened_once():
    replay, told = match(3)
    replay['rounds'][1]['win'], replay['rounds'][2]['win'] = 'blue', None
    told = stories(replay, Cast(replay, {'red0': 'Mi*ng'}))
    text = shown(_page_card(replay, told, [Shown(s, b'v') for s in told], opens=False)).split('\n')
    assert [line.split(' ')[0] for line in text] == ['🟩', '🟥', '⬜']
    assert text[1] == '🟥 **Round 2: Lost after first blood** ⭐'


def test_a_long_name_does_not_break_a_message():
    replay, told = match(10)
    told = [s._replace(headlines=('*' * 900,)) for s in told]
    card = _page_card(replay, told, [Shown(s, b'v') for s in told], opens=True)
    assert len(shown(card)) <= 4000


# --- where a thread can be opened --------------------------------------------

def recap(channel_type=discord.TextChannel, **permissions):
    may = {'create_public_threads': True, 'send_messages_in_threads': True, 'attach_files': True}
    channel = MagicMock(spec=channel_type, id=77)
    channel.permissions_for.return_value = SimpleNamespace(**{**may, **permissions})
    return SimpleNamespace(channel=channel, create_thread=AsyncMock(return_value='thread'))


@pytest.mark.parametrize('message', [
    recap(discord.VoiceChannel), recap(discord.Thread), recap(create_public_threads=False),
    recap(send_messages_in_threads=False), recap(attach_files=False)],
    ids=['voice', 'a thread', 'may not create', 'may not write', 'may not attach'])
async def test_no_thread_is_said_once(monkeypatch, caplog, message):
    caplog.set_level('INFO')
    monkeypatch.setattr(replay_posts, '_no_threads', set())
    for _ in range(3):
        assert await replay_posts._open_thread(message, 'All rounds') is None
    message.create_thread.assert_not_awaited()
    assert caplog.text.count('No thread for all rounds') == 1


async def test_a_thread_is_named_and_may_still_be_refused(monkeypatch):
    monkeypatch.setattr(replay_posts, '_no_threads', set())
    message = recap()
    assert await replay_posts._open_thread(message, 'x' * 150) == 'thread'
    assert len(message.create_thread.await_args.kwargs['name']) == 100
    refused = discord.Forbidden(MagicMock(status=403), 'no')
    message.create_thread.side_effect = refused
    assert await replay_posts._open_thread(message, 'All rounds') is None

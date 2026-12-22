"""The refresh reaction must repost an intact queue with usable controls."""
from types import SimpleNamespace
from datetime import timedelta
from unittest.mock import AsyncMock

import discord
import pytest

import handlers.reaction_handler as reactions
from config import EMOJI
from tests.layouts import controls, last_shown, shown
from tests.unit.test_party_snapshot_recovery import world


@pytest.fixture
def repost(world):
    w = world
    w.message.id = discord.utils.time_snowflake(discord.utils.utcnow() - timedelta(minutes=30))
    w.context.current_st_message_id = w.message.id
    w.context.add_soloq_user(w.people[1])
    reactions.apply_party_reaction(w.context, w.people[2], EMOJI['FULL_STACK'], True)
    reactions.apply_party_reaction(w.context, w.people[2], EMOJI['READY'], True)
    w.context.set_plus_ones(w.people[1], 2)
    assert w.cm.save_context(123)
    new_message = SimpleNamespace(id=discord.utils.time_snowflake(discord.utils.utcnow()), channel=w.channel,
                                  author=w.bot.user, reactions=[], edit=AsyncMock(),
                                  delete=AsyncMock())
    posts = {w.message.id: w.message, new_message.id: new_message}
    w.channel.get_partial_message = posts.__getitem__
    w.channel.send = AsyncMock(return_value=new_message)
    w.new_message = new_message
    w.handler = reactions.ReactionHandler(w.bot)
    return w


def payload(w, message, emoji='🔄'):
    return SimpleNamespace(channel_id=123, message_id=message.id,
                           user_id=3, member=w.people[3], emoji=emoji)


@pytest.mark.asyncio
async def test_refresh_dispatch_reposts_and_transfers_controls_without_reset(repost):
    w = repost
    before = w.context.party_snapshot()
    await w.handler.on_raw_reaction_add(payload(w, w.message))
    w.channel.send.assert_awaited_once()
    card = w.channel.send.call_args.kwargs['view']
    mentions = w.channel.send.call_args.kwargs['allowed_mentions']
    assert '**Player1** +2' in shown(card) and 'Player2' in shown(card)
    assert mentions.everyone is False and mentions.roles is False and mentions.users is False
    assert 'shooty:party:join:live' in controls(card)
    assert w.context.current_st_message_id == w.new_message.id
    assert w.context.party_started_message_id == w.message.id
    after = w.db.get_party_state(123)
    for field in ('session_id', 'soloq', 'fullstack', 'ready', 'plus_ones'):
        expected = before[field]
        if field == 'plus_ones':
            expected = {str(uid): count for uid, count in expected.items()}
        assert after[field] == expected
    assert after['message_id'] == w.new_message.id
    assert after['reaction_users'] == {}  # nobody has reacted to the replacement
    # The old post points at the new one and has nothing left to press.
    w.message.edit.assert_awaited_once()
    assert 'moved' in last_shown(w.message)
    assert not any(key.startswith('shooty:')
                   for key in controls(w.message.edit.call_args.kwargs['view']))


@pytest.mark.asyncio
async def test_reposted_queue_survives_restart_before_players_react_again(repost):
    w = repost
    await w.handler.on_raw_reaction_add(payload(w, w.message))
    w.cm.contexts.clear()
    w.channel.fetch_message.return_value = w.new_message
    assert await reactions.restore_party_state_from_reactions(w.bot) == 1
    restored = w.cm.get_context(123)
    assert restored.current_st_message_id == w.new_message.id
    assert restored.current_session_id == 'live'
    assert restored.bot_soloq_user_set == {w.people[1]}
    assert restored.bot_fullstack_user_set == {w.people[2]}
    assert restored.bot_ready_user_set == {w.people[2]}
    assert restored.get_plus_ones(w.people[1]) == 2


@pytest.mark.asyncio
async def test_repost_preserves_original_session_start(repost):
    from match_tracker import MatchTracker
    w = repost
    started_at = MatchTracker._stack_started_at(w.context)
    await w.handler.on_raw_reaction_add(payload(w, w.message))
    assert MatchTracker._stack_started_at(w.context) == started_at
    w.cm.contexts.clear()
    w.channel.fetch_message.return_value = w.new_message
    assert await reactions.restore_party_state_from_reactions(w.bot) == 1
    assert MatchTracker._stack_started_at(w.cm.get_context(123)) == started_at


@pytest.mark.asyncio
async def test_reposted_controls_accept_reactions_and_old_post_cannot_repost_again(repost):
    w = repost
    await w.handler.on_raw_reaction_add(payload(w, w.message))
    await w.handler.on_raw_reaction_add(payload(w, w.message))
    w.channel.send.assert_awaited_once()
    w.channel.fetch_message.return_value = w.new_message
    await w.handler.on_raw_reaction_add(payload(w, w.new_message, '👍'))
    assert w.people[3] in w.context.bot_soloq_user_set
    assert w.db.get_party_state(123)['soloq'] == [1, 3]
    assert 'Player3' in last_shown(w.new_message)


@pytest.mark.asyncio
@pytest.mark.parametrize('failure', ['send', 'save'])
async def test_failed_repost_preserves_active_queue_and_snapshot(repost, monkeypatch, failure):
    w = repost
    before = w.db.get_party_state(123)
    error = discord.Forbidden(SimpleNamespace(status=403, reason='Forbidden'), 'test permissions')
    if failure == 'send':
        w.channel.send.side_effect = error
    else:
        monkeypatch.setattr(w.cm, 'save_context', lambda channel_id: False)
    with pytest.raises((discord.HTTPException, RuntimeError)):
        await w.handler.on_raw_reaction_add(payload(w, w.message))
    assert w.context.current_st_message_id == w.message.id
    assert w.context.party_snapshot()['reaction_users'] == before['reaction_users']
    assert w.db.get_party_state(123) == before
    if failure != 'send':
        w.new_message.delete.assert_awaited_once()
    assert w.context.get_unique_user_count() == 4


@pytest.mark.asyncio
async def test_repost_stands_when_the_old_post_cannot_be_collapsed(repost):
    w = repost
    w.message.edit.side_effect = discord.NotFound(
        SimpleNamespace(status=404, reason='Not Found'), 'deleted post')
    await w.handler.on_raw_reaction_add(payload(w, w.message))
    assert w.context.current_st_message_id == w.new_message.id
    assert w.db.get_party_state(123)['message_id'] == w.new_message.id
    w.new_message.delete.assert_not_awaited()

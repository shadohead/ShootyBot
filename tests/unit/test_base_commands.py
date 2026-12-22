import pytest
from unittest.mock import AsyncMock, MagicMock, patch
from discord.ext import commands

from base_commands import BaseCommandCog


class DummyInteraction:
    def __init__(self, responded=False):
        self.response = MagicMock()
        self.response.is_done = MagicMock(return_value=responded)
        self.response.send_message = AsyncMock()
        self.followup = MagicMock()
        self.followup.send = AsyncMock()


@pytest.mark.asyncio
async def test_send_embed_with_context():
    cog = BaseCommandCog(MagicMock())
    ctx = MagicMock(spec=commands.Context)
    ctx.send = AsyncMock()

    result = await cog.send_embed(ctx, "Title", "Desc", color=0x123456)

    ctx.send.assert_called_once()
    embed = ctx.send.call_args.kwargs["embed"]
    assert embed.title == "Title"
    assert embed.description == "Desc"
    assert embed.color.value == 0x123456
    assert result == ctx.send.return_value

@pytest.mark.asyncio
async def test_send_embed_with_interaction_send_message():
    cog = BaseCommandCog(MagicMock())
    interaction = DummyInteraction(responded=False)
    with patch("base_commands.discord.Interaction", DummyInteraction):
        result = await cog.send_embed(interaction, "Title")

    interaction.response.send_message.assert_called_once()
    assert result == interaction.response.send_message.return_value

@pytest.mark.asyncio
async def test_send_embed_with_interaction_followup():
    cog = BaseCommandCog(MagicMock())
    interaction = DummyInteraction(responded=True)
    with patch("base_commands.discord.Interaction", DummyInteraction):
        result = await cog.send_embed(interaction, "Title")

    interaction.followup.send.assert_called_once()
    assert result == interaction.followup.send.return_value


@pytest.mark.asyncio
async def test_send_error_and_success_embed():
    cog = BaseCommandCog(MagicMock())
    with patch.object(cog, "send_embed", AsyncMock()) as mock_send:
        await cog.send_error_embed("ctx", "Oops", "fail")
        await cog.send_success_embed("ctx", "Great", "ok")

    assert mock_send.call_count == 2
    args1, kwargs1 = mock_send.call_args_list[0]
    assert args1[0] == "ctx"
    assert args1[1] == "❌ Oops"
    assert args1[2] == "fail"
    assert kwargs1["color"] == 0xff0000
    args2, kwargs2 = mock_send.call_args_list[1]
    assert args2[1] == "✅ Great"
    assert args2[2] == "ok"
    assert kwargs2["color"] == 0x00ff00

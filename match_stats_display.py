"""The buttons under every match recap.

They keep working across restarts, because the match id is in their custom ids.
"""

from typing import Optional

import discord

from coach_view import ReviewButton
from match_view import AdvancedStatsButton
from replay_view import ReplayButton


def recap_view(match_id: Optional[str]) -> Optional[discord.ui.View]:
    """The buttons under a recap, or None without a match id."""
    if not match_id:
        return None
    view = discord.ui.View(timeout=None)
    view.add_item(AdvancedStatsButton(match_id))
    view.add_item(ReviewButton(match_id))
    view.add_item(ReplayButton(match_id))
    return view

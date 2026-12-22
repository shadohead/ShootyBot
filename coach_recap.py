"""What the coach says on a match recap, for everyone to see: what each player
did far better or worse than they usually do, and how their goal stands.

One ``Note`` is one line. The match card draws it in the player's row and the
recap in words prints it (``match_card``, ``match_tracker``).
"""

import asyncio
import logging
from datetime import datetime, timezone
from typing import Dict, Iterable, List, NamedTuple, Tuple

import coach
import coach_store
from coach_view import VERDICTS, Player, load_player, praise, standing_goal
from database import database_manager
from replay_assets import assets
from trend_view import PlayerData, _real_puuids
from utils import log_error
from valorant_client import valorant_client

REFRESH_SECONDS = 3             # to check for missing games before a verdict

# A stat's number as something a player did.
DID = {
    'hs': "{} headshots", 'adr': "{} damage a round", 'apr': "{} assists a round",
    'fdr': "first to die in {} of rounds", 'mk2': "2+ kills in {} of rounds",
    'kd': "{} K/D", 'dd': "{} damage difference a round", 'kast': "{} KAST",
    'surv': "survived {} of rounds",
}


class Note(NamedTuple):
    mark: str                   # up, down or goal
    text: str
    aside: str = ""             # how far a goal is, or how it ended
    tone: str = 'plain'         # good or bad once a goal has ended
    played: float = 0.0         # share of the goal's games
    cheer: str = ""             # what reaching the goal came to

    def words(self) -> str:
        """The note without its drawing."""
        mark = {'up': '▲', 'down': '▼'}.get(self.mark, '🎯')
        return f"{mark} {self.text}" + (f" ({self.aside})" if self.aside else "")


def _compared(c: coach.Comparison) -> str:
    did = DID[c.stat].format(coach.brief(c.stat, c.value))
    return f"{did}, usually {coach.brief(c.stat, c.plain)}"


def _standouts(game: dict, before: List[dict]) -> List[Note]:
    best, worst = coach.standouts(game, before, assets.agent_role)
    notes = []
    if best:
        text = _compared(best)
        notes.append(Note('up', text[0].upper() + text[1:]))
    if worst:
        notes.append(Note('down', f"To work on: {_compared(worst)}"))
    return notes


def _goal(saved: coach_store.SavedGoal, block: coach.Progress) -> Note:
    key, size = saved.goal.stat, saved.goal.block_games
    label = coach.stat(key).label
    if saved.status == coach_store.ACTIVE:
        return Note('goal', f"{label}: {coach.text(key, block.value)} so far, "
                            f"goal {coach.text(key, coach.bars(saved.goal).improved)}",
                    f"{len(block.games)} of {size} games", played=len(block.games) / size)
    reached = saved.status == 'improved'
    name, tone, _ = VERDICTS[saved.status]
    return Note('goal', f"{label}: {coach.text(key, saved.goal.baseline.value)} → "
                        f"{coach.text(key, saved.result)}",
                "Goal reached" if reached else name, tone, 1.0,
                praise(key, saved.saved, size) if reached else "")


Notes = Dict[str, Tuple[Note, ...]]                 # by PUUID


class _Looked(NamedTuple):
    notes: Tuple[Note, ...]
    due: bool                   # a verdict waits for the match history to be complete


def _look(player: Player, puuid: str, match_id: str, was_due: bool = False) -> _Looked:
    """One player's notes on a match. Blocking."""
    at = next((i for i, r in enumerate(player.games)
               if r['match_id'] == match_id and r['puuid'] == puuid), None)
    notes = _standouts(player.games[at], player.games[:at]) if at is not None else []
    standing = standing_goal(player, datetime.now(timezone.utc))
    due = False
    if standing:
        saved, block = standing
        due = saved.status == coach_store.ACTIVE and bool(block.verdict)
        counted = [r['match_id'] for r in block.games]
        # A goal that ended is news once: on the match that ended it, or on the
        # first recap after games nobody looked at.
        if (match_id in counted if saved.status == coach_store.ACTIVE else
                was_due or counted[-1:] == [match_id]):
            notes.append(_goal(saved, block))
    return _Looked(tuple(notes), due)


def _saved_players(puuids: Iterable[str]) -> Dict[str, Player]:
    """The linked players among ``puuids`` with the rows already stored, which
    nobody checked for missing games. Blocking."""
    found = {}
    for account in database_manager.get_linked_accounts(list(puuids)):
        puuid, user = account['puuid'], account['discord_id']
        accounts = valorant_client.get_all_linked_accounts(user)
        mine = _real_puuids(accounts) or [puuid]
        rows = database_manager.get_trend_rows(mine)
        found.setdefault(puuid, Player(user, PlayerData('', accounts, mine, rows, sync_failed=True),
                                       coach.ranked_games(rows)))
    return found


async def notes(match_id: str, puuids: Iterable[str], client) -> Notes:
    """The notes for each linked player of a match whose rows are stored, by
    PUUID. A goal that ends with it gets its verdict here."""
    def everyone() -> Dict[str, Tuple[Player, _Looked]]:
        found = {}
        for puuid, player in _saved_players(puuids).items():
            try:
                found[puuid] = player, _look(player, puuid, match_id)
            except Exception as e:
                log_error("looking for what a player did differently", e)
        return found

    async def settled(puuid: str, player: Player, looked: _Looked) -> Tuple[Note, ...]:
        if looked.due:
            # A game played elsewhere may still be missing from the block.
            try:
                fresh = await asyncio.wait_for(load_player(player.id, None, client),
                                               REFRESH_SECONDS)
                looked = await asyncio.to_thread(_look, fresh, puuid, match_id, True)
            except asyncio.TimeoutError:
                logging.info("A goal's verdict waits for a slow match history")
            except Exception as e:
                log_error("settling a goal on a recap", e)
        return looked.notes
    found = await asyncio.to_thread(everyone)
    told = await asyncio.gather(*(settled(p, *seen) for p, seen in found.items()))
    return {puuid: notes for puuid, notes in zip(found, told) if notes}

"""What the coach says on a recap, for everyone to see: what each player did
far better or worse than they usually do, and how their goal stands.

One ``Note`` is one line, about one match or about a session's matches together.
The cards draw it in the player's row, and a recap in words prints it.
"""

import asyncio
import logging
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, NamedTuple, Optional, Set, Tuple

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


def _standouts(games: List[dict], before: List[dict]) -> List[Note]:
    best, worst = coach.standouts(games, before, assets.agent_role)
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
Games = Set[Tuple[str, str]]                        # (account, match) of one player


class _Looked(NamedTuple):
    notes: Tuple[Note, ...]
    due: bool                   # a verdict waits for the match history to be complete


def _look(player: Player, played: Games, was_due: bool = False) -> _Looked:
    """One player's notes on the games they ``played``. Blocking."""
    at = [i for i, r in enumerate(player.games) if (r['puuid'], r['match_id']) in played]
    notes = _standouts([player.games[i] for i in at], player.games[:at[0]]) if at else []
    standing = standing_goal(player, datetime.now(timezone.utc))
    due = False
    if standing:
        saved, block = standing
        # How it stands belongs to the newest game counted for it, and how it
        # ended to the first recap from then on.
        last = block.games[-1] if block.games else None
        due = bool(saved.status == coach_store.ACTIVE and block.verdict and at
                   and coach.started(player.games[at[-1]]) >= coach.started(last))
        if was_due or last and (last['puuid'], last['match_id']) in played:
            notes.append(_goal(saved, block))
    return _Looked(tuple(notes), due)


def saved_player(user_id: int, puuid: Optional[str] = None) -> Player:
    """A player with the rows already stored, which nobody checked for missing
    games. ``puuid`` is one of theirs, for when none is known to work. Blocking."""
    accounts = valorant_client.get_all_linked_accounts(user_id)
    puuids = _real_puuids(accounts) or [puuid] * bool(puuid)
    rows = database_manager.get_trend_rows(puuids)
    return Player(user_id, PlayerData('', accounts, puuids, rows, sync_failed=True),
                  coach.ranked_games(rows))


async def about(playing: Dict[Any, Tuple[Player, Games]],
                client=None) -> Dict[Any, Tuple[Note, ...]]:
    """The notes on what each of ``playing`` played, under the same keys. Whoever
    has nothing worth saying is left out. A goal that ends with these games gets
    its verdict here, unless there is no ``client`` to ask for missing games."""
    def everyone() -> Dict[Any, _Looked]:
        found = {}
        for key, (player, played) in playing.items():
            try:
                found[key] = _look(player, played)
            except Exception as e:
                log_error("looking for what a player did differently", e)
        return found

    async def settled(key: Any, looked: _Looked) -> Tuple[Note, ...]:
        if looked.due and client:
            # A game played elsewhere may still be missing from the block.
            player, played = playing[key]
            try:
                fresh = await asyncio.wait_for(load_player(player.id, None, client),
                                               REFRESH_SECONDS)
                looked = await asyncio.to_thread(_look, fresh, played, True)
            except asyncio.TimeoutError:
                logging.info("A goal's verdict waits for a slow match history")
            except Exception as e:
                log_error("settling a goal on a recap", e)
        return looked.notes
    found = await asyncio.to_thread(everyone)
    told = await asyncio.gather(*(settled(*seen) for seen in found.items()))
    return {key: notes for key, notes in zip(found, told) if notes}


async def notes(match_id: str, puuids: Iterable[str], client) -> Notes:
    """The notes for each linked player of a match whose rows are stored."""
    def players() -> Dict[str, Tuple[Player, Games]]:
        # An account two people linked is whose did it first.
        whose = {a['puuid']: a['discord_id']
                 for a in reversed(database_manager.get_linked_accounts(list(puuids)))}
        return {puuid: (saved_player(user, puuid), {(puuid, match_id)})
                for puuid, user in whose.items()}
    return await about(await asyncio.to_thread(players), client)

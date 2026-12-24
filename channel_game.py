"""Which channels are for Valorant.

People open queues for anything: Valorant, League of Legends, the gym. The queue
works the same for all of it, but recaps, videos and all else about Valorant only
belong to channels that are for it. Whether one is gets answered here, and nowhere
else:

1. What is set in ``/shootysetup`` wins, in both directions.
2. A channel where a queue leads to a match. When people queue up and then play
   together, far more often than those same people play together on other days,
   they queue for Valorant there. This is worked out from what is saved, so
   nobody has to set or name anything.
3. The channel's name, while the server has no channel set to Valorant.

Any other channel isn't known to be for Valorant, which is as good as not being.
"""

import asyncio
import logging
import time
from bisect import bisect_left
from collections import defaultdict
from datetime import timezone
from typing import Any, Dict, Iterable, Iterator, List, NamedTuple, Optional, Sequence, Set, Tuple

import discord

from context_manager import ShootyContext, context_manager
from database import database_manager
from utils import log_error, parse_henrik_timestamp

VALORANT = 'VALORANT'
GAME_NAMES = frozenset({VALORANT, 'VALO', 'VAL'})
CHANNEL_WORDS = ('shooty', 'valorant')      # best first
# With one of these, "shooty" is only the bot's name.
OTHER_WORDS = ('league', 'lol', 'tft', 'gym', 'fitness', 'workout', 'lift')

HOUR, DAY = 3600, 24 * 3600
LEADS = 3 * HOUR                # from the second player's tap to the start of the match
# The same taps on other days, at the same hour of the same weekday. That is how
# often a queue for something else would be followed by a match.
OTHER_DAYS = tuple(7 * DAY * week for week in (-4, -3, -2, -1, 1, 2, 3, 4))
# Friends who go to the gym together play together on about a quarter of all
# evenings, so what counts is how far above that a channel is.
MIN_LED, MIN_RATIO, MIN_SPREADS = 10, 1.4, 3
LEARN_AGAIN = DAY


class Queue(NamedTuple):
    channel_id: int
    taps: List[Tuple[float, int]]       # when each linked player got in, in order
    until: float                        # when it ended


class Record(NamedTuple):
    """How many of a channel's queues led to a match, and how many would have by
    chance."""
    led: int
    chance: float

    @property
    def above(self) -> float:
        return self.led - self.chance

    @property
    def clear(self) -> bool:
        return (self.led >= MIN_LED and self.led >= MIN_RATIO * self.chance
                and self.above >= MIN_SPREADS * self.chance ** 0.5)


# ---------------------------------------------------------------------------
# What people did
# ---------------------------------------------------------------------------

def records(queues: Sequence[Queue], matches: Iterable[Tuple[float, Set[int]]]
            ) -> Dict[int, Record]:
    """What the channels' queues led to. ``matches`` are when each started, and
    which linked players were in it."""
    matches = sorted(((at, players) for at, players in matches if len(players) > 1),
                     key=lambda match: match[0])
    starts = [at for at, _ in matches]
    taps: Dict[int, List[Tuple[float, int]]] = defaultdict(list)
    for queue in queues:
        for at, user in queue.taps:
            taps[user].append((at, queue.channel_id))
    for own in taps.values():
        own.sort()

    def came_from(user: int, at: float) -> int:
        """The channel somebody last queued in. Whoever goes from the gym to a
        queue for Valorant plays because of that one."""
        return taps[user][bisect_left(taps[user], (at, 0)) - 1][1]

    def led(queue: Queue, shift: int = 0) -> bool:
        first, last = queue.taps[0][0] + shift, min(queue.taps[-1][0] + LEADS, queue.until) + shift
        for at, players in matches[bisect_left(starts, first):bisect_left(starts, last)]:
            here = [(when + shift, user) for when, user in queue.taps
                    if user in players and when + shift < at]
            if len(here) > 1 and at - here[1][0] <= LEADS and (shift or sum(
                    came_from(user, at) == queue.channel_id for _, user in here) > 1):
                return True
        return False

    found: Dict[int, Record] = {}
    for queue in queues:
        if len(queue.taps) > 1:
            before = found.get(queue.channel_id, Record(0, 0))
            found[queue.channel_id] = Record(
                before.led + led(queue),
                before.chance + sum(led(queue, shift) for shift in OTHER_DAYS) / len(OTHER_DAYS))
    return found


def _seconds(text: str) -> float:
    at = parse_henrik_timestamp(text)
    return (at if at.tzinfo else at.replace(tzinfo=timezone.utc)).timestamp()


def _look_back() -> Dict[int, Record]:
    """What all saved queues led to. Blocking."""
    players, sessions, matches = database_manager.get_queues_and_matches()
    joined: Dict[str, List[Tuple[float, int]]] = defaultdict(list)
    for row in players:
        joined[row['session_id']].append((_seconds(row['joined_at']), row['discord_id']))
    queues, next_one = [], {}
    for row in reversed(sessions):              # the newest first
        start, channel = _seconds(row['start_time']), row['channel_id']
        end = min(_seconds(row['end_time']) if row['end_time'] else time.time(),
                  next_one.get(channel, time.time()))
        next_one[channel] = start
        # Whoever is still in when it ends is written down then, the starter too.
        taps = {user: at for at, user in joined[row['session_id']] if end - at > 30}
        if row['linked']:
            taps[row['started_by']] = start
        queues.append(Queue(channel, sorted((at, user) for user, at in taps.items()), end))
    together: Dict[str, Tuple[float, Set[int]]] = {}
    for row in matches:
        together.setdefault(row['match_id'], (_seconds(row['started_at']), set()))[1].add(
            row['discord_id'])
    return records(queues, together.values())


# ---------------------------------------------------------------------------
# The answer
# ---------------------------------------------------------------------------

class ChannelGames:
    def __init__(self) -> None:
        self.records: Dict[int, Record] = {}
        self._learned_at: Optional[float] = None
        self._asked: Set[int] = set()

    async def learn(self) -> None:
        """Work out what the channels are for, if that was a while ago."""
        if self._learned_at and time.time() - self._learned_at < LEARN_AGAIN:
            return
        try:
            self.records = await asyncio.to_thread(_look_back)
            self._learned_at = time.time()
        except Exception as e:
            log_error("working out what the channels are for", e)
            return
        for channel_id, record in self.records.items():
            logging.info(f"Channel {channel_id}: {record.led} queues led to a match, "
                         f"{record.chance:.0f} would have by chance"
                         + (", so it is for Valorant" if record.clear else ""))

    def valorant_channels(self, guild: Optional[discord.Guild]) -> List[Any]:
        """A server's channels for Valorant, best first."""
        if guild is None:
            return []
        games = {s['channel_id']: (s['game_name'] or '').strip().upper()
                 for s in database_manager.get_all_channel_settings()}
        there = [c for c in guild.text_channels if games.get(c.id, '') in GAME_NAMES | {''}]
        sure = [c for c in there if games.get(c.id)]
        # Friends who go on to play straight from the gym make that look like it too,
        # so only the clearest one counts. A second one has to be set.
        clear = [c for c in there if c.id in self.records and self.records[c.id].clear]
        learned = sorted(clear, key=lambda c: -self.records[c.id].above)[:1]
        named = [] if sure else [
            c for word in CHANNEL_WORDS for c in there if word in c.name.lower()
            and (word != 'shooty' or not any(other in c.name.lower() for other in OTHER_WORDS))]
        return list({c.id: c for c in sure + learned + named}.values())

    def is_valorant(self, guild: Optional[discord.Guild], channel_id: Optional[int]) -> bool:
        return any(c.id == channel_id for c in self.valorant_channels(guild))

    def should_ask(self, guild: discord.Guild, channel_id: int) -> bool:
        """Whether to ask what a channel is for: nobody has said, and a queue there
        led to a match before. Only true once, so that nobody is pestered."""
        led = channel_id in self.records and self.records[channel_id].led
        settings = database_manager.get_channel_settings(channel_id) or {}
        if (not led or channel_id in self._asked or settings.get('game_name')
                or self.is_valorant(guild, channel_id)):
            return False
        self._asked.add(channel_id)
        return True

    def queues(self, guild: discord.Guild) -> Iterator[Tuple[Any, ShootyContext]]:
        """A server's channels for Valorant with anyone in their queue."""
        ours = {c.id for c in self.valorant_channels(guild)}
        return ((channel, context) for channel, context in context_manager.open_queues(guild)
                if channel.id in ours)


channel_games = ChannelGames()

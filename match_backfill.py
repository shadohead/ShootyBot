"""Analyses past games in the background, so the stats have a history to stand on.

Round stats (KAST, first deaths, attack and defense...) need a match's full
payload, about 1 MB each, and Henrik allows a set number of requests a minute.
This works through every linked player's newest competitive games, newest
first and one match at a time, until each player has
``trends.ANALYSED_GAMES`` analysed. One fetched match fills in everyone linked
who played in it.

It stays out of the way: long pauses, always ``RATE_RESERVE`` requests of the
minute left over, and nothing at all while a stack is playing. Raw payloads
are analysed and dropped, so they never push recent matches out of the cache.

The queue is worked out from what the database lacks, before every match.
There is no position to save: after a restart it simply carries on, and
newly linked players and new analysis rules need nothing extra.

A card that shows round stats asks for its own games first (``ask``).
"""

import asyncio
import logging

import match_failures
from api_clients import RATE_RESERVE
from database import database_manager

# Seconds between matches, and between those someone is waiting for.
PAUSE = 30
ASKED_PAUSE = 2
# Matches fetched for one card at a time.
ASKED_MATCHES = 5
# Seconds until the next look when a stack is playing or nothing is missing.
BUSY_WAIT = 60
IDLE_WAIT = 600
# When Henrik gives no answer: wait this long, twice as long each further time.
TROUBLE_WAIT = 300
TROUBLE_WAIT_MAX = 3600
# A match that got no answer this often is treated like one Henrik does not
# have. Others are tried in between, so an outage alone hardly gets there.
MAX_SILENT = 6
# Matches between two progress lines in the log.
LOG_EVERY = 50


class MatchBackfill:
    def __init__(self, client):
        self._client = client
        self._busy = None           # set by start(): whether to stay quiet now
        self._asked = []            # trend rows a card is waiting for
        self._task = None
        self._rest = None
        self._silent = {}           # match id -> times Henrik gave no answer
        self._trouble = 0           # ...in a row, over all matches
        self._done = self._failed = 0

    def start(self, busy):
        """Keep everyone's history analysed from now on, except while
        ``busy()`` is true."""
        if not self._client.api_key:
            return
        self._busy = busy
        self._run_soon()

    def stop(self):
        self._busy = None
        self._asked = []
        if self._task is not None:
            self._task.cancel()

    def ask(self, rows):
        """Analyse the newest few of these trend rows' matches first."""
        if not self._asked:         # one card at a time
            self._asked = sorted((r for r in rows if r.get('match_id') and r.get('puuid')),
                                 key=lambda r: r.get('started_at') or '', reverse=True)
            self._run_soon()

    def _run_soon(self):
        if self._task is None or self._task.done():
            self._task = asyncio.get_running_loop().create_task(self._run())
        elif self._rest is not None:
            self._rest.cancel()

    async def _wait(self, seconds):
        """Rest, until a card asks for something."""
        if self._asked:
            return
        self._rest = asyncio.ensure_future(asyncio.sleep(seconds))
        try:
            await asyncio.wait({self._rest})
        finally:
            self._rest.cancel()
            self._rest = None

    async def _run(self):
        if not self._asked:
            await self._wait(BUSY_WAIT)     # let the bot start up first
        while True:
            try:
                if self._asked:
                    await self._analyse_asked()
                elif self._busy is None:
                    return
                elif self._busy():
                    await self._wait(BUSY_WAIT)
                else:
                    await self._analyse_next()
            except Exception:
                logging.exception("Analysing past games failed")
                await self._wait(IDLE_WAIT)

    async def _analyse_asked(self):
        try:
            blocked = await asyncio.to_thread(match_failures.blocked, database_manager)
            rows = {}
            for row in self._asked:
                if row['match_id'] not in blocked:
                    rows.setdefault(row['match_id'], row)
            for position, row in enumerate(list(rows.values())[:ASKED_MATCHES]):
                if position:
                    await asyncio.sleep(ASKED_PAUSE)
                while self._client.seconds_until_room(RATE_RESERVE):
                    await asyncio.sleep(self._client.seconds_until_room(RATE_RESERVE))
                if not await self._analyse(row['match_id'], {row['puuid']}):
                    break           # Henrik is not answering; the next look asks again
        finally:
            self._asked = []            # also when it failed, or it would try again at once

    async def _analyse_next(self):
        waiting = await asyncio.to_thread(database_manager.get_matches_to_analyse)
        if not waiting:
            if self._done or self._failed:
                self._log("finished")
                self._done = self._failed = 0
            await self._wait(IDLE_WAIT)
            return
        no_room_for = self._client.seconds_until_room(RATE_RESERVE)
        if no_room_for:
            await self._wait(no_room_for)
            return                  # a stack may have started playing meanwhile
        if not self._done and not self._failed:
            self._log(f"{len(waiting)} matches to go")
        # Newest first, but those that got no answer after all the others.
        match_id = min(waiting, key=lambda m: self._silent.get(m, 0))
        if await self._analyse(match_id):
            if (self._done + self._failed) % LOG_EVERY == 0:
                self._log(f"{len(waiting) - 1} matches to go")
            await self._wait(PAUSE)
        else:
            await self._wait(min(TROUBLE_WAIT * 2 ** (self._trouble - 1), TROUBLE_WAIT_MAX))

    async def _analyse(self, match_id, puuids=frozenset()):
        """One match, for ``puuids`` and everyone linked. False when Henrik
        gave no answer."""
        linked = await asyncio.to_thread(database_manager.get_linked_puuids)
        try:
            analysed = await self._client.analyse_match(match_id, linked | puuids)
        except Exception as e:
            logging.warning(f"No answer from Henrik for a past match: {e}")
            self._trouble += 1
            self._silent[match_id] = self._silent.get(match_id, 0) + 1
            if self._silent[match_id] >= MAX_SILENT:
                del self._silent[match_id]
                await asyncio.to_thread(match_failures.record, database_manager, match_id)
            return False
        self._trouble = 0
        self._silent.pop(match_id, None)
        self._done += analysed
        self._failed += not analysed
        return True

    def _log(self, state):
        logging.info(f"Analysing past games: {self._done} done, "
                     f"{self._failed} not possible, {state}")

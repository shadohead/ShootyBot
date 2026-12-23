"""A night: the matches people of a server played together, one after the other,
and what everyone did in them.

Nobody has to say when a night begins or ends. ``/st`` opens a queue, but queues
stay open for days and are opened again in the middle of an evening, so they
say little about it. The matches do: a night is matches with two linked players
of the server on the same team, less than ``GAP`` apart. Two squads that play at
the same time have a night each.

Everything comes from rows and replays that are already saved, competitive
games only. A number that can't be known is None and never 0.

No Discord, network or drawing here.
"""

from collections import Counter
from datetime import datetime, timedelta
from typing import Any, Dict, Iterable, List, NamedTuple, Optional, Sequence, Tuple

import coach
import trends
from match_facts import Facts, Line

GAP = timedelta(hours=5)            # between the starts of two matches of a night
ROUND = timedelta(seconds=100)      # what a round takes, buying included
FULL_PARTY = 3                      # linked teammates whose party was always five in the data
MOST = 10                           # players on a card

Row = Dict[str, Any]


# ---------------------------------------------------------------------------
# Nights
# ---------------------------------------------------------------------------

class Played(NamedTuple):
    """The matches of a night in order, each with the rows of the linked players
    on the squad's team by Discord id."""
    matches: Dict[str, Dict[int, Row]]

    @property
    def players(self) -> Tuple[int, ...]:
        return tuple(sorted({user for rows in self.matches.values() for user in rows}))

    @property
    def start(self) -> datetime:
        return _started(next(iter(self.matches.values())))

    @property
    def last(self) -> str:
        """The id of the last match."""
        return next(reversed(self.matches))

    @property
    def last_start(self) -> datetime:
        return _started(self.matches[self.last])

    @property
    def end(self) -> datetime:
        """About when the last match was over, which isn't saved."""
        rounds = max(r["rounds_played"] for r in self.matches[self.last].values())
        return self.last_start + rounds * ROUND


def _started(rows: Dict[int, Row]) -> datetime:
    return coach.started(next(iter(rows.values())))


def nights(rows: Dict[int, Iterable[Row]]) -> List[Played]:
    """The nights in these players' saved games, the newest first."""
    teams: Dict[Tuple[str, Any], Dict[int, Row]] = {}
    for user, own in rows.items():
        for row in own:
            if (trends.normalize_mode(row.get("mode")) == coach.MODE and coach.started(row)
                    and row.get("rounds_played")):
                teams.setdefault((row["match_id"], row.get("team")), {})[user] = row
    # Linked players can meet on opposite teams. The bigger squad's side counts.
    together: Dict[str, Dict[int, Row]] = {}
    for (match_id, _), squad in teams.items():
        if len(squad) > max(1, len(together.get(match_id, ()))):
            together[match_id] = squad

    found: List[Played] = []
    for match_id, squad in sorted(together.items(), key=lambda kv: (_started(kv[1]), kv[0])):
        # The last few are enough: more squads never play at once.
        going = [night for night in found[-6:] if _started(squad) - night.last_start < GAP
                 and set(night.players) & set(squad)]
        if going:
            max(going, key=lambda n: len(set(n.players) & set(squad))).matches[match_id] = squad
        else:
            found.append(Played({match_id: squad}))
    return sorted(found, key=lambda night: night.last_start, reverse=True)


# ---------------------------------------------------------------------------
# Matches
# ---------------------------------------------------------------------------

class Game(NamedTuple):
    match_id: str
    started: datetime
    map: str
    won: Optional[bool]                     # None for a draw
    score: Optional[Tuple[int, int]]        # known only with a replay


def game(match_id: str, rows: Dict[int, Row], replay: Optional[dict] = None) -> Game:
    row = next(iter(rows.values()))
    score, team = None, _team(rows, replay)
    if replay and team in replay["score"]:
        ours = replay["score"][team]
        score = ours, sum(replay["score"].values()) - ours
    won = row.get("won")
    return Game(match_id, coach.started(row), row.get("map") or "Unknown map",
                None if won is None else bool(won), score)


def _team(rows: Dict[int, Row], replay: Optional[dict]) -> Optional[str]:
    puuids = {r["puuid"] for r in rows.values()}
    return next((p[2] for p in (replay or {}).get("players", ()) if p[0] in puuids), None)


def tally(games: Sequence[Game]) -> Tuple[int, int, int]:
    """Won, lost and drawn."""
    results = Counter(g.won for g in games)
    return results[True], results[False], results[None]


def story(games: Sequence[Game]) -> str:
    """What to say about the order of the results, if it is worth a word."""
    results = [g.won for g in games]
    if len(results) < 2 or not any(results):
        return ""
    if all(results):
        return "Won both" if len(results) == 2 else f"Won all {len(results)}"
    runs, now = [], 0
    for won in results:
        now = now + 1 if won else 0
        runs.append(now)
    if now >= 2:
        return f"Won the last {now}"
    if max(runs) >= 3:
        return f"Won {max(runs)} in a row"
    return "Ended on a win" if now else ""


# ---------------------------------------------------------------------------
# Players
# ---------------------------------------------------------------------------

class Climb(NamedTuple):
    """What a night did to a rank."""
    tier: str                       # after it
    before: Optional[str]
    rr: Optional[int]


class Member(NamedTuple):
    user: Optional[int]             # None for a teammate who hasn't linked
    puuid: str
    name: str                       # their Riot name, until somebody knows better
    agent: str                      # played most
    games: int
    line: Line
    usual: Optional[Line]           # in as many rounds
    climb: Optional[Climb] = None


class Night(NamedTuple):
    start: datetime
    end: datetime
    games: Tuple[Game, ...]
    members: Tuple[Member, ...]     # the best first


def _total(rows: Iterable[Row], field: str) -> float:
    return sum(coach._sum(r, field) for r in rows)


def line(rows: Sequence[Row], rounds: Optional[int] = None) -> Line:
    """Several games as one scoreboard line, or what they would come to in so
    many ``rounds``."""
    played = _total(rows, "rounds_played")
    scale = rounds / played if rounds else 1

    def total(field: str) -> int:
        return round(_total(rows, field) * scale)

    def share(key: str) -> Optional[int]:
        value = coach.value(key, rows)
        return None if value is None else round(value)
    return Line(total("kills"), total("deaths"), total("assists"),
                round(_total(rows, "score") / played), share("adr"), share("hs"),
                share("kast"), None, None, None)


def usual_line(history: Sequence[Row], first: Row, rounds: int) -> Optional[Line]:
    """A player's usual in so many rounds, from their games before ``first``."""
    before = [r for r in history if coach.started(r) < coach.started(first)]
    before = before[-coach.BASELINE_GAMES:]
    return line(before, rounds) if len(before) >= coach.MIN_USUAL_GAMES else None


def _row_of(facts: Facts, i: int) -> Optional[Row]:
    """A line of a replay's scoreboard as one of the rows linked players have."""
    totals = facts.totals[i]
    if not totals or not facts.rounds or None in (totals["kills"], totals["deaths"],
                                                  totals["assists"], totals["score"]):
        return None
    return {**totals, "rounds_played": facts.rounds, "has_rich": facts.complete,
            "damage_made": totals["damage"], "kast_rounds": facts.useful[i],
            "agent": facts.agent[i]}


def teammates(matches: Dict[str, Dict[int, Row]], replays: Dict[str, dict]
              ) -> Dict[str, List[Tuple[str, Optional[str], Row]]]:
    """Who else was on the team, by PUUID: (match, Riot name, row) each.

    A saved match doesn't say who was in a party, so a stranger looks like a
    friend who never linked. Friends are those who played next to
    ``FULL_PARTY`` linked players, or came along for most of several matches."""
    found: Dict[str, List[Tuple[str, Optional[str], Row]]] = {}
    sure = set()
    for match_id, rows in matches.items():
        replay = replays.get(match_id)
        team, own = _team(rows, replay), {r["puuid"] for r in rows.values()}
        if team is None:
            continue
        facts = Facts(replay)
        for i, player in enumerate(replay["players"]):
            row = _row_of(facts, i) if player[2] == team and player[0] not in own else None
            if row:
                found.setdefault(player[0], []).append((match_id, player[3], row))
                if len(rows) >= FULL_PARTY:
                    sure.add(player[0])
    return {p: seen for p, seen in found.items()
            if p in sure or 1 < len(seen) > len(matches) / 2}


def climb(updates: Optional[Sequence[dict]], played: Sequence[str], entered: Optional[str],
          left: Optional[str]) -> Optional[Climb]:
    """What the ``played`` matches did to a rank. ``updates`` are Henrik's, the
    newest first. Without them there are only the ranks a player ``entered``
    their first match with, and the one after the last."""
    at = [k for k, u in enumerate(updates or ()) if u["match_id"] in played]
    if at:
        rows = [updates[k] for k in at]
        older = updates[at[-1] + 1]["tier_name"] if at[-1] + 1 < len(updates) else entered
        changes = [u["rr_change"] for u in rows if u["rr_change"] is not None]
        if _ranked(rows[0]["tier_name"]):
            return Climb(rows[0]["tier_name"], older if _ranked(older) else None,
                         sum(changes) if len(changes) == len(played) else None)
    return Climb(left, entered if _ranked(entered) else None, None) if _ranked(left) else None


def _ranked(tier: Optional[str]) -> bool:
    return bool(tier) and not tier.startswith("Un")


def member(user: Optional[int], puuid: str, name: Optional[str], rows: Sequence[Row],
           history: Sequence[Row] = ()) -> Member:
    agent = Counter(r.get("agent") or "?" for r in rows).most_common(1)[0][0]
    usual = usual_line(history, rows[0], _total(rows, "rounds_played")) if history else None
    return Member(user, puuid, name or agent, agent, len(rows), line(rows), usual)


def ranked(members: Iterable[Member], games: int) -> Tuple[Member, ...]:
    """The best first. One good game out of five doesn't beat a whole night, so
    whoever played less than half of its ``games`` comes last."""
    return tuple(sorted(members, key=lambda m: (2 * m.games < games, -m.line.acs,
                                                -m.line.kills))[:MOST])

"""What has never happened before: the records a match broke, for its recap
(``broken``). ``match_awards`` puts them among the accolades.

A record needs a history that means something (``least``), it has to beat the old
one and not only tie it (``by``), and only full-length competitive games count
(``coach.ranked_games``). Overtime makes totals bigger, so a total from overtime
counts as what it would be over ``FULL`` rounds, while the old ones count in full.
Only what was played before a match is compared with it, so that a recap made
again later says the same.

"Best" is the best of the games we know. Henrik doesn't have every old one, and
of rounds nothing is known before the replays that are saved.

No Discord, network, database or drawing here.
"""

from datetime import datetime
from itertools import groupby
from typing import Any, Callable, Dict, FrozenSet, List, NamedTuple, Optional, Sequence, Tuple

import coach
from award_player import Words

FULL = 24                       # rounds of the longest match without overtime
GAMES = 100                     # of a player before anything is their best ever
PLAYERS = 3                     # who played them, before it is the best of a server
TOGETHER = 50                   # matches of a squad before anything is its best

Row = Dict[str, Any]
Rounds = Sequence[Optional[str]]        # who won each round of a match


class Broken(NamedTuple):
    """A record that fell, as an accolade."""
    key: str
    mark: str                   # an emoji for a recap without a picture
    title: str
    words: Words
    tease: bool


class Record(NamedTuple):
    """Something a player can do more of than ever. ``value`` counts it in a game."""
    key: str
    mark: str
    title: str                  # "{map}" and "{agent}" are the game's
    value: Callable[[Row], Optional[int]]
    words: str
    least: int = GAMES          # games to compare with
    by: int = 1                 # how much more it has to be
    total: bool = True          # overtime makes it bigger, and that part doesn't count
    same: Optional[str] = None  # only games on the same "map", or with the same "agent"
    everyone: bool = False      # against everybody in the server
    tease: bool = False


def _heads(game: Row) -> Optional[int]:
    """Percent of the hits, when there are enough to say."""
    hits = sum(game[kind] or 0 for kind in ("headshots", "bodyshots", "legshots"))
    return round(100 * game["headshots"] / hits) if hits >= 40 else None


def _acs(game: Row) -> int:
    return round(game["score"] / game["rounds_played"])


def _count(field: str) -> Callable[[Row], int]:
    return lambda game: game[field] or 0


# The first that a player broke is the one they are told of.
RECORDS: Tuple[Record, ...] = (
    Record("record:server", "👑", "Server record", _count("kills"), "{} kills", 300, everyone=True),
    Record("record:server_acs", "🎰", "Server high score", _acs, "{} ACS", 300, 5, total=False,
           everyone=True),
    Record("record:kills", "🏆", "Personal best", _count("kills"), "{} kills"),
    Record("record:acs", "👾", "New high score", _acs, "{} ACS", by=5, total=False),
    Record("record:server_map", "🗺️", "{map} record", _count("kills"), "{} kills", 60, same="map",
           everyone=True),
    Record("record:assists", "🤲", "Most helpful yet", _count("assists"), "{} assists"),
    Record("record:heads", "💈", "Sharpest aim yet", _heads, "{}% heads", by=2, total=False),
    Record("record:map", "📍", "Best {map} yet", _count("kills"), "{} kills", 20, 2,
           same="map"),
    Record("record:agent", "🎭", "Best {agent} yet", _count("kills"), "{} kills", 20, 2,
           same="agent"),
    # Nobody can die more often than there are rounds, so here overtime counts in full.
    Record("record:deaths", "⚰️", "Personal worst", _count("deaths"), "{} deaths", total=False,
           tease=True),
    Record("record:legs", "🏋️", "Leg day record", _count("legshots"), "{} leg shots", tease=True),
)


class Match(NamedTuple):
    """A match that at least two of a server played on one team."""
    id: str
    started: datetime
    team: str
    won: Optional[bool]         # None for a draw
    length: int                 # in rounds


class SquadRecord(NamedTuple):
    """Something a squad can do more of than ever."""
    key: str
    mark: str
    title: str
    words: Tuple[str, ...]      # what it is now, then what it was
    tease: bool = False


WINS = SquadRecord("team:record_wins", "🚀", "Longest win streak", ("{} matches, was {}",))
COMEBACK = SquadRecord("team:record_comeback", "🧗", "Biggest comeback",
                       ("from {} down, was {}", "{} down, was {}"))
ROUNDS = SquadRecord("team:record_rounds", "🔗", "Best round streak", ("{} rounds, was {}",))
LENGTH = SquadRecord("team:record_length", "🕰️", "Longest match yet", ("{} rounds, was {}",))
THROW = SquadRecord("team:record_throw", "🤦", "Biggest throw yet",
                    ("{} up and lost, was {}", "{} up, was {}"), tease=True)
LOSSES = SquadRecord("team:record_losses", "🌱", "Time to touch grass",
                     ("{} Ls in a row, was {}", "{} losses, was {}"), tease=True)
SQUAD_RECORDS = (WINS, COMEBACK, ROUNDS, LENGTH, THROW, LOSSES)      # the first counts

RECORD_KEYS: FrozenSet[str] = frozenset(record.key for record in (*RECORDS, *SQUAD_RECORDS))


class History(NamedTuple):
    """The ``coach.ranked_games`` of everybody in a server, by who they are."""
    games: Dict[Any, Sequence[Row]]
    names: Dict[Any, str]


# ---------------------------------------------------------------------------
# A player
# ---------------------------------------------------------------------------

def _old_best(record: Record, history: History, who: Any, game: Row
              ) -> Optional[Tuple[int, Any]]:
    """The most there was before this game, and whose it was. None without enough
    games to compare with."""
    if record.same and not game.get(record.same):
        return None
    start = coach.started(game)
    values, players = [], set()
    for one, games in (history.games if record.everyone else {who: history.games[who]}).items():
        for old in games:
            if coach.started(old) >= start:
                break
            value = record.value(old) if (
                not record.same or old.get(record.same) == game[record.same]) else None
            if value is not None:
                values.append((value, one))
                players.add(one)
    if len(values) < record.least or (record.everyone and len(players) < PLAYERS):
        return None
    return max(values, key=lambda best: best[0])


def _beaten(record: Record, history: History, who: Any, game: Row) -> Optional[Broken]:
    value, old = record.value(game), _old_best(record, history, who, game)
    if value is None or old is None:
        return None
    was, whose = old
    counts = value * min(1, FULL / game["rounds_played"]) if record.total else value
    if counts < was + record.by:
        return None
    now = record.words.format(value)
    words: Words = f"{now}, was {was}"
    if whose != who:
        words = f"{now}, {was} by {history.names[whose]}", words
    return Broken(record.key, record.mark, record.title.format(map=game["map"], agent=game["agent"]),
                  words, record.tease)


def _of_players(history: History, playing: Dict[Any, Row]) -> Dict[Any, Broken]:
    found: Dict[Any, Broken] = {}
    for record in RECORDS:
        fell = {who: broken for who, game in playing.items()
                for broken in [_beaten(record, history, who, game)] if broken}
        if record.everyone and fell:
            # Two can beat it in the same match, and only the better one holds it.
            best = max(fell, key=lambda who: record.value(playing[who]))
            fell = {best: fell[best]}
        for who, broken in fell.items():
            found.setdefault(who, broken)
    return found


# ---------------------------------------------------------------------------
# The squad
# ---------------------------------------------------------------------------

def matches_together(games: Dict[Any, Sequence[Row]]) -> List[Match]:
    """Oldest first."""
    teams: Dict[Tuple[str, str], List[Row]] = {}
    for played in games.values():
        for game in played:
            if game.get("team"):
                teams.setdefault((game["match_id"], game["team"].lower()), []).append(game)
    return sorted((Match(match_id, coach.started(ours[0]), team,
                         None if ours[0]["won"] is None else bool(ours[0]["won"]),
                         ours[0]["rounds_played"])
                   for (match_id, team), ours in teams.items() if len(ours) > 1),
                  key=lambda match: match.started)


def _streak(matches: Sequence[Match], won: bool) -> Tuple[int, int]:
    """The one that the last match belongs to, and the longest before it."""
    runs = [(result, len(list(run))) for result, run in groupby(match.won for match in matches)]
    now = runs.pop()[1] if runs and runs[-1][0] is won else 0
    return now, max((n for result, n in runs if result is won), default=0)


def _rounds_in_a_row(match: Match, rounds: Rounds) -> int:
    return max((len(list(run)) for won, run in groupby(winner == match.team for winner in rounds)
                if won), default=0)


def _behind(match: Match, rounds: Rounds) -> int:
    """By how many rounds they were behind at worst."""
    score = worst = 0
    for winner in rounds:
        score += 0 if winner is None else 1 if winner == match.team else -1
        worst = max(worst, -score)
    return worst


def _ahead(match: Match, rounds: Rounds) -> int:
    return _behind(match, [winner and ("them" if winner == match.team else match.team)
                           for winner in rounds])


def _of_the_squad(matches: Sequence[Match], rounds: Dict[str, Rounds]) -> Optional[Broken]:
    """What the last of these matches broke."""
    last, before = matches[-1], matches[:-1]
    known = [match for match in before if match.id in rounds]

    def most(value: Callable[[Match, Rounds], int], won: Optional[bool] = None) -> Tuple[int, int]:
        """What it is in the last match, and the most before. Only wins or losses if
        ``won`` says so."""
        if last.id not in rounds or len(known) < TOGETHER or won not in (None, last.won):
            return 0, 0
        return value(last, rounds[last.id]), max(
            (value(match, rounds[match.id]) for match in known if won in (None, match.won)), default=0)

    if len(before) < TOGETHER:
        return None
    found = ((WINS, _streak(matches, True)), (COMEBACK, most(_behind, True)),
             (ROUNDS, most(_rounds_in_a_row)),
             (LENGTH, (last.length, max(match.length for match in before))),
             (THROW, most(_ahead, False)), (LOSSES, _streak(matches, False)))
    for record, (now, was) in found:
        if now > was > 0:
            return Broken(record.key, record.mark, record.title,
                          tuple(words.format(now, was) for words in record.words), record.tease)
    return None


def broken(match_id: str, team: str, history: History, rounds: Dict[str, Rounds]
           ) -> Dict[Any, Broken]:
    """The records that fell in a match: one at most for each player who was on this
    team, and under None the squad's. ``rounds`` are those of the matches they
    played together, where they are known."""
    playing = {who: game for who, games in history.games.items() for game in games
               if game["match_id"] == match_id and (game.get("team") or "").lower() == team}
    found = _of_players(history, playing)
    matches = matches_together(history.games)
    here = [k for k, match in enumerate(matches) if (match.id, match.team) == (match_id, team)]
    squad = _of_the_squad(matches[:here[0] + 1], rounds) if here else None
    return {**found, **({None: squad} if squad else {})}

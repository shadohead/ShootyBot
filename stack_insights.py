"""Stack insights: how a group of players does together.

Pure computation over the same per-match rows as ``trends`` (see
``database.get_trend_rows``), loaded once per stack member. Where
``insights`` answers questions about one player, each function here answers
one question about the group:

* :func:`win_rate_by_size` - do you win more solo, as a duo, as a trio...?
* :func:`pair_synergy` - which pairs win together, against expectation?
* :func:`compare_with_without` - how does each member play with the stack
  against how they play without it?
* :func:`member_impact` - whose stat separates stack wins from losses?
* :func:`stack_win_rate_by_map` - the stack's win rate on each map.
* :func:`member_trends` - one stat over time per member, stack games only.

Two members played a game *together* when both have a row for the same
``match_id`` on the same team (see :func:`same_team`). A stack game is one
match, counted once, however many members were in it.

Everything here describes association in the group's own history. None of it
proves cause, and small samples are noisy, so every result carries its sample
size and the callers refuse to draw conclusions below ``MIN_*`` thresholds.
Rows must come from ``trends.filter_rows`` (they need ``_dt``).
"""

import math
from datetime import datetime
from itertools import combinations
from typing import Any, Dict, List, NamedTuple, Optional, Sequence, Tuple

import insights
import trends
from trends import STATS

# Smallest group sizes worth trusting. Groups below these are still shown by
# the callers, drawn gray, but never named best or worst.
MIN_GROUP_GAMES = 5         # per stack size, per pair, per member and side
MIN_MAP_GAMES = 3           # per map (mirrors the insights breakdown)

_SIZE_LABELS = {1: 'Solo', 2: 'Duo', 3: 'Trio'}


def size_label(size: int) -> str:
    return _SIZE_LABELS.get(size, f"{size}-stack")


# ---------------------------------------------------------------------------
# Who played together
# ---------------------------------------------------------------------------

def _team_of(row: Dict[str, Any]) -> Optional[str]:
    team = row.get('team')
    if not team or not isinstance(team, str):
        return None
    return team.lower() or None


def same_team(a: Dict[str, Any], b: Dict[str, Any]) -> bool:
    """Whether two rows from one match put their players on the same team.

    When both rows know their team (``team``, stored with new rows) that
    decides it. Older rows have no team, so they fall back to the result:
    teammates share it, so equal non-null ``won`` means together. Rows that
    cannot be decided either way are not together, and free-for-all
    deathmatch has no teams at all.
    """
    if a.get('mode') == 'deathmatch' or b.get('mode') == 'deathmatch':
        return False
    team_a, team_b = _team_of(a), _team_of(b)
    if team_a and team_b:
        return team_a == team_b
    won_a, won_b = a.get('won'), b.get('won')
    return won_a is not None and won_b is not None and won_a == won_b


class StackGame(NamedTuple):
    """One match played together by two or more stack members, counted once."""
    match_id: str
    mode: str
    map: Optional[str]
    dt: datetime
    won: Optional[int]                  # the shared result; None if undecided
    member_ids: Tuple[int, ...]         # members in this game, in stack order
    rows: Dict[int, Dict[str, Any]]     # member id -> that member's row


class StackData(NamedTuple):
    """Everything the views need: per-member rows plus the shared games."""
    member_ids: Tuple[int, ...]
    rows_by_member: Dict[int, List[Dict[str, Any]]]
    games: List[StackGame]
    # Riot accounts linked to more than one member: (puuid, member ids).
    # Their rows are left out entirely (see build_stack_data).
    overlaps: Tuple[Tuple[str, Tuple[int, ...]], ...] = ()


def overlapping_puuids(rows_by_member: Dict[int, Sequence[Dict[str, Any]]]
                       ) -> Tuple[Tuple[str, Tuple[int, ...]], ...]:
    """Riot accounts appearing under more than one member, in stack order.

    One Riot player linked to two Discord members must never count as two
    stack members: their identity in a match is ambiguous, so callers drop
    those rows and tell the user rather than fabricate a duo from one player.
    """
    owners: Dict[str, List[int]] = {}
    for member_id, rows in rows_by_member.items():
        for puuid in {r.get('puuid') for r in rows if r.get('puuid')}:
            owners.setdefault(puuid, []).append(member_id)
    return tuple((puuid, tuple(members))
                 for puuid, members in sorted(owners.items()) if len(members) > 1)


def build_stack_data(rows_by_member: Dict[int, Sequence[Dict[str, Any]]]) -> StackData:
    """Group per-member rows into the stack games they shared.

    ``rows_by_member`` maps a Discord id to that member's rows across all of
    their linked accounts (each row carries its ``puuid`` and ``match_id``),
    so a member on an alt account still counts as themselves. A Riot account
    linked to two members is ambiguous, so its rows are dropped before
    anything is counted and reported in ``StackData.overlaps``. Rows for one
    match are grouped by :func:`_group_match_entries`, so two members on
    opposing teams (a custom game) form separate groups, and a group only
    becomes a stack game when it holds at least two members.
    """
    member_ids = tuple(rows_by_member)
    overlaps = overlapping_puuids(rows_by_member)
    ambiguous = {puuid for puuid, _ in overlaps}
    kept = {member_id: [r for r in rows_by_member[member_id]
                         if r.get('puuid') not in ambiguous]
            for member_id in member_ids}
    by_match: Dict[str, List[Tuple[int, Dict[str, Any]]]] = {}
    for member_id in member_ids:
        for row in kept[member_id]:
            match_id = row.get('match_id')
            if match_id and row.get('mode') != 'deathmatch':
                by_match.setdefault(match_id, []).append((member_id, row))

    games = []
    for match_id, entries in by_match.items():
        for group in _group_match_entries(entries):
            rows: Dict[int, Dict[str, Any]] = {}
            for member_id, row in group:
                # A member with two accounts in one game is still one member
                # of the stack; the first row stands for them.
                rows.setdefault(member_id, row)
            if len(rows) < 2:
                continue
            present = tuple(m for m in member_ids if m in rows)
            results = {r.get('won') for r in rows.values() if r.get('won') is not None}
            first = rows[present[0]]
            games.append(StackGame(
                match_id=match_id,
                mode=first.get('mode'),
                map=next((r.get('map') for r in rows.values() if r.get('map')), None),
                dt=min(r['_dt'] for r in rows.values()),
                won=results.pop() if len(results) == 1 else None,
                member_ids=present,
                rows={m: rows[m] for m in present},
            ))
    games.sort(key=lambda g: (g.dt, g.match_id))
    return StackData(member_ids, kept, games, overlaps)


def _group_match_entries(entries: List[Tuple[int, Dict[str, Any]]]
                         ) -> List[List[Tuple[int, Dict[str, Any]]]]:
    """Split one match's ``(member id, row)`` entries into team groups.

    Known teams are partitioned first, so known opponents can never merge.
    A row with no team joins a known partition only when its result is
    compatible with exactly one of them; the old pairwise fallback was not
    transitive, and a union-find over it could chain an unknown row into
    merging red with blue. With at most one known partition, leftover rows
    still group by their shared result (the legacy fallback); with two,
    an ambiguous row stays on its own. Two entries with the same ``puuid``
    are one in-game player, so only the first (in stack order) stands.
    """
    seen_puuids = set()
    unique = []
    for entry in entries:
        puuid = entry[1].get('puuid')
        if puuid:
            if puuid in seen_puuids:
                continue
            seen_puuids.add(puuid)
        unique.append(entry)

    known: Dict[str, List[Tuple[int, Dict[str, Any]]]] = {}
    unknown = []
    for entry in unique:
        team = _team_of(entry[1])
        if team:
            known.setdefault(team, []).append(entry)
        else:
            unknown.append(entry)

    def compatible(row: Dict[str, Any],
                   group: List[Tuple[int, Dict[str, Any]]]) -> bool:
        won = row.get('won')
        if won is None:
            return False
        results = {r.get('won') for _, r in group if r.get('won') is not None}
        return results == {won}

    groups = list(known.values())
    leftover = []
    for entry in unknown:
        matches = [group for group in groups if compatible(entry[1], group)]
        if len(matches) == 1:
            matches[0].append(entry)
        else:
            leftover.append(entry)
    if len(known) < 2:
        by_result: Dict[Any, List[Tuple[int, Dict[str, Any]]]] = {}
        for entry in leftover:
            if entry[1].get('won') is not None:
                by_result.setdefault(entry[1].get('won'), []).append(entry)
            else:
                groups.append([entry])
        groups.extend(by_result.values())
    else:
        groups.extend([entry] for entry in leftover)
    return groups


def games_in_mode(data: StackData, mode: str) -> List[StackGame]:
    return [g for g in data.games if g.mode == mode]


def _stack_rows(data: StackData, member_id: int, mode: str) -> List[Dict[str, Any]]:
    """A member's own rows from their stack games in ``mode`` (one per game)."""
    return [g.rows[member_id] for g in data.games
            if g.mode == mode and member_id in g.rows]


def _solo_rows(data: StackData, member_id: int, mode: str) -> List[Dict[str, Any]]:
    """A member's ``mode`` rows with no other stack member on their team."""
    shared = {g.match_id for g in data.games if member_id in g.rows}
    return [r for r in data.rows_by_member[member_id]
            if r.get('mode') == mode and r.get('match_id') not in shared]


def _decided(rows: Sequence[Dict[str, Any]]) -> Tuple[int, int]:
    """(wins, decided games) over rows that carry a result."""
    wins = sum(1 for r in rows if r.get('won') == 1)
    decided = sum(1 for r in rows if r.get('won') is not None)
    return wins, decided


# ---------------------------------------------------------------------------
# Win rate by stack size
# ---------------------------------------------------------------------------

class SizeGroup(NamedTuple):
    size: int
    label: str
    games: int              # decided games (the win rate's denominator)
    wins: int

    @property
    def win_rate(self) -> Optional[float]:
        return self.wins / self.games * 100 if self.games else None


def win_rate_by_size(data: StackData, mode: str) -> List[SizeGroup]:
    """Win rate solo and at each stack size the group can reach, in ``mode``.

    Solo pools every member's games with no other stack member, so it counts
    member-games; each bigger size counts stack games once, however many
    members played. Sizes with no decided games are left out.
    """
    groups = []
    solo = [row for member_id in data.member_ids
            for row in _solo_rows(data, member_id, mode)]
    wins, decided = _decided(solo)
    if decided:
        groups.append(SizeGroup(1, size_label(1), decided, wins))
    for size in range(2, len(data.member_ids) + 1):
        games = [g for g in games_in_mode(data, mode) if len(g.member_ids) == size]
        decided_games = [g for g in games if g.won is not None]
        if decided_games:
            groups.append(SizeGroup(
                size, size_label(size), len(decided_games),
                sum(1 for g in decided_games if g.won == 1)))
    return groups


# ---------------------------------------------------------------------------
# Pair synergy
# ---------------------------------------------------------------------------

class PairResult(NamedTuple):
    a: int
    b: int
    games: int              # decided games together
    wins: int
    baseline: Optional[float]       # the average pair's win rate (all pairs pooled)

    @property
    def win_rate(self) -> Optional[float]:
        return self.wins / self.games * 100 if self.games else None

    @property
    def delta(self) -> Optional[float]:
        if self.win_rate is None or self.baseline is None:
            return None
        return self.win_rate - self.baseline


def own_win_rate(data: StackData, member_id: int, mode: str) -> Optional[float]:
    """A member's win rate over all of their decided ``mode`` games."""
    return insights.pooled(STATS['win'],
                           [r for r in data.rows_by_member[member_id]
                            if r.get('mode') == mode])


def pair_synergy(data: StackData, mode: str) -> List[PairResult]:
    """Every pair's win rate together against the average pair's.

    A pair's games are the stack games both members played in, at any stack
    size. The baseline pools every pair's games, so it weighs each stack
    game as many times as it holds pairs, exactly as the pairs themselves
    do: a 5-stack game counts for ten pairs and a duo game for one. Against
    a per-game baseline every pair would look good whenever big stacks win
    more; against the members' own win rates a pair would be credited with
    whoever else tends to play alongside them. Sorted best first; pairs
    with no decided games together come last.
    """
    games = [g for g in games_in_mode(data, mode) if g.won is not None]
    counts = []
    for a, b in combinations(data.member_ids, 2):
        together = [g for g in games if a in g.rows and b in g.rows]
        counts.append((a, b, len(together), sum(1 for g in together if g.won == 1)))
    total = sum(c[2] for c in counts)
    baseline = sum(c[3] for c in counts) / total * 100 if total else None
    pairs = [PairResult(a, b, n, wins, baseline) for a, b, n, wins in counts]
    pairs.sort(key=lambda p: (p.win_rate is None, -(p.win_rate or 0), -p.games))
    return pairs


# ---------------------------------------------------------------------------
# With the stack vs without it
# ---------------------------------------------------------------------------

class MemberCompare(NamedTuple):
    member_id: int
    with_stack: Optional[float]
    without_stack: Optional[float]
    with_games: int         # stack games carrying the stat's inputs
    without_games: int      # other games carrying the stat's inputs

    @property
    def delta(self) -> Optional[float]:
        if self.with_stack is None or self.without_stack is None:
            return None
        return self.with_stack - self.without_stack


def compare_with_without(data: StackData, mode: str,
                         stat_key: str) -> List[MemberCompare]:
    """One stat per member: in their stack games against their other games.

    Both sides are pooled from counts over the member's own rows in ``mode``
    that carry the stat's inputs, in stack order. The game counts are those
    eligible games, so thresholds never credit unmeasured games (one
    analysed KAST game plus four unanalysed ones counts as one game).
    """
    stat = STATS[stat_key]
    compares = []
    for member_id in data.member_ids:
        with_rows = [r for r in _stack_rows(data, member_id, mode)
                     if trends.row_contributes(stat_key, r)]
        without_rows = [r for r in _solo_rows(data, member_id, mode)
                        if trends.row_contributes(stat_key, r)]
        compares.append(MemberCompare(
            member_id,
            insights.pooled(stat, with_rows),
            insights.pooled(stat, without_rows),
            len(with_rows), len(without_rows)))
    return compares


# ---------------------------------------------------------------------------
# Who swings the result
# ---------------------------------------------------------------------------

class MemberImpact(NamedTuple):
    member_id: int
    in_wins: float          # stat pooled over the member's stack wins
    in_losses: float        # stat pooled over the member's stack losses
    wins: int               # stack wins carrying the stat's inputs
    losses: int
    effect: float           # standardised gap between wins and losses;
                            # +/-inf for complete separation

    @property
    def gap(self) -> float:
        return self.in_wins - self.in_losses

    @property
    def separated(self) -> bool:
        """Every stack win shares one value and every loss another."""
        return math.isinf(self.effect)


def impact_samples(data: StackData, mode: str,
                   stat_key: str) -> Dict[int, Tuple[int, int]]:
    """Per member, stack wins and losses in ``mode`` with a measured value.

    These are the samples :func:`member_impact` can actually use (a defined
    per-game value on each side), as opposed to every decided stack game:
    five stack wins where only one game was analysed are one measured win.
    """
    stat = STATS[stat_key]
    samples = {}
    for member_id in data.member_ids:
        rows = _stack_rows(data, member_id, mode)
        wins = sum(1 for r in rows if r.get('won') == 1
                   and insights.game_value(stat, r) is not None)
        losses = sum(1 for r in rows if r.get('won') == 0
                     and insights.game_value(stat, r) is not None)
        samples[member_id] = (wins, losses)
    return samples


def member_impact(data: StackData, mode: str, stat_key: str) -> List[MemberImpact]:
    """Each member's stat in stack wins against stack losses, ranked by how
    sharply it separates the two.

    The ranking reuses :func:`insights.win_factors` on each member's own
    stack-game rows, so the effect is the same Cohen's d as the single-player
    view, with the same minimum wins and losses per member. Members below
    that minimum are left out.
    """
    impacts = []
    for member_id in data.member_ids:
        factors = insights.win_factors(_stack_rows(data, member_id, mode),
                                       (stat_key,))
        if factors:
            factor = factors[0]
            impacts.append(MemberImpact(member_id, factor.in_wins,
                                        factor.in_losses, factor.wins,
                                        factor.losses, factor.effect))
    impacts.sort(key=lambda i: abs(i.effect), reverse=True)
    return impacts


# ---------------------------------------------------------------------------
# Maps
# ---------------------------------------------------------------------------

def stack_win_rate_by_map(data: StackData, mode: str) -> List[insights.Group]:
    """The stack's win rate on each map in ``mode``, best first.

    Stack games only, counted once each. Returns :class:`insights.Group`
    rows so the breakdown list chart can draw them unchanged.
    """
    by_map: Dict[str, List[StackGame]] = {}
    for game in games_in_mode(data, mode):
        if game.won is not None:
            by_map.setdefault(game.map or 'Unknown', []).append(game)
    groups = [insights.Group(label,
                             sum(1 for g in games if g.won == 1) / len(games) * 100,
                             len(games))
              for label, games in by_map.items()]
    groups.sort(key=lambda g: (-(g.value or 0), g.label))
    return groups


# ---------------------------------------------------------------------------
# Trend with the stack
# ---------------------------------------------------------------------------

class MemberTrend(NamedTuple):
    member_id: int
    points: List[Tuple[datetime, float, int]]   # (week start, value, games)
    games: int                                   # stack games behind the line
    overall: Optional[float]                     # stat over the whole range
    recent: Optional[float]                      # stat over the latest window
    previous: Optional[float]                    # stat over the window before
    window: int                                  # games per window (0 = none)

    @property
    def delta(self) -> Optional[float]:
        if self.recent is None or self.previous is None:
            return None
        return self.recent - self.previous


def member_trends(data: StackData, mode: str, stat_key: str) -> List[MemberTrend]:
    """Weekly values of one stat per member, over their stack games only.

    Bucketing and the recent-vs-previous comparison come from
    :func:`trends.build_series`, so a week's value is pooled from counts,
    never an average of per-game percentages. Members with no stack games
    carrying the stat are left out.
    """
    member_trends_ = []
    for member_id in data.member_ids:
        rows = _stack_rows(data, member_id, mode)
        series = trends.build_series(rows, stat_key, (mode,), 'week')
        if not series or not series[0].points:
            continue
        found = series[0]
        member_trends_.append(MemberTrend(
            member_id,
            [(p.x, p.value, p.games) for p in found.points],
            found.games_with_data, found.overall, found.recent,
            found.previous, found.window))
    return member_trends_


# Formation facts are match/team/round records, never duplicated player extras.
def setup_formations(rows_by_member, facts, mode, geometry_hash=None, all_present=False):
    from position_insights import setup_formations as aggregate
    return aggregate(rows_by_member, facts, mode, geometry_hash, all_present)


def lurk_formations(rows_by_member, facts, mode, geometry_hash=None, all_present=False):
    from position_insights import lurk_formations as aggregate
    return aggregate(rows_by_member, facts, mode, geometry_hash, all_present)

"""Pure formation aggregation. Exact team joins, pooled counts, cautious gates."""

from collections import Counter, defaultdict
import random
import re
import statistics

from positions import RULES_VERSION

# Reviewable reporting safeguards, not proof of accuracy or causality.
MIN_SETUP_ROUNDS = 30
MIN_GAMES = 5
MIN_COVERAGE = 0.60
MIN_LURK_ROUNDS = 20
MIN_OTHER_ROUNDS = 30
BOOTSTRAP_SAMPLES = 300


def _summary(facts):
    decided = [f for f in facts if f["won"] is not None]
    times = [f["snapshot_ms"] / 1000 for f in facts if f["snapshot_ms"] is not None]
    return dict(
        rounds=len(decided),
        observed=len(facts),
        wins=sum(f["won"] for f in decided),
        games=len({f["match_id"] for f in decided}),
        median_seconds=statistics.median(times) if times else None,
        within_15s=sum(f.get("within_15s", False) for f in facts),
        rate=100 * sum(f["won"] for f in decided) / len(decided) if decided else None,
    )


def _interval(facts):
    """Deterministic bounded match-cluster bootstrap; never resample rounds."""
    groups = defaultdict(lambda: [0, 0])
    for f in facts:
        if f["won"] is not None:
            groups[f["match_id"]][0] += int(f["won"])
            groups[f["match_id"]][1] += 1
    games = list(groups.values())
    if len(games) < MIN_GAMES:
        return None
    rng = random.Random(783)
    rates = []
    for _ in range(BOOTSTRAP_SAMPLES):
        sample = [rng.choice(games) for _ in games]
        rates.append(100 * sum(x[0] for x in sample) / sum(x[1] for x in sample))
    rates.sort()
    return rates[int(0.025 * len(rates))], rates[int(0.975 * len(rates)) - 1]


SITES = ("A", "Mid", "B", "C")
_SPAWNS = ("Attacker Side", "Defender Side")

# Shapes that mean the same on every map, so rounds pool across maps and timing.
STACKED = "Stacked on one site"
TOGETHER = "All 5 together"
LURK = "4 together + possible lurk"
APART = "4 together + 1 apart"
SPLITS = ("Split 3-2", "Split 3-1-1", "Split 2-2-1")
SPREAD = "Spread out"
SHAPES = {
    "attack": (TOGETHER, LURK, APART) + SPLITS + (SPREAD,),
    "defense": (STACKED, TOGETHER, APART) + SPLITS + (SPREAD,),
}


def map_key(name):
    """Stable select value for a map name ("Ascent" -> "ascent")."""
    return re.sub(r"[^a-z0-9]", "", str(name or "").lower())


def shape_of(fact):
    """The team's shape at the snapshot, independent of the map's callouts.

    Defense checks the site first: four or more defenders on one site is a stack
    whether or not the fifth stands within grouping distance.
    """
    sizes = list(fact.get("cluster_sizes") or [])
    counts = fact.get("region_counts") or {}
    if fact["side"] == "defense" and any(counts.get(s, 0) >= 4 for s in ("A", "B", "C")):
        return STACKED
    if sizes == [5]:
        return TOGETHER
    if fact.get("isolated_puuid"):
        return LURK
    if sizes == [4, 1]:
        return APART
    name = "Split " + "-".join(map(str, sizes))
    return name if name in SPLITS else SPREAD


def site_split(fact):
    """Where the five stood by callout region, in map order: "A 2 · Mid 1 · B 2".
    A player between callouts is "unclear" rather than guessed."""
    counts = fact.get("region_counts") or {}
    # Regions are coarse (A main and A lobby are both "A"), so a split shape can
    # sit in one region: name that as an area, not a count that reads as a stack.
    for site in SITES:
        if counts.get(site, 0) == sum(counts.values()) == 5:
            return "all around {}".format(site)
    parts = ["{} {}".format(site, counts[site]) for site in SITES if counts.get(site)]
    spawn = sum(counts.get(s, 0) for s in _SPAWNS)
    if spawn:
        parts.append("spawn {}".format(spawn))
    if counts.get("?"):
        parts.append("unclear {}".format(counts["?"]))
    return " · ".join(parts)


def formation_scope(rows_by_member, facts, mode, geometry_hash=None, all_present=False,
                    map_filter=None):
    """Do not use legacy equal-result team fallback for positional joins.

    ``map_filter`` is a ``map_key`` value; ``None`` keeps every map.
    """
    def wanted(map_name):
        return map_filter is None or map_key(map_name) == map_filter

    groups = defaultdict(dict)
    for member, rows in rows_by_member.items():
        for row in rows:
            team = str(row.get("team") or "").lower()
            if (row.get("mode") == mode and team in ("red", "blue") and row.get("puuid")
                    and wanted(row.get("map"))):
                groups[(row["match_id"], team)].setdefault(member, row)
    groups = {
        k: v
        for k, v in groups.items()
        if len(v) >= 2 and (not all_present or len(v) == len(rows_by_member))
    }
    unique = {}
    for f in facts:
        key = (f["match_id"], f["team"])
        if key in groups:
            unique.setdefault((f["match_id"], f["team"], f["round_index"]), f)
    totals = Counter()
    for key, members in groups.items():
        row = next(iter(members.values()))
        observed = sum(k[:2] == key for k in unique)
        totals[row.get("map") or "unknown"] += max(
            row.get("rounds_played") or 0, observed
        )
    valid, exclusions = [], Counter()
    for f in unique.values():
        current = f["rules_version"] == RULES_VERSION and (
            geometry_hash is None or f["geometry_hash"] == geometry_hash
        )
        if current and f["eligible"]:
            valid.append(f)
        else:
            exclusions.update(f["excluded"] if current else ["stale-analysis"])
    exclusions["not-analysed"] += max(0, sum(totals.values()) - len(unique))
    covered = Counter(f["map"] for f in valid)
    coverage = {m: covered[m] / n if n else 0 for m, n in totals.items()}
    times = [f["snapshot_ms"] / 1000 for f in valid if f["snapshot_ms"] is not None]
    return dict(
        groups=groups,
        facts=valid,
        total=sum(totals.values()),
        classified=len(valid),
        exclusions=dict(exclusions),
        coverage=coverage,
        # Pooled across maps, so missing analysis on any map counts against it.
        coverage_all=len(valid) / sum(totals.values()) if sum(totals.values()) else 0,
        presence=sorted({len(v) for v in groups.values()}),
        median_seconds=statistics.median(times) if times else None,
        within_15s=sum(bool(f.get("within_15s")) for f in valid),
    )


def setup_formations(rows_by_member, facts, mode, geometry_hash=None, all_present=False,
                     map_filter=None):
    """Round win rate per side and shape, pooled across maps and timing."""
    scope = formation_scope(rows_by_member, facts, mode, geometry_hash, all_present,
                            map_filter)
    buckets = defaultdict(list)
    for f in scope["facts"]:
        if f["side"] in SHAPES:
            buckets[(f["side"], shape_of(f))].append(f)
    side_totals = Counter(f["side"] for group in buckets.values() for f in group)
    rows = []
    for side, shapes in SHAPES.items():
        for shape in shapes:
            group = buckets.get((side, shape))
            if not group:
                continue
            summary = _summary(group)
            coverage = scope["coverage_all"]
            enough = (
                summary["rounds"] >= MIN_SETUP_ROUNDS
                and summary["games"] >= MIN_GAMES
                and coverage >= MIN_COVERAGE
            )
            splits = Counter(site_split(f) for f in group)
            common, count = splits.most_common(1)[0]
            rows.append(
                dict(
                    summary,
                    side=side,
                    label=shape,
                    share=len(group) / side_totals[side],
                    common_split=common,
                    common_share=count / len(group),
                    coverage=coverage,
                    sufficient=enough,
                    interval=_interval(group) if enough else None,
                )
            )
    return dict(scope, rows=rows)


def lurk_formations(rows_by_member, facts, mode, geometry_hash=None, all_present=False,
                    map_filter=None):
    """Per member: attack rounds as the possible lurk against their other attack
    rounds, pooled across maps and timing."""
    scope = formation_scope(rows_by_member, facts, mode, geometry_hash, all_present,
                            map_filter)
    buckets = defaultdict(lambda: [[], []])
    for f in scope["facts"]:
        if f["side"] != "attack":
            continue
        for member, row in scope["groups"][(f["match_id"], f["team"])].items():
            candidate = f["isolated_puuid"] == row["puuid"]
            buckets[member][0 if candidate else 1].append(f)
    rows = []
    for member, (candidate, other) in buckets.items():
        c, o = _summary(candidate), _summary(other)
        coverage = scope["coverage_all"]
        enough = (
            c["rounds"] >= MIN_LURK_ROUNDS
            and o["rounds"] >= MIN_OTHER_ROUNDS
            and min(c["games"], o["games"]) >= MIN_GAMES
            and coverage >= MIN_COVERAGE
        )
        attack = c["observed"] + o["observed"]
        rows.append(
            dict(
                c,
                member=member,
                other=o,
                attack_rounds=attack,
                share=c["observed"] / attack if attack else 0,
                delta=(c["rate"] - o["rate"]
                       if c["rate"] is not None and o["rate"] is not None else None),
                coverage=coverage,
                sufficient=enough,
                interval=_interval(candidate) if enough else None,
            )
        )
    rows.sort(key=lambda r: (-r["share"], r["member"]))
    return dict(scope, rows=rows)

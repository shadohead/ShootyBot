"""Pure formation aggregation. Exact team joins, pooled counts, cautious gates."""

from collections import Counter, defaultdict
import random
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


def formation_scope(rows_by_member, facts, mode, geometry_hash=None, all_present=False):
    """Do not use legacy equal-result team fallback for positional joins."""
    groups = defaultdict(dict)
    for member, rows in rows_by_member.items():
        for row in rows:
            team = str(row.get("team") or "").lower()
            if row.get("mode") == mode and team in ("red", "blue") and row.get("puuid"):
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
    return dict(
        groups=groups,
        facts=valid,
        total=sum(totals.values()),
        classified=len(valid),
        exclusions=dict(exclusions),
        coverage=coverage,
        presence=sorted({len(v) for v in groups.values()}),
    )


def setup_formations(
    rows_by_member, facts, mode, geometry_hash=None, all_present=False
):
    scope = formation_scope(rows_by_member, facts, mode, geometry_hash, all_present)
    buckets = defaultdict(list)
    for f in scope["facts"]:
        band = "0-15s" if f["within_15s"] else "15-30s"
        buckets[(f["map"], f["side"], band, f["setup_label"])].append(f)
    rows = []
    for (map_name, side, band, label), group in sorted(buckets.items()):
        summary = _summary(group)
        coverage = scope["coverage"].get(map_name, 0)
        enough = (
            summary["rounds"] >= MIN_SETUP_ROUNDS
            and summary["games"] >= MIN_GAMES
            and coverage >= MIN_COVERAGE
        )
        rows.append(
            dict(
                summary,
                map=map_name,
                side=side,
                band=band,
                label=label,
                coverage=coverage,
                sufficient=enough,
                interval=_interval(group) if enough else None,
            )
        )
    return dict(scope, rows=rows)


def lurk_formations(rows_by_member, facts, mode, geometry_hash=None, all_present=False):
    scope = formation_scope(rows_by_member, facts, mode, geometry_hash, all_present)
    buckets = defaultdict(lambda: [[], []])
    for f in scope["facts"]:
        if f["side"] != "attack":
            continue
        for member, row in scope["groups"][(f["match_id"], f["team"])].items():
            band = "0-15s" if f["within_15s"] else "15-30s"
            candidate = f["isolated_puuid"] == row["puuid"]
            buckets[(member, f["map"], band)][0 if candidate else 1].append(f)
    rows = []
    for (member, map_name, band), (candidate, other) in sorted(buckets.items()):
        c, o = _summary(candidate), _summary(other)
        coverage = scope["coverage"].get(map_name, 0)
        enough = (
            c["rounds"] >= MIN_LURK_ROUNDS
            and o["rounds"] >= MIN_OTHER_ROUNDS
            and min(c["games"], o["games"]) >= MIN_GAMES
            and coverage >= MIN_COVERAGE
        )
        rows.append(
            dict(
                c,
                member=member,
                map=map_name,
                band=band,
                other=o,
                attack_rounds=c["observed"] + o["observed"],
                coverage=coverage,
                sufficient=enough,
                interval=_interval(candidate) if enough else None,
            )
        )
    return dict(scope, rows=rows)

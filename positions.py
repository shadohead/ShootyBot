"""Pure, conservative first-contact formation facts from Henrik event snapshots.

Callouts are sparse landmarks, not reviewed room polygons. No tactical intent
or continuous movement can be inferred. Rules require full-match validation.
"""

import collections
import itertools
import math

RULES_VERSION = "formations-2"
# Reviewable hypotheses, not learned or validated tactical boundaries.
EARLY_MS = 30_000
SENSITIVITY_MS = 15_000
GROUP_DIAMETER = 2_500
ISOLATION_GAP = 3_000
CALLOUT_MAX_DISTANCE = 1_800
REGION_MARGIN = 350
SUPPORTED_MODES = ("competitive", "unrated", "premier", "swiftplay", "spikerush")


def xy(p):
    if not isinstance(p, dict):
        return None
    x, y = p.get("x"), p.get("y")
    if any(
        isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v)
        for v in (x, y)
    ):
        return None
    return {"x": x, "y": y}


def distance(a, b):
    return math.hypot(a["x"] - b["x"], a["y"] - b["y"])


def uv(p, m):
    # World axes are swapped relative to the asset image's horizontal/vertical axes.
    return (
        p["y"] * m["xMultiplier"] + m["xScalarToAdd"],
        p["x"] * m["yMultiplier"] + m["yScalarToAdd"],
    )


def normalize(raw):
    data = raw.get("data", raw) if isinstance(raw, dict) else raw
    if isinstance(data, list):
        if len(data) != 1:
            raise ValueError("Supply exactly one match, not an arbitrary history list")
        data = data[0]
    if not isinstance(data, dict) or data.get("is_available") is False:
        raise ValueError("Match unavailable")
    v4 = isinstance(data.get("players"), list)
    roster = {}

    def player(p):
        if p.get("puuid"):
            roster[p["puuid"]] = {
                "team": str(p.get("team", "")).lower(),
                "name": p.get("name", p["puuid"]),
                "agent": p.get("agent") or p.get("character"),
            }

    for p in (
        (data.get("players") or [])
        if v4
        else (data.get("players") or {}).get("all_players", [])
    ):
        player(p)
    roster_ids = set(roster)

    def locations(ls):
        out = {}
        for loc in ls or []:
            p = (
                loc.get("player", {})
                if v4
                else {
                    "puuid": loc.get("player_puuid"),
                    "team": loc.get("player_team"),
                    "name": loc.get("player_display_name"),
                }
            )
            spot = xy(loc.get("location"))
            if p.get("puuid") and spot:
                if p["puuid"] not in roster:
                    player(p)
                out[p["puuid"]] = dict(
                    spot, view_radians=loc.get("view_radians"), source="snapshot"
                )
        return out

    def kill(k, fallback=None):
        if v4:
            victim, killer = k.get("victim") or {}, k.get("killer") or {}
            t, locs, dead = (
                k.get("time_in_round_in_ms"),
                k.get("player_locations"),
                k.get("location"),
            )
            weapon = (k.get("weapon") or {}).get("name")
        else:
            victim = {
                "puuid": k.get("victim_puuid"),
                "team": k.get("victim_team"),
                "name": k.get("victim_display_name"),
            }
            killer = {
                "puuid": k.get("killer_puuid") or fallback,
                "team": k.get("killer_team"),
                "name": k.get("killer_display_name"),
            }
            t, locs, dead = (
                k.get("kill_time_in_round"),
                k.get("player_locations_on_kill"),
                k.get("victim_death_location"),
            )
            weapon = k.get("damage_weapon_name")
        for p in (victim, killer):
            if p.get("puuid") not in roster:
                player(p)
        return {
            "kind": "kill",
            "t": t,
            "positions": locations(locs),
            "victim": victim.get("puuid"),
            "killer": killer.get("puuid"),
            "death_location": xy(dead),
            "weapon": weapon,
        }

    rounds = []
    has_rounds = bool(data.get("rounds"))
    for i, r in enumerate(data.get("rounds") or []):
        rid = r.get("id", i) if v4 else i
        events = []
        # Use ONE kill representation, never both nested and top-level duplicates.
        ks = [
            k
            for p in (r.get("player_stats") or [])
            for k in (p.get("kill_events") or [])
        ]
        if v4 or not ks:
            ks = [k for k in (data.get("kills") or []) if k.get("round") == rid]
        for k in ks:
            events.append(kill(k))
        plant_info = r.get("plant" if v4 else "plant_events") or {}
        plant_actor = plant_info.get("player" if v4 else "planted_by") or {}
        planter = (
            roster.get(plant_actor.get("puuid"), {}).get("team")
            or str(plant_actor.get("team") or "").lower()
        )
        site = plant_info.get("site" if v4 else "plant_site")
        plant_without_time = bool(
            plant_actor or site or r.get("bomb_planted")
        ) and not _time(
            plant_info.get("round_time_in_ms" if v4 else "plant_time_in_round")
        )
        for kind in ("plant", "defuse"):
            e = r.get(kind if v4 else kind + "_events") or {}
            t = e.get("round_time_in_ms" if v4 else kind + "_time_in_round")
            if not _time(t):
                continue
            actor = (
                e.get(
                    "player"
                    if v4
                    else ("planted_by" if kind == "plant" else "defused_by")
                )
                or {}
            )
            # Henrik fills every v2/v3 round's plant/defuse block, with time 0
            # and no actor when nothing happened: only a flag or actor is proof.
            flag = "bomb_planted" if kind == "plant" else "bomb_defused"
            if not (r[flag] if isinstance(r.get(flag), bool) else actor):
                continue
            pos = locations(
                e.get("player_locations" if v4 else "player_locations_on_" + kind)
            )
            point = xy(e.get("location" if v4 else kind + "_location"))
            if actor.get("puuid") not in roster:
                player(actor)
            if actor.get("puuid") and point and actor["puuid"] not in pos:
                pos[actor["puuid"]] = dict(
                    point, source=kind + "_location", view_radians=None
                )
            if kind == "plant":
                planter = (
                    roster.get(actor.get("puuid"), {}).get("team")
                    or str(actor.get("team", "")).lower()
                )
                site = e.get("site" if v4 else "plant_site")
            events.append(
                {
                    "kind": kind,
                    "t": t,
                    "positions": pos,
                    "location": point,
                    "site": site,
                    "actor": actor.get("puuid"),
                }
            )
        rounds.append(
            {
                "id": rid,
                "events": events,
                "winner": str(r.get("winning_team") or "").lower() or None,
                "winner_role": str(r.get("winning_team_role") or "").lower(),
                "planter_team": planter,
                "site": site,
                "plant_without_time": plant_without_time,
            }
        )
    if not has_rounds:
        by_round = collections.defaultdict(list)
        for k in data.get("kills") or []:
            by_round[k.get("round", 0)].append(kill(k))
        rounds = [
            {
                "id": rid,
                "events": es,
                "winner": None,
                "winner_role": "",
                "planter_team": None,
                "site": None,
            }
            for rid, es in sorted(by_round.items())
        ]
    metadata = data.get("metadata") or {}
    mode = (
        metadata.get("mode_id") or metadata.get("mode") or metadata.get("queue") or ""
    )
    if isinstance(mode, dict):
        mode = mode.get("id") or mode.get("name") or ""
    mode = str(mode).lower().replace(" ", "").replace("_", "")
    half = {
        "competitive": 12,
        "unrated": 12,
        "premier": 12,
        "swiftplay": 4,
        "spikerush": 3,
    }.get(mode)
    other = {"red": "blue", "blue": "red"}
    first_atk = None
    if half:
        evidence = set()
        for r in rounds:
            t = r["planter_team"]
            if t in other and r["id"] < 2 * half:
                evidence.add(t if r["id"] < half else other[t])
        if len(evidence) == 1:
            first_atk = next(iter(evidence))
    for r in rounds:
        atk, source = None, "unknown"
        role, winner = r["winner_role"], r["winner"]
        if winner in other and role in (
            "attacker",
            "attack",
            "attacking",
            "defender",
            "defense",
            "defending",
        ):
            atk = (
                winner if role in ("attacker", "attack", "attacking") else other[winner]
            )
            source = "v4.winning_team_role"
        elif r["planter_team"] in other:
            atk, source = r["planter_team"], "plant"
        elif half and first_atk and r["id"] < 2 * half:
            atk = first_atk if r["id"] < half else other[first_atk]
            source = "plant-half-inference"
        if atk and r["planter_team"] in other and atk != r["planter_team"]:
            atk, source = None, "conflicting-side-evidence"
        if half and len(evidence) > 1 and r["id"] < 2 * half:
            atk, source = None, "conflicting-side-evidence"
        r["attacker"], r["side_source"] = atk, source
    return {
        "metadata": metadata,
        "mode": mode,
        "roster": roster,
        "rounds": rounds,
        "roster_ids": roster_ids,
        "format": "v4" if v4 else ("v2/v3" if has_rounds else "kills-only"),
    }


def apply_side_resolver(n, data, side_resolver):
    """Let the production side inference name each v2/v3 round's attackers."""
    if side_resolver and n["format"] == "v2/v3":
        inferred = side_resolver(data.get("rounds") or [], n["roster"], n["mode"])
        for r, attacker in zip(n["rounds"], inferred):
            if r["side_source"] != "conflicting-side-evidence":
                r["attacker"] = attacker


def region(p, m):
    if not m or not m.get("callouts"):
        return {"region": "?", "callout": "?", "distance": None, "margin": None}
    ds = sorted(
        (distance(p, c["location"]), i, c)
        for i, c in enumerate(m["callouts"])
        if xy(c.get("location"))
    )
    if not ds:
        return {"region": "?", "callout": "?", "distance": None, "margin": None}
    d, _, c = ds[0]
    other = next(
        (d2 for d2, _, c2 in ds if c2["superRegionName"] != c["superRegionName"]),
        math.inf,
    )
    # Distance to sparse labels is a heuristic, not a region polygon lookup.
    accepted = d <= CALLOUT_MAX_DISTANCE and other - d >= REGION_MARGIN
    return {
        "region": c["superRegionName"] if accepted else "?",
        "nearest_region": c["superRegionName"],
        "callout": c["regionName"],
        "distance": round(d),
        "margin": round(other - d) if math.isfinite(other) else None,
    }


def shape(points, group_radius, gap):
    ids = sorted(points)
    clusters = [[p] for p in ids]
    # Complete linkage avoids a chain of nearby players spanning the entire map.
    while len(clusters) > 1:
        choices = [
            (max(distance(points[a], points[b]) for a in ca for b in cb), i, j)
            for i, ca in enumerate(clusters)
            for j, cb in enumerate(clusters)
            if i < j
        ]
        d, i, j = min(choices)
        if d > group_radius:
            break
        clusters[i] += clusters[j]
        clusters.pop(j)
    sizes = sorted((len(c) for c in clusters), reverse=True)
    result = {
        "clusters": sizes,
        "diameter": round(
            max(
                (
                    distance(points[a], points[b])
                    for a, b in itertools.combinations(ids, 2)
                ),
                default=0,
            )
        ),
        "isolated_player": None,
        "label": "incomplete",
    }
    if len(ids) != 5:
        return result
    if sizes == [5]:
        result["label"] = "grouped-5"
    elif sizes == [4, 1]:
        solo = next(c[0] for c in clusters if len(c) == 1)
        sep = min(distance(points[solo], points[p]) for p in ids if p != solo)
        result["isolation_gap"] = round(sep)
        if sep >= gap:
            result.update(label="4+1-isolated", isolated_player=solo)
        else:
            result["label"] = "4+1-near"
    else:
        result["label"] = "spread-" + "+".join(map(str, sizes))
    return result


def _time(value):
    return (
        not isinstance(value, bool)
        and isinstance(value, (int, float))
        and math.isfinite(value)
        and value >= 0
    )


def analyze_positions(raw, geometry, rules_version=RULES_VERSION, side_resolver=None):
    """Return compact facts, one per round/team, including excluded observations.

    ``side_resolver`` is the existing ValorantClient side inference in production.
    Normalization adds consistency checks and conservative v4 role support.
    No network, disk, aliases, or cross-event position repair occurs here.
    """
    try:
        n = normalize(raw)
    except (ValueError, TypeError, AttributeError):
        return []
    data = raw.get("data", raw)
    if isinstance(data, list):
        data = data[0]
    apply_side_resolver(n, data, side_resolver)
    maps = geometry.get("maps", []) if isinstance(geometry, dict) else geometry
    map_ref = n["metadata"].get("map")
    refs = (
        {str(map_ref).lower()}
        if not isinstance(map_ref, dict)
        else {str(v).lower() for v in map_ref.values()}
    )
    m = next(
        (
            m
            for m in maps
            if refs & {str(m.get(k)).lower() for k in ("uuid", "displayName", "mapUrl")}
        ),
        None,
    )
    roster = n["roster"]
    teams = sorted({p["team"] for p in roster.values()} | {"red", "blue"})
    valid_roster = (
        set(teams) == {"red", "blue"}
        and len(roster) == 10
        and n["roster_ids"] == set(roster)
        and all(sum(p["team"] == t for p in roster.values()) == 5 for t in teams)
    )
    ordered = [
        k
        for k in ("A", "Mid", "B", "C", "Attacker Side", "Defender Side")
        if m and any(c["superRegionName"] == k for c in m.get("callouts") or [])
    ]
    facts = []
    for r in n["rounds"]:
        seen, events = set(), []
        for e in r["events"]:
            identity = (e["kind"], e["t"], e.get("killer"), e.get("victim"))
            if identity not in seen:
                events.append(e)
                seen.add(identity)
        unknown_time = any(e["kind"] == "kill" and not _time(e["t"]) for e in events)
        events = sorted(
            (e for e in events if _time(e["t"])), key=lambda e: (e["t"], e["kind"])
        )
        kills = [e for e in events if e["kind"] == "kill"]
        event = next((e for e in events if e["positions"]), None)
        points = dict(event["positions"]) if event else {}
        recovered = None
        if (
            event
            and event["kind"] == "kill"
            and event.get("victim")
            and event["victim"] not in points
            and event.get("death_location")
        ):
            recovered = event["victim"]
            points[recovered] = event["death_location"]
        plants = [e for e in events if e["kind"] == "plant"]
        phase = "preplant"
        if not event or n["format"] == "kills-only" or r.get("plant_without_time"):
            phase = "unknown"
        elif any(e["t"] == event["t"] for e in plants):
            phase = "at-plant"
        elif any(e["t"] < event["t"] for e in plants) or event["kind"] == "defuse":
            phase = "postplant"
        for team in teams:
            pts = {
                p: points[p]
                for p in roster
                if roster[p]["team"] == team and p in points
            }
            spatial = shape(pts, GROUP_DIAMETER, ISOLATION_GAP)
            regions = {p: region(pt, m)["region"] for p, pt in pts.items()}
            counts = dict(collections.Counter(regions.values()))
            reasons = []
            if n["mode"] not in SUPPORTED_MODES:
                reasons.append("mode-unsupported-or-missing")
            if not valid_roster:
                reasons.append("not-standard-five-v-five")
            if len(pts) != 5:
                reasons.append("incomplete-five")
            if not event:
                reasons.append("no-snapshot")
            elif event["t"] > EARLY_MS:
                reasons.append("late")
            if phase != "preplant":
                reasons.append("phase-" + phase)
            if event and event["kind"] != "kill":
                reasons.append("not-first-contact")
            if event and sum(k["t"] == event["t"] for k in kills) > 1:
                reasons.append("simultaneous-kills")
            if event and any(k["t"] < event["t"] for k in kills):
                reasons.append("earlier-death")
            if unknown_time:
                reasons.append("kill-time-unknown")
            if not m:
                reasons.append("map-unverified")
            if not r["attacker"]:
                reasons.append("side-unknown")
            # A player between callouts keeps the round: shapes come from distances
            # alone, and region-based labels below need every region they use.
            side = (
                ("attack" if team == r["attacker"] else "defense")
                if r["attacker"]
                else "unknown"
            )
            # Always preserve named order, including spawn occupancy and unknowns.
            occupancy = " ".join("{}={}".format(k, counts.get(k, 0)) for k in ordered)
            if counts.get("?"):
                occupancy += " unknown={}".format(counts["?"])
            core = max(counts, key=counts.get) if counts else None
            solo = spatial["isolated_player"]
            candidate = bool(
                side == "attack"
                and solo
                and counts.get(core) == 4
                and core in ("A", "B", "C", "Mid")
                and regions[solo] in ("A", "B", "C", "Mid")
                and regions[solo] != core
            )
            label = occupancy or "unknown"
            if spatial["clusters"] == [5]:
                label = "5 grouped" + (" near " + core if counts.get(core) == 5 else "")
            elif candidate:
                label = "4+1 possible lurk"
            elif solo:
                label = "4+1 spatial separation"
            elif (
                side == "defense"
                and counts.get(core, 0) >= 4
                and core in ("A", "B", "C")
            ):
                label = core + "-heavy"
            facts.append(
                dict(
                    round_index=r["id"],
                    team=team,
                    side=side,
                    side_source=r["side_source"],
                    map=m["displayName"] if m else str(map_ref or "unknown"),
                    map_id=m["uuid"] if m else None,
                    patch=n["metadata"].get("game_version"),
                    mode=n["mode"],
                    won=(team == r["winner"]) if r["winner"] in teams else None,
                    event_kind=event["kind"] if event else None,
                    snapshot_ms=event["t"] if event else None,
                    phase=phase,
                    players_observed=len(pts),
                    reconstructed_victim=recovered if recovered in pts else None,
                    region_counts=counts,
                    occupancy=occupancy,
                    cluster_sizes=spatial["clusters"],
                    diameter=spatial["diameter"],
                    isolated_puuid=solo if candidate and not reasons else None,
                    setup_label=label,
                    eligible=not reasons,
                    excluded=reasons,
                    within_15s=bool(not reasons and event["t"] <= SENSITIVITY_MS),
                    plant_site=r["site"],
                    rules_version=rules_version,
                )
            )
    return facts

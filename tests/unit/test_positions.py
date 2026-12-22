"""Synthetic v2/v3/v4 shapes matching the documented public kill excerpt.

No public player identifiers or payload are distributed with these tests.
"""

import copy
import json
from unittest.mock import patch

import pytest

from database import DatabaseManager
from position_geometry import GeometryCache, geometry_hash
from position_insights import lurk_formations, setup_formations, shape_of, site_split
from position_store import load, record, status, unanalysed
from positions import RULES_VERSION, analyze_positions, shape
from valorant_client import ValorantClient


def geometry():
    maps = [
        dict(
            uuid="test-map",
            displayName="Bind",
            mapUrl="/Game/Test",
            callouts=[
                dict(superRegionName=r, regionName="Site", location=dict(x=x, y=0))
                for r, x in [("A", 0), ("B", 7000)]
            ],
        )
    ]
    return dict(maps=maps, hash=geometry_hash(maps))


def full_match():
    players = [dict(puuid=f"{t}{i}", team=t) for t in ("red", "blue") for i in range(5)]
    locations = [
        dict(
            player_puuid=p["puuid"],
            player_team=p["team"],
            location=dict(
                x=7000 if p["puuid"] == "red4" else int(p["puuid"][-1]) * 100,
                y=200 if p["team"] == "blue" else 0,
            ),
        )
        for p in players
        if p["puuid"] != "red0"
    ]
    kill = dict(
        killer_puuid="blue0",
        killer_team="blue",
        victim_puuid="red0",
        victim_team="red",
        victim_death_location=dict(x=0, y=0),
        kill_time_in_round=10000,
        player_locations_on_kill=locations,
    )
    return dict(
        metadata=dict(matchid="m", mode="Competitive", map="Bind"),
        players=dict(all_players=players),
        rounds=[
            dict(
                winning_team="Red",
                player_stats=[dict(kill_events=[kill])],
                plant_events=dict(
                    planted_by=dict(puuid="red1", team="Red"),
                    plant_time_in_round=45000,
                    plant_site="A",
                ),
            )
        ],
    )


def red(match=None):
    return next(
        f
        for f in analyze_positions(match or full_match(), geometry())
        if f["team"] == "red"
    )


def kill_of(match):
    return match["rounds"][0]["player_stats"][0]["kill_events"][0]


def test_first_victim_reconstruction_and_v2_envelope():
    f = red({"data": full_match()})
    assert f["eligible"] and f["players_observed"] == 5
    assert f["reconstructed_victim"] == "red0"
    assert f["isolated_puuid"] == "red4"
    assert f["setup_label"] == "4+1 possible lurk"
    assert f["occupancy"] == "A=4 B=1"
    assert f["won"] is True and f["within_15s"]


def test_no_cross_time_repair_and_earlier_missing_snapshot():
    m = full_match()
    early = copy.deepcopy(kill_of(m))
    early["player_locations_on_kill"] = []
    early["kill_time_in_round"] = 1000
    m["rounds"][0]["player_stats"][0]["kill_events"].insert(0, early)
    assert "earlier-death" in red(m)["excluded"]
    m = full_match()
    kill_of(m)["player_locations_on_kill"].pop()
    later = copy.deepcopy(kill_of(full_match()))
    later["kill_time_in_round"] = 15000
    m["rounds"][0]["player_stats"][0]["kill_events"].append(later)
    assert (
        "incomplete-five"
        in next(f for f in analyze_positions(m, geometry()) if f["team"] == "blue")[
            "excluded"
        ]
    )


@pytest.mark.parametrize("time", [30001, 50000])
def test_late_and_postplant_rejected(time):
    m = full_match()
    kill_of(m)["kill_time_in_round"] = time
    assert not red(m)["eligible"]
    assert "late" in red(m)["excluded"]


def test_plant_only_ties_unknown_times_and_duplicate_representations():
    m = full_match()
    m["kills"] = [dict(kill_of(m), round=0)]
    assert red(m)["eligible"]
    m["rounds"][0]["player_stats"][0]["kill_events"].append(copy.deepcopy(kill_of(m)))
    assert red(m)["eligible"]
    kill_of(m)["victim_puuid"] = "blue1"
    assert "simultaneous-kills" in red(m)["excluded"]
    kill_of(m)["kill_time_in_round"] = None
    assert "kill-time-unknown" in red(m)["excluded"]
    m = full_match()
    plant = m["rounds"][0]["plant_events"]
    plant["player_locations_on_plant"] = kill_of(m)["player_locations_on_kill"]
    plant["plant_time_in_round"] = 12000
    m["rounds"][0]["player_stats"] = []
    assert "phase-at-plant" in red(m)["excluded"]


@pytest.mark.parametrize("coordinate", [None, float("nan"), float("inf"), True, "1"])
def test_invalid_coordinates_are_missing(coordinate):
    m = full_match()
    kill_of(m)["victim_death_location"]["x"] = coordinate
    assert "incomplete-five" in red(m)["excluded"]


def test_unknown_regions_and_same_site_separation_do_not_imply_lurk():
    m = full_match()
    kill_of(m)["player_locations_on_kill"][3]["location"] = dict(x=3500, y=0)
    # Between callouts keeps the round but never makes a region-based lurk.
    f = red(m)
    assert f["eligible"] and f["isolated_puuid"] is None
    assert "unclear 1" in site_split(f)
    g = geometry()
    g["maps"][0]["callouts"][1]["superRegionName"] = "A"
    f = analyze_positions(full_match(), g)[1]
    assert f["isolated_puuid"] is None and f["setup_label"] == "4+1 spatial separation"


def test_empty_plant_block_is_not_a_plant():
    """Henrik fills every v2/v3 round's plant block with time 0 and no actor
    when nobody planted; that must not make the first kill post-plant."""
    m = full_match()
    r = m["rounds"][0]
    r["bomb_planted"] = False
    r["plant_events"] = dict(plant_location=dict(x=0, y=0), planted_by=None,
                             plant_site=None, plant_time_in_round=0,
                             player_locations_on_plant=None)
    r["defuse_events"] = dict(defuse_time_in_round=0, defused_by=None)
    f = red(m)
    assert f["phase"] == "preplant" and "phase-postplant" not in f["excluded"]


def test_complete_link_prevents_chaining():
    points = {str(i): dict(x=i * 2000, y=0) for i in range(5)}
    result = shape(points, 2500, 3000)
    assert result["clusters"] != [5]
    assert result["diameter"] == 8000


def test_sides_match_existing_logic_halves_ot_and_conflicts():
    m = full_match()
    m["rounds"] = [copy.deepcopy(m["rounds"][0]) for _ in range(26)]
    for i, r in enumerate(m["rounds"]):
        r["plant_events"] = {} if i != 0 else r["plant_events"]
    expected = ValorantClient._attacking_team_by_round(
        m["rounds"], {p["puuid"]: p for p in m["players"]["all_players"]}, "competitive"
    )
    facts = analyze_positions(
        m, geometry(), side_resolver=ValorantClient._attacking_team_by_round
    )
    actual = [f["side"] for f in facts if f["team"] == "red"]
    assert actual == [
        ("attack" if t == "red" else "defense") if t else "unknown" for t in expected
    ]
    m["rounds"][1]["plant_events"] = dict(
        planted_by=dict(team="blue"), plant_time_in_round=45000
    )
    assert all(f["side"] == "unknown" for f in analyze_positions(m, geometry()))


def test_v4_roles_and_conflicting_plant():
    m = full_match()
    k = kill_of(m)
    v4 = dict(
        metadata=m["metadata"],
        players=m["players"]["all_players"],
        rounds=[dict(id=24, winning_team="Red", winning_team_role="Attacker")],
        kills=[
            dict(
                round=24,
                killer=dict(puuid="blue0", team="Blue"),
                victim=dict(puuid="red0", team="Red"),
                location=k["victim_death_location"],
                time_in_round_in_ms=10000,
                player_locations=[
                    dict(
                        player=dict(puuid=p["player_puuid"], team=p["player_team"]),
                        location=p["location"],
                    )
                    for p in k["player_locations_on_kill"]
                ],
            )
        ],
    )
    assert red(v4)["eligible"]
    v4["rounds"][0]["plant"] = dict(
        player=dict(puuid="blue0", team="Blue"), round_time_in_ms=45000
    )
    assert red(v4)["side"] == "unknown"


@pytest.mark.parametrize("mode", ["deathmatch", "teamdeathmatch", "custom", ""])
def test_non_round_modes_rejected(mode):
    m = full_match()
    m["metadata"]["mode"] = mode
    assert not red(m)["eligible"]


def test_unavailable_and_small_roster_rejected():
    assert analyze_positions({"is_available": False}, geometry()) == []
    m = full_match()
    m["players"]["all_players"].append(dict(puuid="extra", team="red"))
    assert "not-standard-five-v-five" in red(m)["excluded"]


def test_geometry_cache_daily_atomic_last_good_and_restart(tmp_path):
    cache = GeometryCache(tmp_path / "maps.json")

    def fetch():
        return dict(data=geometry()["maps"])

    first = cache.refresh(fetch, now=100000)
    with patch("os.replace", wraps=__import__("os").replace) as replace:
        assert cache.refresh(lambda: pytest.fail("too early"), now=100001) == first
        assert not replace.called
        cache.refresh(lambda: {}, now=200000)
        assert replace.call_count == 1
    again = GeometryCache(cache.path)
    assert again.snapshot()["hash"] == first["hash"]
    again.refresh(lambda: pytest.fail("failure retried too soon"), now=200001)
    assert not list(tmp_path.glob(".formation-*"))


def test_geometry_initial_failure_is_daily_across_restart(tmp_path):
    cache = GeometryCache(tmp_path / "maps.json")
    cache.refresh(lambda: {}, now=100000)
    again = GeometryCache(cache.path)
    calls = []
    again.refresh(lambda: calls.append(1) or {}, now=100001)
    assert calls == []


def test_persistence_idempotency_versions_empty_and_raw_eviction(tmp_path):
    db = DatabaseManager(str(tmp_path / "db.sqlite"))
    g = geometry()
    assert record(db, "m", full_match(), g)
    assert not record(db, "m", full_match(), g)
    assert len(load(db, ["m", "m"])) == 2
    assert record(db, "m", full_match(), g, rules_version="new")
    assert len(load(db, ["m"])) == 2
    assert status(db, "m")["rules_version"] == "new"
    g = dict(g, hash="new-geometry")
    assert record(db, "m", full_match(), g)
    db.store_match("m", full_match())
    conn = db._get_connection()
    conn.execute("DELETE FROM henrik_matches")
    conn.commit()
    conn.close()
    assert len(load(db, ["m"])) == 2
    assert record(db, "empty", {"is_available": False}, g)
    assert status(db, "empty")["fact_count"] == 0
    assert not record(db, "empty", {"is_available": False}, g)


def test_unanalysed_means_no_analysis_under_current_rules_and_geometry(tmp_path):
    db = DatabaseManager(str(tmp_path / "db.sqlite"))
    g = geometry()
    record(db, "done", full_match(), g)
    record(db, "old-rules", full_match(), g, rules_version="formations-0")
    record(db, "empty", {"is_available": False}, g)
    ids = ["done", "old-rules", "empty", "never"]
    assert unanalysed(db, ids, g["hash"]) == {"old-rules", "never"}
    assert unanalysed(db, ids, "other-geometry") == set(ids)


def aggregate_fixture(games=5, rounds=12):
    rows = {1: [], 2: []}
    facts = []
    for g in range(games):
        for member in rows:
            rows[member].append(
                dict(
                    match_id=str(g),
                    puuid="red4" if member == 1 else "red1",
                    team="Red",
                    mode="competitive",
                    map="Bind",
                    rounds_played=rounds,
                )
            )
        for r in range(rounds):
            facts.append(
                dict(
                    red(),
                    match_id=str(g),
                    geometry_hash=geometry()["hash"],
                    round_index=r,
                    won=(r % 3 != 0),
                    isolated_puuid="red4" if r < 4 else None,
                    setup_label="4+1 possible lurk" if r < 4 else "5 grouped near A",
                )
            )
    return rows, facts


def test_aggregation_pooling_dedup_gates_and_lurk_baseline():
    rows, facts = aggregate_fixture()
    setup = setup_formations(rows, facts + facts, "competitive")
    assert setup["total"] == setup["classified"] == 60
    assert sorted(r["rounds"] for r in setup["rows"]) == [20, 40]
    assert sum(r["sufficient"] for r in setup["rows"]) == 1
    lurk = lurk_formations(rows, facts + facts, "competitive")["rows"]
    alice = next(r for r in lurk if r["member"] == 1)
    assert alice["rounds"] == 20 and alice["wins"] == 10 and alice["rate"] == 50
    assert alice["other"]["rounds"] == 40 and alice["attack_rounds"] == 60
    assert alice["sufficient"] and alice["interval"] == (50, 50)
    assert not next(r for r in lurk if r["member"] == 2)["sufficient"]


def test_coverage_missing_analysis_strict_team_join_and_stale_rules():
    rows, facts = aggregate_fixture()
    for member in rows:
        rows[member].append(
            dict(rows[member][0], match_id="missing", rounds_played=100)
        )
    result = setup_formations(rows, facts, "competitive")
    assert result["total"] == 160 and result["classified"] == 60
    assert not any(r["sufficient"] for r in result["rows"])
    assert result["exclusions"]["not-analysed"] == 100
    assert not setup_formations(
        rows, [dict(f, rules_version="old") for f in facts], "competitive"
    )["rows"]
    for r in rows[2]:
        r["team"] = None
    assert not setup_formations(rows, facts, "competitive")["rows"]


def test_opponents_alts_and_map_timing_strata():
    rows, facts = aggregate_fixture()
    rows[3] = [dict(r, puuid="blue0", team="blue") for r in rows[1]]
    rows[4] = [dict(r, puuid="blue1", team="blue") for r in rows[1]]
    blue = [dict(f, team="blue", isolated_puuid="blue0") for f in facts]
    result = setup_formations(rows, facts + blue, "competitive")
    assert result["classified"] == 120
    assert not setup_formations(rows, facts + blue, "competitive", all_present=True)[
        "rows"
    ]
    changed = [
        dict(f, within_15s=False, snapshot_ms=20000) if f["round_index"] > 5 else f
        for f in facts
    ]
    timed = setup_formations(rows, changed, "competitive")
    # Timing is summarised for the card, never a separate bucket.
    assert timed["within_15s"] == 30 and timed["classified"] == 60
    assert len(timed["rows"]) == len(setup_formations(rows, facts, "competitive")["rows"])


def test_shapes_are_map_independent():
    attack = dict(side="attack", cluster_sizes=[5], region_counts={"A": 5})
    assert shape_of(attack) == "All 5 together"
    assert shape_of(dict(attack, cluster_sizes=[4, 1], isolated_puuid="x")) == (
        "4 together + possible lurk")
    assert shape_of(dict(attack, cluster_sizes=[4, 1])) == "4 together + 1 apart"
    assert shape_of(dict(attack, cluster_sizes=[3, 2])) == "Split 3-2"
    assert shape_of(dict(attack, cluster_sizes=[2, 1, 1, 1])) == "Spread out"
    # Four defenders on one site is a stack even with the fifth nearby.
    defense = dict(side="defense", cluster_sizes=[5], region_counts={"B": 4, "Mid": 1})
    assert shape_of(defense) == "Stacked on one site"
    assert shape_of(dict(defense, region_counts={"Mid": 4, "B": 1})) == "All 5 together"
    assert site_split({"region_counts": {"B": 2, "A": 2, "Attacker Side": 1}}) == (
        "A 2 · B 2 · spawn 1")
    assert site_split({"region_counts": {"A": 5}}) == "all around A"


def test_rounds_pool_across_maps_and_map_filter_narrows():
    rows, facts = aggregate_fixture(games=6)
    for member in rows:
        for r in rows[member][3:]:
            r["map"] = "Ascent"
    facts = [dict(f, map="Ascent") if int(f["match_id"]) >= 3 else f for f in facts]
    pooled = setup_formations(rows, facts, "competitive")["rows"]
    lurk_row = next(r for r in pooled if r["label"] == "4 together + possible lurk")
    assert lurk_row["rounds"] == 24 and lurk_row["games"] == 6
    assert lurk_row["common_split"] == "A 4 · B 1"
    assert abs(sum(r["share"] for r in pooled) - 1) < 1e-9
    bind = setup_formations(rows, facts, "competitive", map_filter="bind")
    assert bind["total"] == 36
    assert {r["games"] for r in bind["rows"]} == {3}
    member = lurk_formations(rows, facts, "competitive", map_filter="ascent")["rows"][0]
    assert member["member"] == 1 and member["attack_rounds"] == 36
    assert member["share"] == 12 / 36 and member["delta"] == member["rate"] - (
        member["other"]["rate"])


def test_full_recording_calls_classifier_once_and_no_extra_henrik(tmp_path):
    db = DatabaseManager(str(tmp_path / "db.sqlite"))
    client = ValorantClient()
    with (
        patch("valorant_client.database_manager", db),
        patch("position_store.geometry_cache.snapshot", return_value=geometry()),
        patch("position_geometry.geometry_cache.schedule_refresh"),
        patch("position_store.analyze_positions", wraps=analyze_positions) as analyze,
        patch.object(client, "build_match_stats_row", return_value=None),
        patch.object(client, "_make_request") as request,
    ):
        client.record_match_stats_for_players(full_match(), ["red0", "red1"])
        client.record_match_stats_for_players(full_match(), ["red4"])
        assert analyze.call_count == 1
        assert not request.called
    assert len(load(db, ["m"])) == 2


def test_python39_and_compact_facts():
    f = red()
    assert len(json.dumps(f)) < 1500
    assert f["rules_version"] == RULES_VERSION


async def test_cached_backfill_is_bounded_idempotent_and_never_fetches(tmp_path):
    import position_store

    db = DatabaseManager(str(tmp_path / "db.sqlite"))
    for i in range(5):
        db.store_match(str(i), full_match())
    with patch("position_store.geometry_cache.snapshot", return_value=geometry()):
        position_store.schedule_cached_backfill(
            db, ["missing"] + [str(i) for i in range(5)]
        )
        await position_store._backfill_task
        assert sum(status(db, str(i)) is not None for i in range(5)) == 3
        position_store.schedule_cached_backfill(db, [str(i) for i in range(5)])
        await position_store._backfill_task
        assert sum(status(db, str(i)) is not None for i in range(5)) == 5
        with patch("position_store.analyze_positions") as analyze:
            position_store.schedule_cached_backfill(db, [str(i) for i in range(5)])
            await position_store._backfill_task
            assert not analyze.called


async def test_analysing_a_past_match_records_its_positions(tmp_path):
    from unittest.mock import AsyncMock

    db = DatabaseManager(str(tmp_path / "db.sqlite"))
    client = ValorantClient()
    with (
        patch("valorant_client.database_manager", db),
        patch("position_store.geometry_cache.snapshot", return_value=geometry()),
        patch.object(client, "fetch_match", AsyncMock(return_value=full_match())),
        patch.object(client, "build_match_stats_row", return_value=None),
    ):
        await client.analyse_match("m", ["red0"])
    assert len(load(db, ["m"])) == 2


def test_the_database_stays_usable_while_positions_are_worked_out(tmp_path):
    from threading import Thread

    db = DatabaseManager(str(tmp_path / "db.sqlite"))
    free = []

    def analyse(*args):
        def look():
            free.append(db._lock.acquire(timeout=1))
            if free[-1]:
                db._lock.release()
        other = Thread(target=look)
        other.start()
        other.join()
        return []

    with patch("position_store.analyze_positions", side_effect=analyse):
        assert record(db, "m", full_match(), geometry())
    assert free == [True]


def test_environmental_kill_and_later_revive_do_not_change_snapshot():
    m = full_match()
    original = red(m)
    k = kill_of(m)
    k["killer_puuid"] = None
    k["killer_team"] = None
    later = copy.deepcopy(k)
    later.update(kill_time_in_round=25000, victim_puuid="blue4")
    later["player_locations_on_kill"].append(
        dict(player_puuid="red0", player_team="red", location=dict(x=7000, y=0))
    )
    m["rounds"][0]["player_stats"][0]["kill_events"].append(later)
    actual = red(m)
    assert actual["eligible"] and actual["region_counts"] == original["region_counts"]
    assert actual["reconstructed_victim"] == "red0"


def test_repo_small_fixture_is_excluded():
    from tests.unit.test_advanced_match_stats import build_advanced_match

    facts = analyze_positions(build_advanced_match(), geometry())
    assert facts and not any(f["eligible"] for f in facts)


@pytest.mark.parametrize("time", [float("nan"), -1, True])
def test_invalid_plant_time_cannot_grant_preplant_eligibility(time):
    m = full_match()
    m["rounds"][0]["plant_events"]["plant_time_in_round"] = time
    assert "phase-unknown" in red(m)["excluded"]


def test_missing_authoritative_roster_is_not_reconstructed_from_events():
    m = full_match()
    m["players"] = None
    assert "not-standard-five-v-five" in red(m)["excluded"]


async def test_geometry_refresh_scheduling_is_nonblocking_and_single_flight(tmp_path):
    cache = GeometryCache(tmp_path / 'maps.json')
    with patch.object(cache, 'refresh', return_value=cache.snapshot()) as refresh:
        cache.schedule_refresh()
        task = cache._task
        cache.schedule_refresh()
        assert cache._task is task
        assert not refresh.called
        await task
        assert refresh.call_count == 1

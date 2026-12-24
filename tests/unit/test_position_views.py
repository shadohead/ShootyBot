"""Formation cards use saved facts, preserve state and render real PNGs."""

import re
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import discord
import pytest

import stack_chart
import stack_view
from position_insights import lurk_formations, setup_formations
from tests.drawings import chart_words
from trend_view import PlayerData
from tests.unit.test_positions import aggregate_fixture, geometry


async def build(view_key, facts=None, missing=(), **state):
    rows, default_facts = aggregate_fixture()
    for member in rows:
        for r in rows[member]:
            r["started_at"] = datetime.now(timezone.utc).isoformat()
    datas = {
        m: PlayerData(f"Player {m}", [{"puuid": f"red{m}"}], [f"red{m}"], rs, False)
        for m, rs in rows.items()
    }
    db = MagicMock()
    db.get_stack_members.return_value = [1, 2]
    with (
        patch("stack_view.database_manager", db),
        patch(
            "stack_view.load_player_data", AsyncMock(side_effect=lambda m, *a: datas[m])
        ),
        patch(
            "position_store.load",
            return_value=default_facts if facts is None else facts,
        ),
        patch("position_store.schedule_cached_backfill") as backfill,
        patch("position_store.unanalysed", return_value=set(missing)),
        patch.object(stack_view.valorant_client, "schedule_rich_backfill") as fetch,
        patch("position_geometry.geometry_cache.snapshot", return_value=geometry()),
    ):
        view, files = await stack_view.build_stack_message(
            stack_view.StackState(1, view_key, **state), None, MagicMock(), sync=False
        )
        assert backfill.call_count == 1
        build.fetched = [r["match_id"] for call in fetch.call_args_list for r in call.args[0]]
    return view, files


def texts(view):
    return "\n".join(
        c.content for c in view.walk_children() if isinstance(c, discord.ui.TextDisplay)
    )


@pytest.mark.parametrize("key", ["setups", "lurk"])
async def test_formation_card_builds_png_and_honest_scope(key):
    view, files = await build(key)
    assert len(files) == 1
    assert files[0].fp.getvalue().startswith(b"\x89PNG")
    text = texts(view)
    assert "All five teammates' positions" in text
    assert "Classified 60/60" in text
    assert "limited data" in text and "Association only" in text
    assert "best" not in text.lower()
    assert all(
        len(c.content) <= 4000
        for c in view.walk_children()
        if isinstance(c, discord.ui.TextDisplay)
    )


@pytest.mark.parametrize("key", ["setups", "lurk"])
async def test_formation_card_missing_data_and_filters(key):
    view, files = await build(key, facts=[])
    assert not files
    assert "no classified rounds" in texts(view)
    view, files = await build(key, map_key="ascent")
    assert not files
    assert "no classified rounds" in texts(view)


@pytest.mark.parametrize("key", ["setups", "lurk"])
async def test_unanalysed_shared_games_queue_full_match_backfill(key):
    view, _ = await build(key)
    assert build.fetched == [] and "Positions need full match analysis" not in texts(view)
    view, _ = await build(key, missing={"1", "3"})
    assert sorted(build.fetched) == ["1", "3"]
    assert "Positions need full match analysis: 2 of these games" in texts(view)


async def test_old_and_new_state_custom_ids_roundtrip():
    old = "shooty:stk:v:42:maps:90d:0:acs"
    pattern = stack_view.StackSelect.__discord_ui_compiled_template__
    assert stack_view.StackState.decode(pattern.fullmatch(old)).view == "maps"
    state = stack_view.StackState(
        42, "setups", side="defense", map_key="bind", presence="all"
    )
    for kind in stack_view._SELECTS:
        item = stack_view.StackSelect(state, kind)
        assert len(item.custom_id) <= 100
        decoded = stack_view.StackState.decode(
            type(item).__discord_ui_compiled_template__.fullmatch(item.custom_id)
        )
        assert decoded == state
    assert re.fullmatch(stack_view._STATE_RE, state.encode())


def test_renderers_png_empty_and_gate_counts(monkeypatch):
    rows, facts = aggregate_fixture()
    setups = setup_formations(rows, facts, "competitive")["rows"]
    lurk = lurk_formations(rows, facts, "competitive")["rows"]
    words = chart_words(monkeypatch, lambda: stack_chart.render_setups(setups))
    assert "Attack" in words and "limited" not in " ".join(words)
    words = chart_words(monkeypatch, lambda: stack_chart.render_lurk(lurk, {1: "Alice", 2: "Bob"}))
    assert {"as the lurk", "otherwise"} <= set(words)
    assert stack_chart.render_setups([]) is None
    assert stack_chart.render_lurk([], {}) is None


async def test_all_selected_present_does_not_drop_member_without_history():
    rows, facts = aggregate_fixture()
    for rs in rows.values():
        for r in rs:
            r["started_at"] = datetime.now(timezone.utc).isoformat()
    datas = {
        m: PlayerData(f"Player {m}", [{"puuid": "p"}], ["p"], rs, False)
        for m, rs in rows.items()
    }
    datas[3] = PlayerData("No history", [], [], [], False)
    db = MagicMock()
    db.get_stack_members.return_value = [1, 2, 3]
    with (
        patch("stack_view.database_manager", db),
        patch(
            "stack_view.load_player_data", AsyncMock(side_effect=lambda m, *a: datas[m])
        ),
        patch("position_store.load", return_value=facts),
        patch("position_store.schedule_cached_backfill"),
        patch("position_store.unanalysed", return_value=set()),
        patch("position_geometry.geometry_cache.snapshot", return_value=geometry()),
    ):
        view, files = await stack_view.build_stack_message(
            stack_view.StackState(1, "setups", presence="all"),
            None,
            MagicMock(),
            sync=False,
        )
    assert not files
    assert "no classified rounds" in texts(view)

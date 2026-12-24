"""The stats card, the comparison and the leaderboard over a real database:
what they count, say, ask Henrik for and do when he doesn't answer."""

import asyncio
import json
import re
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest

import player_view
import replay_store
import trend_view
from commands.menu_commands import MenuCommands
from config import VALORANT_WEAPONS
from database import DatabaseManager
from match_awards import accolades
from match_facts import Facts
from menu import Place
from player_card import Rank
from player_view import BoardSelect, GunSelect, PlayerButton
from round_replay import build
from tests import seasons
from tests.layouts import controls, shown
from tests.matches import FakeArt, game

ME, FRIEND, BOT, GONE = (700000000000000011, 700000000000000022, 700000000000000033,
                         700000000000000044)
NAMES = {ME: "Nova", FRIEND: "Kai", BOT: "Beep"}
CLIENT = SimpleNamespace(user=SimpleNamespace(id=99), get_user=lambda i: None)
GUILD = SimpleNamespace(id=1, members=[], get_member=lambda i: SimpleNamespace(
    id=i, display_name=NAMES[i], bot=i == BOT) if i in NAMES else None)
GOLD = dict(tier="Gold 2", rr=48, rr_change=19, peak="Platinum 1", elo=1348)


@pytest.fixture
def db(tmp_path, monkeypatch):
    """A database, a Valorant client that reaches nothing, and pictures that are
    drawn for real but also written down."""
    database = DatabaseManager(str(tmp_path / "player.db"))
    client = MagicMock()
    client._usable_puuid = lambda puuid: bool(puuid) and not puuid.startswith("manual_")
    client.get_all_linked_accounts.side_effect = database.accounts_of = lambda user: [
        dict(username=a["username"], tag="NA1", puuid=a["puuid"], primary=a["puuid"] != "alt")
        for a in database.get_linked_accounts(["alt", "mine", "friend", "bot", "gone", "manual_1"])
        if a["discord_id"] == user]
    client.sync_light_matches = AsyncMock(return_value=0)
    client.get_mmr = AsyncMock(return_value=GOLD)
    for module in (player_view, trend_view):
        monkeypatch.setattr(module, "database_manager", database)
        monkeypatch.setattr(module, "valorant_client", client)
    monkeypatch.setattr(player_view, "assets", FakeArt())
    monkeypatch.setattr(player_view.data_manager, "get_user",
                        lambda user: SimpleNamespace(total_sessions=12))
    database.client, database.drawn = client, []

    async def render(key, fn, *spec):
        hash(key)
        database.drawn.append((key, spec))
        return await asyncio.to_thread(fn, *spec)
    monkeypatch.setattr(player_view.chart_runtime, "render_cached", render)
    player_view._awards_of.cache_clear()
    return database


def play(db, count, user=ME, puuid="mine", first=0, seed=1, guns=None, **player):
    """``count`` games from number ``first`` on, a few a day."""
    start = (datetime.now(timezone.utc) - timedelta(days=80)).replace(microsecond=0)
    rows = seasons.season(count, seed, start=start, first=first, puuid=puuid, **player)
    seasons.store(db, user, rows, puuid, puuid.title())
    if guns:
        db.store_player_match_stats_bulk([(puuid, r["match_id"], dict(
            r, weapon_kills=guns, clutches_attempted={"1v2": 2}, clutches_won={"1v2": 1},
            extra={"analysis_version": player_view.trends.ANALYSIS_VERSION,
                   "analysis_valid": True, "plants": 1})) for r in rows])
    return rows


async def card(view="overview", user=ME, live=True):
    return await player_view.build_player(user, view, GUILD, CLIENT, live)


def picture(layout):
    """What a picture says to who can't see it."""
    found = [i for i in layout.walk_children() if isinstance(i, discord.ui.MediaGallery)]
    assert len(found) == 1
    return found[0].items[0].description


def safe(layout):
    """The whole payload, checked for what must never be in one."""
    text = json.dumps(layout.to_components())
    assert not re.search(r"\b(mine|alt|friend|manual_1)\b", text.replace("Mine", ""))
    assert "\u2014" not in text and "None" not in text
    return text


# ---------------------------------------------------------------------------
# One player
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("view", player_view.VIEWS)
async def test_each_view_is_a_picture_with_the_way_to_the_others(db, view):
    play(db, 45, guns={"Vandal": 9, "Ghost": 2})
    layout, files = await card(view)
    safe(layout)
    assert picture(layout).startswith("Nova, ") and len(files) == 1
    assert files[0].filename == player_view.PICTURE and len(files[0].fp.read()) > 20_000
    buttons = controls(layout)
    assert [k for k, c in buttons.items() if c.get("disabled")] == [f"shooty:player:{view}:{ME}"]
    assert len(buttons) == len(player_view.VIEWS)
    assert "tracker.gg/valorant/profile/riot/Mine%23NA1/overview" in shown(layout)


async def test_all_accounts_are_one_player(db):
    play(db, 30)
    play(db, 12, puuid="alt", first=30, seed=2)
    db.client.get_mmr.side_effect = lambda name, tag, puuid: {
        "mine": GOLD, "alt": dict(GOLD, tier="Iron 3", rr=7)}[puuid]
    layout, _ = await card()
    overview = db.drawn[0][1][0]
    assert overview.recent == 20 and overview.behind == 42
    # The primary account's rank is on the picture, the other one's under it.
    assert overview.rank == Rank("Gold 2", 48, 19, "Platinum 1")
    assert "Iron 3, 7 RR" in shown(layout) and "Gold 2" not in shown(layout)
    assert "Gold 2 48 RR" in picture(layout)


async def test_the_numbers_are_those_of_the_saved_games(db):
    rows = play(db, 50)
    layout, _ = await card()
    last = rows[-20:]
    kd = sum(r["kills"] for r in last) / sum(r["deaths"] for r in last)
    won = sum(r["won"] for r in last)
    assert f"K/D: {kd:.2f}, usually " in picture(layout)
    assert f"Win rate: {100 * won / 20:.0f}%, usually " in picture(layout)


async def test_what_is_worse_than_usual_is_said(db):
    play(db, 60)
    play(db, 20, first=60, seed=2, more_damage=-60)
    layout, _ = await card()
    assert re.search(r"Damage: \d+, usually \d+ \(to work on\)", picture(layout))


async def test_only_the_live_card_asks_henrik(db):
    play(db, 30, analysed=False)
    layout, _ = await card(live=False)
    db.client.sync_light_matches.assert_not_awaited()
    db.client.get_mmr.assert_not_awaited()
    db.client.schedule_rich_backfill.assert_not_called()
    assert db.drawn[0][1][0].rank is None and "analysed" not in shown(layout)
    layout, _ = await card()
    db.client.sync_light_matches.assert_awaited_once()
    assert len(db.client.schedule_rich_backfill.call_args[0][0]) == 20
    assert "20 of the last 20 games are still being analysed" in shown(layout)


async def test_without_henrik_there_is_still_a_card(db):
    play(db, 30)
    db.client.sync_light_matches.return_value = None
    db.client.get_mmr.return_value = None
    layout, files = await card()
    assert files and "newest games may be missing" in shown(layout)
    db.client.get_mmr.return_value = dict(GOLD, tier="Unrated", rr=None)
    await card()
    assert [spec[0].rank for _, spec in db.drawn] == [None, None]


async def test_words_when_the_picture_fails(db, monkeypatch):
    play(db, 30)
    monkeypatch.setattr(player_view.chart_runtime, "render_cached",
                        AsyncMock(side_effect=OSError("no font")))
    monkeypatch.setattr(player_view, "log_error", MagicMock())
    layout, files = await card()
    assert files == [] and "K/D: " in shown(layout) and controls(layout)


async def test_a_picture_without_its_art_is_not_kept(db, monkeypatch):
    play(db, 30)

    def slow(self, assets):
        import time
        time.sleep(.2)
    monkeypatch.setattr(player_view, "ART_SECONDS", .01)
    monkeypatch.setattr(player_view.Gallery, "fetch", slow)
    await card()
    monkeypatch.setattr(player_view, "ART_SECONDS", 5)
    await card()
    assert db.drawn[0][0] is None and db.drawn[1][0] is not None


async def test_a_new_game_or_name_is_a_new_picture(db, monkeypatch):
    play(db, 30)
    await card()
    await card()
    play(db, 1, first=30, seed=5)
    await card()
    monkeypatch.setitem(NAMES, ME, "Super\u2605Nova")
    await card()
    first, again, more, renamed = [key for key, _ in db.drawn]
    assert first == again and len({first, more, renamed}) == 3
    assert db.drawn[-1][1][0].name == "SuperNova"


async def test_nothing_to_show_says_what_to_do(db):
    layout, files = await card()
    assert not files and "hasn't linked" in shown(layout)
    assert list(controls(layout)) == ["shooty:link"]
    db.link_valorant_account(FRIEND, "Hand", "NA1", "manual_1")
    layout, _ = await card(user=FRIEND)
    assert "linked manually" in shown(layout) and not controls(layout)
    # Only a casual game on record.
    seasons.store(db, ME, [dict(seasons.season(1)[0], puuid="mine", mode="unrated")], "mine")
    layout, _ = await card()
    assert "no finished competitive games" in shown(layout) and not db.drawn


async def test_guns_need_a_game_looked_at_round_by_round(db):
    play(db, 6, analysed=False)
    layout, files = await card("arsenal")
    assert not files and "No guns to show for Nova yet" in shown(layout)
    assert len(controls(layout)) == len(player_view.VIEWS)


async def test_awards_are_those_of_the_match_cards(db):
    raw = game("rrbrrbrrrrbrrrrr")
    replay = build(raw)
    match = Facts(replay)
    given = accolades(match, "red", match.ranked("red"), match.agent.__getitem__)
    who, won = next((i, both) for i, both in given.items() if i is not None and len(both) == 2
                    and "support" not in {award.key for award in both})
    puuid = replay["players"][who][0]
    play(db, 3, puuid=puuid, guns={"Vandal": 5})
    db.client.get_all_linked_accounts.side_effect = lambda user: [
        dict(username="Red", tag="NA1", puuid=puuid, primary=True)]
    for match_id in ("m0", "m1"):
        replay_store.record(db, match_id, raw)
    await card("arsenal")
    assert db.drawn[0][1][-2] == [(award.title, 2, award.text) for award in won]
    # The third game has no replay yet, and is looked for again once it has.
    replay_store.record(db, "m2", raw)
    await card("arsenal")
    assert db.drawn[1][1][-2] == [(award.title, 3, award.text) for award in won]


# ---------------------------------------------------------------------------
# Two players
# ---------------------------------------------------------------------------

async def test_two_players_next_to_each_other(db):
    play(db, 60)
    play(db, 60, user=FRIEND, puuid="friend", seed=2, more_damage=60)
    layout, files = await player_view.build_compare((ME, FRIEND), GUILD, CLIENT)
    safe(layout)
    words = picture(layout)
    assert words.startswith("Nova against Kai. Kai leads ") and len(files) == 1
    assert re.search(r"Damage: \d+ against \d+", words)
    fighters, duels, shared = db.drawn[0][1][:3]
    assert [f.name for f in fighters] == ["Nova", "Kai"] and fighters[1].rank.tier == "Gold 2"
    assert next(d for d in duels if d.measure.key == "adr").winner == 1
    both = [(a, b) for a, b in zip(seasons.season(60, 1), seasons.season(60, 2))]
    assert sum(shared.record) == len(both)      # the same match ids, all on one team


async def test_who_has_nothing_to_compare_is_named(db):
    play(db, 30)
    layout, files = await player_view.build_compare((ME, FRIEND), GUILD, CLIENT)
    assert not files and "**Kai** hasn't linked" in shown(layout)


# ---------------------------------------------------------------------------
# The leaderboard
# ---------------------------------------------------------------------------

async def board(key="kda", live=True):
    return await player_view.build_board(key, GUILD, CLIENT, live)


async def test_the_board_ranks_the_people_of_this_server(db):
    play(db, 25, guns={"Vandal": 4})
    play(db, 9, puuid="alt", first=25)
    play(db, 25, user=FRIEND, puuid="friend", seed=2, guns={"Vandal": 7})
    play(db, 25, user=BOT, puuid="bot", seed=3)
    play(db, 25, user=GONE, puuid="gone", seed=4)
    layout, files = await board()
    safe(layout)
    entries = db.drawn[0][1][1]
    assert {e.name for e in entries} == {"Nova", "Kai"} and len(files) == 1
    assert entries[0].place.value >= entries[1].place.value
    assert [e.place.games for e in entries] == [20, 20]
    assert db.client.sync_light_matches.await_count == 3        # not the bot, nor who left
    assert list(controls(layout)) == ["shooty:leaderboard", "shooty:leaderboard:gun"]

    layout, _ = await board("Vandal", live=False)
    assert picture(layout) == "Vandal (kills a game)\n1. Kai: 7.0\n2. Nova: 2.2"    # 44 in 20 games on two accounts
    chosen = [o["value"] for c in controls(layout).values() for o in c["options"]
              if o.get("default")]
    assert chosen == ["Vandal"]
    layout, _ = await board("clutch", live=False)
    assert "1. Nova: 50%" in picture(layout) or "1. Kai: 50%" in picture(layout)


async def test_a_gun_nobody_used_has_no_ranking(db):
    play(db, 25, guns={"Vandal": 4})
    layout, files = await board("Ares")
    assert not files and "### Ares" in shown(layout) and "/shooty" in shown(layout)
    assert len(controls(layout)) == 2


async def test_one_account_that_fails_does_not_stop_the_board(db):
    play(db, 25)
    play(db, 25, user=FRIEND, puuid="friend", seed=2)
    db.client.sync_light_matches.side_effect = [OSError("down"), 0]
    _, files = await board()
    assert files and len(db.drawn[0][1][1]) == 2


@pytest.mark.parametrize("text, key", [
    ("kda", "kda"), ("Headshots", "hs"), (" first duels ", "duel"), ("vandal", "Vandal"),
    ("winrate", "win"), ("headshot", "hs"), ("multikill", "mk2"), ("acs", "acs"),
    ("kd", "kd"), ("K/D", "kd"), ("bfg", None), ("", None),
])
def test_what_somebody_wants_ranked(text, key):
    assert player_view.board_key(text) == key


def test_the_selects_fit_discord():
    for select in (BoardSelect("kda"), GunSelect("Vandal")):
        options = select.item.options
        assert len(options) <= 25 and sum(o.default for o in options) == 1
    assert len(set(VALORANT_WEAPONS)) == len(VALORANT_WEAPONS)


# ---------------------------------------------------------------------------
# Buttons and commands
# ---------------------------------------------------------------------------

def pressed(values=None, v2=True, user=ME, owner=ME):
    message = SimpleNamespace(id=5, flags=SimpleNamespace(components_v2=v2, ephemeral=False),
                              interaction_metadata=SimpleNamespace(user=SimpleNamespace(id=owner)))
    return SimpleNamespace(
        data={"values": values}, message=message, user=SimpleNamespace(id=user), guild=GUILD,
        client=CLIENT, response=SimpleNamespace(defer=AsyncMock()),
        followup=SimpleNamespace(send=AsyncMock()), edit_original_response=AsyncMock())


async def restored(cls, custom_id):
    match = cls.__discord_ui_compiled_template__.fullmatch(custom_id)
    return match and await cls.from_custom_id(None, None, match)


async def test_a_button_switches_the_view(db):
    play(db, 30, guns={"Vandal": 4})
    button = await restored(PlayerButton, f"shooty:player:places:{ME}")
    click = pressed()
    await button.callback(click)
    layout = click.edit_original_response.await_args.kwargs["view"]
    assert controls(layout)[f"shooty:player:places:{ME}"]["disabled"]
    # A view that no longer exists opens the first one.
    assert (await restored(PlayerButton, f"shooty:player:gone:{ME}")).shown == "overview"


async def test_someone_elses_card_is_answered_privately(db):
    play(db, 30)
    click = pressed(user=FRIEND)
    await (await restored(PlayerButton, f"shooty:player:places:{ME}")).callback(click)
    click.edit_original_response.assert_not_awaited()
    assert click.followup.send.await_args.kwargs["ephemeral"]


async def test_the_board_changes_for_everyone(db):
    play(db, 30, guns={"Vandal": 4})
    click = pressed(["Vandal"], user=FRIEND)
    await (await restored(GunSelect, "shooty:leaderboard:gun")).callback(click)
    assert picture(click.edit_original_response.await_args.kwargs["view"]).startswith("Vandal")


async def test_a_board_from_before_the_picture_answers_privately(db):
    play(db, 30)
    click = pressed(["headshot"], v2=False)
    await (await restored(BoardSelect, "shooty:leaderboard")).callback(click)
    click.edit_original_response.assert_not_awaited()
    sent = click.followup.send.await_args.kwargs
    assert sent["ephemeral"] and picture(sent["view"]).startswith("Headshots")
    assert not await restored(BoardSelect, "shooty:leaderboard:gun")


async def test_saved_games_are_shown_while_henrik_is_slow(db, monkeypatch):
    play(db, 30)
    monkeypatch.setattr(trend_view, "PATIENCE", .01)
    release, click = asyncio.Event(), pressed()

    async def slow(*_, **__):
        await release.wait()
        return GOLD
    db.client.get_mmr.side_effect = slow
    sent = click.followup.send.return_value = SimpleNamespace(id=6, edit=AsyncMock())
    running = asyncio.ensure_future(MenuCommands(CLIENT).open(click, Place("stats", ME)))
    while not click.followup.send.await_count:
        await asyncio.sleep(.01)
    first = click.followup.send.await_args.kwargs
    assert first["ephemeral"] and "Gold 2" not in picture(first["view"])
    sent.edit.assert_not_awaited()
    release.set()
    await running
    assert "Gold 2" in picture(sent.edit.await_args.kwargs["view"])


async def test_a_page_that_cannot_be_opened_says_so(db):
    db.client.get_all_linked_accounts.side_effect = RuntimeError("no database")
    click = pressed()
    await MenuCommands(CLIENT).open(click, Place("stats", ME))
    assert "Try again" in click.followup.send.await_args.args[0]
    assert click.followup.send.await_args.kwargs == {"ephemeral": True}

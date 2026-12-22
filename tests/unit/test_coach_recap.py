"""What the coach says on a recap: lines up and down, and goals as they end."""

import asyncio
import re
from datetime import timedelta
from unittest.mock import AsyncMock

import pytest

import coach
import coach_recap
import coach_store
from coach_recap import DID, Note, notes
from tests import seasons
from tests.unit.test_coach_view import CLIENT, FRIEND, ME, NOW, db, play, set_goal  # noqa: F401


@pytest.fixture(autouse=True)
def same_database(db, monkeypatch):                                           # noqa: F811
    monkeypatch.setattr(coach_recap, 'database_manager', db)
    monkeypatch.setattr(coach_recap, 'valorant_client', db.client)


def match(db, rows, match_id='big', user=ME, puuid='mine', **changes):        # noqa: F811
    """One more game after ``rows``."""
    at = (coach.started(rows[-1]) + timedelta(hours=5)).isoformat()
    row = dict(rows[-1], match_id=match_id, started_at=at, **changes)
    seasons.store(db, user, [row], puuid, puuid.title())
    return row


SHARP = dict(headshots=50, bodyshots=30, legshots=0)
BLUNT = dict(headshots=0, bodyshots=80, legshots=0)


async def test_up_and_down_are_both_said(db):                                 # noqa: F811
    mine, friend = play(db, 100), play(db, 40, user=FRIEND, puuid='friend', days_ago=90)
    match(db, mine, **SHARP, first_deaths=9)
    match(db, friend, user=FRIEND, puuid='friend', **BLUNT)
    found = await notes('big', ['mine', 'friend', 'stranger'], CLIENT)
    up, down = found['mine']
    assert up.mark == 'up' and re.fullmatch(r"62% headshots, usually \d\d%", up.text)
    assert down.mark == 'down' and down.text.startswith("To work on: first to die in ")
    assert [n.text[:26] for n in found['friend'] if n.mark == 'down'] == ["To work on: 0% headshots, "]
    assert set(found) == {'mine', 'friend'}
    assert await notes('unknown', ['mine'], CLIENT) == {} == await notes('big', [], CLIENT)


async def test_every_account_counts_and_unrated_does_not(db):                 # noqa: F811
    rows = play(db, 60)
    match(db, rows, puuid='other', **SHARP)
    assert set(await notes('big', ['other'], CLIENT)) == {'other'}
    match(db, rows, puuid='other', mode='unrated', **SHARP)
    assert await notes('big', ['other'], CLIENT) == {}


async def test_a_problem_with_one_player_costs_no_one_elses_line(db, monkeypatch):  # noqa: F811
    match(db, play(db, 60), **SHARP)
    match(db, play(db, 60, user=FRIEND, puuid='friend'), user=FRIEND, puuid='friend', **SHARP)
    real = coach.standouts
    monkeypatch.setattr(coach, 'standouts', lambda games, *rest: (
        real(games, *rest) if games[0]['puuid'] == 'friend' else 1 / 0))
    assert set(await notes('big', ['mine', 'friend'], CLIENT)) == {'friend'}


def goals(found, puuid='mine'):
    return [n for n in found.get(puuid, ()) if n.mark == 'goal']


async def test_a_goal_on_its_way(db):                                         # noqa: F811
    set_goal(db, 'hs', play(db, 120))
    play(db, 5, first=120, seed=3)
    note, = goals(await notes('m124', ['mine'], CLIENT))
    assert re.fullmatch(r"Headshot %: [\d.]+% so far, goal [\d.]+%", note.text)
    assert (note.aside, note.played, note.cheer) == ("5 of 20 games", .25, "")
    # How it stands today is no news about an earlier match.
    assert goals(await notes('m123', ['mine'], CLIENT)) == []
    assert goals(await notes('m100', ['mine'], CLIENT)) == []       # before it began
    db.client.sync_light_matches.assert_not_called()


async def test_a_goal_that_is_reached_is_settled_and_celebrated(db):          # noqa: F811
    set_goal(db, 'fdr', play(db, 120))
    play(db, 20, first=120, seed=5, first_deaths=0.05)
    note, = goals(await notes('m139', ['mine'], CLIENT))
    assert (note.aside, note.tone, note.played) == ("Goal reached", 'good', 1.0)
    assert re.fullmatch(r"about \d+ fewer first deaths in 20 games", note.cheer)
    assert coach_store.latest(db, ME).status == 'improved'
    # The same match in another server's channel says it too, the next match doesn't.
    assert goals(await notes('m139', ['mine'], CLIENT)) == [note]
    play(db, 1, first=140, seed=6)
    assert goals(await notes('m140', ['mine'], CLIENT)) == []


async def test_a_goal_that_ended_unseen_is_told_on_the_next_recap(db):        # noqa: F811
    set_goal(db, 'hs', play(db, 120))
    play(db, 23, first=120, seed=3)
    note, = goals(await notes('m142', ['mine'], CLIENT))
    assert coach_store.latest(db, ME).status != 'active' and "→" in note.text
    assert note.aside in {"Goal reached", *(name for name, *_ in coach_recap.VERDICTS.values())}


async def test_an_old_recap_settles_nothing(db):                              # noqa: F811
    set_goal(db, 'hs', play(db, 120))
    play(db, 23, first=120, seed=3)
    assert goals(await notes('m125', ['mine'], CLIENT)) == []
    assert coach_store.latest(db, ME).status == 'active'
    # Neither does one that nobody can ask for missing games.
    player = await asyncio.to_thread(coach_recap.saved_player, ME)
    found = await coach_recap.about({'x': (player, {('mine', 'm142')})})
    assert goals(found, 'x') == [] and coach_store.latest(db, ME).status == 'active'
    db.client.sync_light_matches.assert_not_called()


async def test_several_matches_are_judged_together(db):                       # noqa: F811
    """On all of a player's accounts, against what came before the first of them."""
    rows = play(db, 100)
    first = match(db, rows, 'one', **SHARP)
    second = match(db, [first], 'two', puuid='other', **dict(BLUNT, bodyshots=180))
    player = await asyncio.to_thread(coach_recap.saved_player, ME)

    async def said(*games):
        found = await coach_recap.about({'x': (player, set(games))})
        return [n.text for n in found.get('x', ()) if "headshots" in n.text]
    one, two = ('mine', 'one'), ('other', 'two')
    assert (await said(one))[0].startswith("62% headshots") and "To work on" in (await said(two))[0]
    together = coach.standouts([first, second], rows)
    assert all(c is None or c.stat != 'hs' for c in together) and await said(one, two) == []
    assert await coach_recap.about({'x': (player, {('mine', 'two')})}) == {}


@pytest.mark.parametrize('trouble', ['down', 'slow', 'broken'])
async def test_no_verdict_before_the_history_is_complete(db, monkeypatch, trouble):  # noqa: F811
    set_goal(db, 'hs', play(db, 120))
    play(db, 20, first=120, seed=3)
    if trouble == 'slow':
        async def sync(account, force):
            await asyncio.sleep(5)
        monkeypatch.setattr(coach_recap, 'REFRESH_SECONDS', .05)
        db.client.sync_light_matches = sync
    elif trouble == 'broken':
        monkeypatch.setattr(coach_recap, 'load_player', AsyncMock(side_effect=OSError('x')))
    else:
        db.client.sync_light_matches.return_value = None
    note, = goals(await notes('m139', ['mine'], CLIENT))
    assert note.aside == "20 of 20 games" and "so far" in note.text
    assert coach_store.latest(db, ME).status == 'active'


async def test_a_game_played_elsewhere_takes_its_place_first(db):             # noqa: F811
    """Nineteen known games and this one are not the block when one is missing."""
    set_goal(db, 'hs', play(db, 120))
    rows = play(db, 21, first=120, seed=3)
    with db._get_connection() as conn:
        conn.execute("DELETE FROM player_match_light WHERE match_id='m130'")
    conn.close()

    async def sync(account, force):
        seasons.store(db, ME, [rows[10]], 'mine')
        return 1
    db.client.sync_light_matches = AsyncMock(side_effect=sync)
    await notes('m140', ['mine'], CLIENT)
    goal = coach_store.latest(db, ME)
    block = coach.progress(goal.goal, coach.ranked_games(db.get_trend_rows(['mine'])), NOW)
    assert goal.result == block.value and block.games[-1]['match_id'] == 'm139'


@pytest.mark.parametrize('key', coach.REVIEW)
def test_every_stat_reads_like_something_a_player_did(key, monkeypatch):
    usual = coach.Comparison(key, 21.7, 0, 0, 0, 2.0, 100, None, 8.3, 2.0)
    monkeypatch.setattr(coach, 'standouts', lambda *_: (usual, usual))
    up, down = coach_recap._standouts([], [])
    assert up.text[0].isupper() or not up.text[0].isalpha()
    assert down.text == f"To work on: {up.text[0].lower()}{up.text[1:]}"
    assert ", usually " in up.text and "%%" not in up.text and set(DID) == set(coach.REVIEW)


def test_a_note_in_words():
    assert Note('down', "To work on: 9% headshots").words() == "▼ To work on: 9% headshots"
    assert Note('goal', "ADR: 120 so far", "3 of 20 games").words() == (
        "🎯 ADR: 120 so far (3 of 20 games)")

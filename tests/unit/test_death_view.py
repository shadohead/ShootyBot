"""Where a player keeps dying as a part of their private cards: in the review of a match
and on the page about their maps."""

import asyncio
import re
import time
from datetime import timedelta

import discord
import pytest

import coach
import coach_view
import death_view
import maps_view
import replay_store
from coach_view import WatchButton
from commands.menu_commands import MenuCommands
from death_spots import ENOUGH
from maps_view import MapSelect, build_maps
from menu import Place
from replay_view import ReplayState
from tests import deaths, seasons
from tests.layouts import controls, shown
from tests.unit.test_coach_view import (CLIENT, FRIEND, GUILD, ME, db, play,  # noqa: F401
                                        pressed, review)

MANY = 14                       # games on the map


@pytest.fixture
def played(db, monkeypatch):                                # noqa: F811
    """A database with games on a map that has a picture. ``db.drawn`` has what went into
    the pictures of cards."""
    deaths.stand_in(monkeypatch, db)
    monkeypatch.setattr(maps_view, 'database_manager', db)
    db.client.get_replay.side_effect = lambda match_id: replay_store.load(db, match_id)
    return db


def maps(chosen='', user=ME, **how):
    view, files = asyncio.run(build_maps(chosen, user, GUILD, CLIENT, **how))
    ids = controls(view)
    assert all(len(i) <= 100 and 'mine' not in i for i in ids)
    return view, files, ids


def watched(ids):
    return [i.split(':')[3:5] for i in ids if i.startswith('shooty:coach:watch')]


# --- The saved games -----------------------------------------------------------

def test_which_games_count(played):
    rows = deaths.play(played, ME, 4)
    other = [dict(rows[0], match_id='u', mode='unrated'), dict(rows[1], match_id='elsewhere', map='Bind'),
             dict(rows[2], match_id='unsaved')]
    seasons.store(played, ME, other, 'mine')
    for row in other[:2]:
        deaths.save(played, row['match_id'], row['started_at'], deaths.replay(9))
    deaths.play(played, FRIEND, 2, puuid='friend', first=4, name='Friend')
    assert replay_store.ranked_on(played, deaths.MAP) == [f'd{n}' for n in range(6)]
    assert replay_store.maps_of(played, ['mine']) == {deaths.MAP: 4, 'Bind': 1}
    assert replay_store.maps_of(played, ['mine', 'friend']) == {deaths.MAP: 6, 'Bind': 1}
    assert replay_store.maps_of(played, ['nobody']) == {}


def test_a_map_is_read_again_only_after_another_game(played, monkeypatch):
    deaths.play(played, ME, 3)
    loads = []
    load = replay_store.load
    monkeypatch.setattr(replay_store, 'load', lambda db, m: loads.append(m) or load(db, m))
    first = death_view.habits(deaths.MAP, ['mine'])
    assert death_view.habits(deaths.MAP, ['mine']).battles is first.battles and len(loads) == 3
    deaths.play(played, ME, 1, first=3)
    assert len(death_view.habits(deaths.MAP, ['mine']).found.matches) == 4


def test_no_picture_of_a_map_is_not_remembered(played, monkeypatch):
    deaths.play(played, ME, 3)
    monkeypatch.setattr(death_view, 'assets', deaths.Assets(maps=False))
    assert death_view.habits(deaths.MAP, ['mine']) is None
    monkeypatch.setattr(death_view, 'assets', deaths.Assets())
    assert death_view.habits('Elsewhere', ['mine']) is None     # nobody named its places
    assert death_view.habits(deaths.MAP, ['mine']) is not None


def test_another_account_is_the_same_person(played):
    deaths.play(played, ME, 7, deaths=2)
    deaths.play(played, ME, 7, puuid='alt', first=7, name='Alt', deaths=2)
    assert not death_view.habits(deaths.MAP, ['mine']).any
    both = death_view.habits(deaths.MAP, ['mine', 'alt'])
    assert len(both.found.matches) == MANY and both.found.habit.name == 'A Corner'


# --- Rounds to watch -----------------------------------------------------------

def test_the_newest_deaths_come_first_after_those_of_the_match(played):
    deaths.play(played, ME, MANY, deaths=2)
    habits = death_view.habits(deaths.MAP, ['mine'])
    order = [(f.match, f.round) for f in death_view.rounds(habits, 'd5', 4)]
    assert {m for m, _ in order[:2]} == {'d5'} and {m for m, _ in order[2:]} == {'d13'}
    assert len(set(order)) == 4                             # never one round twice
    without = death_view.rounds(habits, 'd5', 4, {order[0]})
    assert order[0] not in [(f.match, f.round) for f in without] and without[0].match == 'd5'


def test_what_is_said_next_to_a_round(played):
    rows = deaths.play(played, ME, MANY, deaths=2)
    habits = death_view.habits(deaths.MAP, ['mine'])
    death = death_view.rounds(habits, 'd5', 1)[0]
    started = {r['match_id']: coach.started(r) for r in rows}
    here, there = (death_view.about(habits, death, started, m) for m in ('d5', 'd6'))
    assert re.match(rf'🔍 \*\*Round {death.round}, 0:\d\d\*\*, (won|lost)\nVandal from A Site, alone\.$', here)
    assert re.match(r'🔍 \*\*[A-Z][a-z]{2} \d{1,2}, round ', there)
    assert death_view.about(habits, death, {}, 'd6').startswith('🔍 **Round ')      # day unknown


# --- In the review of a match ----------------------------------------------------

def seasoned(db, **how):                                    # noqa: F811
    """Games on this map after enough others for a review to compare with."""
    play(db, 60)
    return deaths.play(db, ME, MANY, **how)


def pictures(view):
    return [item.media.url for part in view.walk_children()
            if isinstance(part, discord.ui.MediaGallery) for item in part.items]


def test_a_review_leads_to_where_the_player_keeps_dying(played):
    seasoned(played, deaths=2)
    view = review('d13')
    text, ids = shown(view), controls(view)
    again = sum(f.match == 'd13' for f in death_view.habits(deaths.MAP, ['mine']).found.habit.deaths)
    assert again >= 2 and "**Keeps dying in A Corner.** " + {2: "Twice more"}.get(
        again, f"{again} more times") + " this game." in text
    assert "Who could be close enough to trade there?" in text
    # The rounds of the habit come after the ones that stood out, and no round is there twice.
    rounds = watched(ids)
    assert rounds[-coach_view.DEATHS:] != rounds and len({*map(tuple, rounds)}) == len(rounds)
    assert pictures(view) == ['attachment://coach.png', 'attachment://deaths.jpg']
    assert len(ids) <= 25 and sum(1 for _ in view.walk_children()) <= 40


def test_a_game_without_the_habit_offers_the_rounds_before_it(played):
    seasoned(played, deaths=2)
    deaths.play(played, ME, 1, first=MANY)
    text, ids = (part(review('d14')) for part in (shown, controls))
    assert re.search(r"Keeps dying in A Corner.\*\* (Not once|Once more) this game\.", text)
    assert 'd13' in {m for m, _ in watched(ids)}


@pytest.mark.parametrize('how', [dict(), dict(kills=2)])
def test_a_review_says_nothing_without_a_habit(played, how):
    seasoned(played, **how)
    assert death_view.habits(deaths.MAP, ['mine']).found.habit is None
    view = review('d13')
    assert "Keeps dying" not in shown(view) and pictures(view) == ['attachment://coach.png']


def test_a_review_of_an_unranked_game_or_one_that_was_not_looked_at_is_without(played):
    rows = seasoned(played, deaths=2)
    late = coach.started(rows[-1]) + timedelta(hours=2)
    seasons.store(played, ME, [
        dict(rows[-1], match_id='u', mode='unrated', started_at=late.isoformat()),
        dict(rows[-1], match_id='unsaved', started_at=late.isoformat())], 'mine')
    for match_id in ('u', 'unsaved'):
        assert "Keeps dying" not in shown(review(match_id))


@pytest.mark.parametrize('broken', ['habits', 'picture'])
def test_a_review_comes_without_what_fails(played, monkeypatch, broken):
    seasoned(played, deaths=2)

    def fail(*_):
        raise RuntimeError('no luck')
    monkeypatch.setattr(death_view, broken, fail)
    view = review('d13')
    assert "Keeps dying" not in shown(view) and pictures(view) == ['attachment://coach.png']


def test_a_review_does_not_wait_for_long(played, monkeypatch):
    seasoned(played, deaths=2)
    monkeypatch.setattr(coach_view, 'DEATHS_SECONDS', .05)
    monkeypatch.setattr(death_view, 'habits', lambda *_: time.sleep(.3))
    assert "Keeps dying" not in shown(review('d13'))


def test_a_video_goes_under_the_round_of_its_own_match():
    """Two matches can have a round with the same number."""
    view = coach_view._card(coach_view.watch_section('one', 3, 'One'),
                            coach_view.watch_section('two', 3, 'Two'))
    video = discord.ui.TextDisplay('the video', id=coach_view.PLAYING)
    coach_view._put_round(view, ReplayState('two', 3), video, hide=True)
    assert shown(view).split('\n') == ['One', 'Two', 'the video']
    assert list(controls(view)) == ['shooty:coach:watch:one:3', 'shooty:coach:hide:two:3']
    coach_view._put_round(view, ReplayState('one', 3), video, hide=True)
    assert shown(view).split('\n') == ['One', 'the video', 'Two']
    coach_view._put_round(view, ReplayState('one', 3))
    assert shown(view).split('\n') == ['One', 'Two'] and 'hide' not in str(list(controls(view)))


# --- The page about their maps ---------------------------------------------------

def test_the_page_starts_where_something_stands_out(played):
    play(played, 60)                                        # more games, and none of them saved
    deaths.play(played, ME, MANY, deaths=2)
    view, files, ids = maps()
    assert "🗺️ Nova on Testmap" in shown(view) and [f.filename for f in files] == ['deaths.jpg']
    assert view.place == Place('maps', state=deaths.MAP) and len(watched(ids)) == maps_view.ROUNDS
    option, = ids['shooty:maps:pick']['options']
    assert (option['label'], option['description'], option['default']) == (deaths.MAP, "14 games", True)


def test_a_page_without_anything_says_so(played):
    deaths.play(played, ME, ENOUGH - 1, deaths=3)
    view, files, ids = maps()
    assert f"{ENOUGH - 1} ranked games so far." in shown(view) and not files
    assert view.place == Place('maps') and 'shooty:maps:pick' in ids   # nothing to post
    deaths.play(played, FRIEND, MANY, puuid='friend', first=100, name='Friend')
    view, files, _ = maps(user=FRIEND)
    assert "Nothing stands out in 14 games" in shown(view) and not files


def test_a_page_without_the_picture_of_the_map_does_not_claim_anything(played, monkeypatch):
    deaths.play(played, ME, MANY, deaths=2)
    monkeypatch.setattr(death_view, 'assets', deaths.Assets(maps=False))
    text = shown(maps()[0])
    assert "no picture of this map yet" in text and "Nothing stands out" not in text


def test_a_page_before_any_game(played):
    assert "linked" in shown(maps()[0])
    play(played, 12)
    view, files, ids = maps()
    assert "No ranked games yet" in shown(view) and not files and not ids


def test_a_map_can_be_chosen(played):
    rows = deaths.play(played, ME, MANY, deaths=2)
    one = dict(rows[0], match_id='elsewhere', map='Bind')
    seasons.store(played, ME, [one], 'mine')
    deaths.save(played, 'elsewhere', one['started_at'], deaths.replay(99))
    view, _, ids = maps('Bind')
    assert "Nova on Bind" in shown(view) and "1 ranked game so far" in shown(view)
    assert [o['label'] for o in ids['shooty:maps:pick']['options']] == [deaths.MAP, 'Bind']
    assert "Nova on Testmap" in shown(maps('No longer there')[0])


async def test_choosing_a_map_turns_the_page(played):
    deaths.play(played, ME, MANY, deaths=2)
    press = pressed(values=[deaths.MAP])
    await MapSelect().callback(press)
    view = press.edit_original_response.await_args.kwargs['view']
    assert view.place == Place('maps', state=deaths.MAP)


def test_a_posted_page_is_only_to_look_at(played):
    deaths.play(played, ME, MANY, deaths=2)
    view, files, ids = maps(deaths.MAP, posted=True)
    assert files and not watched(ids) and 'shooty:maps:pick' not in ids and len(ids) == 1
    build, key = MenuCommands(CLIENT).page(Place('maps', ME, deaths.MAP), pressed(), posted=True)
    assert key is None and controls(asyncio.run(build())[0]).keys() == ids.keys()


def test_every_button_is_found_again_after_a_restart():
    for item in (MapSelect(), WatchButton('0a1b2c3d-0a1b-4c2d-8e3f-0a1b2c3d4e5f', 24)):
        known = [t for t in (*maps_view.DYNAMIC_ITEMS, *coach_view.DYNAMIC_ITEMS)
                 if t.__discord_ui_compiled_template__.fullmatch(item.custom_id)]
        assert known == [type(item)] and len(item.custom_id) <= 100

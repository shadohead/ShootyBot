"""The coaching cards over a real database: goals kept, verdicts given, and nobody
changing what is someone else's."""

import asyncio
import io
import json
import random
import re
import sqlite3
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest

import coach
import coach_chart
import coach_store
import coach_view
import replay_posts
import replay_view
import trend_view
from coach_view import CoachButton, GoalSelect, ReviewButton, WatchButton
from commands.menu_commands import MenuCommands
from database import DatabaseManager
from games_view import GAMES, GameSelect, build_game
from menu import Place
from round_replay import build
from tests import seasons
from tests.drawings import chart_words
from tests.layouts import controls, shown
from tests.replays import raw_match

ME, FRIEND = 700000000000000011, 700000000000000022
NOW = datetime.now(timezone.utc)
CLIENT = SimpleNamespace(user=SimpleNamespace(id=99), get_user=lambda i: None)
MENU = MenuCommands(CLIENT)
CLIENT.get_cog = {'MenuCommands': MENU}.get
GUILD = SimpleNamespace(id=1, members=[], get_member=lambda i: SimpleNamespace(
    id=i, display_name={ME: 'Nova', FRIEND: 'Kai'}.get(i, 'Someone'), bot=False))


@pytest.fixture
def db(tmp_path, monkeypatch):
    """A database, a Valorant client that reaches nothing, and pictures that are
    only written down."""
    database = DatabaseManager(str(tmp_path / 'coach.db'))
    client = MagicMock()
    client._usable_puuid = bool
    client.get_all_linked_accounts.side_effect = lambda user: [
        dict(username=a['username'], tag='NA1', puuid=a['puuid'])
        for a in database.get_linked_accounts(['mine', 'other', 'friend']) if a['discord_id'] == user]
    client.sync_light_matches = AsyncMock(return_value=0)
    client.get_replay = AsyncMock(return_value=None)
    for module in (coach_view, trend_view, replay_view):
        monkeypatch.setattr(module, 'database_manager', database)
        monkeypatch.setattr(module, 'valorant_client', client)
    monkeypatch.setattr(replay_posts, 'database_manager', database)
    monkeypatch.setattr(coach_view.assets, 'agent_role', seasons.role_of)
    database.client, database.drawn = client, []

    async def render(key, fn, *spec):
        hash(key)
        database.drawn.append(spec)
        return io.BytesIO(b'png')
    monkeypatch.setattr(coach_view.chart_runtime, 'render_cached', render)
    return database


def play(db, count, first=0, seed=1, days_ago=60, user=ME, puuid='mine', **player):
    """Games number ``first`` onwards of a history that began ``days_ago``."""
    start = (NOW - timedelta(days=days_ago)).replace(microsecond=0)
    rows = seasons.season(count, seed, start=start, first=first, **player)
    seasons.store(db, user, rows, puuid, puuid.title())
    return rows


def set_goal(db, stat, rows, block=20):
    """A goal set right after ``rows``."""
    at = coach.started(rows[-1]) + timedelta(minutes=30)
    coach_store.start(db, ME, coach.Goal(stat, at, coach.baseline(stat, rows), block))
    return coach_store.latest(db, ME)


def goal_card(**how):
    return asyncio.run(coach_view.build_goal(ME, GUILD, CLIENT, **how))[0]


def review(match_id, user=ME):
    return asyncio.run(coach_view.build_review(match_id, user, GUILD, CLIENT))[0]


def labels(view):
    return [c.get('label') for c in controls(view).values() if c['type'] == 2]


def pressed(user=ME, **data):
    message = SimpleNamespace(id=5, flags=SimpleNamespace(ephemeral=True),
                              interaction_metadata=None)
    return SimpleNamespace(
        user=SimpleNamespace(id=user, display_name='Nova'), guild=GUILD, client=CLIENT,
        message=message, data=data, response=AsyncMock(), followup=AsyncMock(),
        edit_original_response=AsyncMock())


# --- Goals in the database ---------------------------------------------------

def a_goal(stat='hs', at=NOW):
    return coach.Goal(stat, at, coach.Usual(20.123456789, 31.7, 1234, 100))


def test_a_goal_comes_back_as_it_was_saved(db):
    coach_store.start(db, ME, a_goal())
    saved = coach_store.latest(db, ME)
    assert saved.goal == a_goal() and saved.status == 'active'
    assert coach_store.latest(db, FRIEND) is None


def test_there_is_one_active_goal(db):
    coach_store.start(db, ME, a_goal('hs'))
    coach_store.start(db, FRIEND, a_goal('adr'))
    coach_store.start(db, ME, a_goal('fdr'))
    assert coach_store.latest(db, ME).goal.stat == 'fdr'
    assert coach_store.latest(db, FRIEND).goal.stat == 'adr'
    assert coach_store.finished(db, ME, 9) == []            # a dropped goal is no verdict
    with pytest.raises(sqlite3.IntegrityError):
        coach_store._query(db, "UPDATE player_goals SET status='active'")


def test_a_verdict_is_stored_once(db):
    coach_store.start(db, ME, a_goal())
    saved = coach_store.latest(db, ME)
    coach_store.close(db, saved, 'flat', 20.5, 1.0)
    coach_store.close(db, saved, 'improved', 30.0, 9.0)
    closed = coach_store.latest(db, ME)
    assert (closed.status, closed.result, closed.saved) == ('flat', 20.5, 1.0)
    assert closed.closed_at.tzinfo


def test_only_the_latest_goal_that_was_not_reached_gets_more_games(db):
    coach_store.start(db, ME, a_goal())
    first = coach_store.latest(db, ME)
    assert not coach_store.extend(db, ME, first.id)         # still running
    coach_store.close(db, first, 'better', 21.0, 1.0)
    assert not coach_store.extend(db, FRIEND, first.id)
    assert coach_store.extend(db, ME, first.id)
    again = coach_store.latest(db, ME)
    assert (again.status, again.goal.block_games, again.result) == ('active', 40, None)
    # A verdict worked out for twenty games can't end the forty.
    coach_store.close(db, first, 'better', 21.0, 1.0)
    assert coach_store.latest(db, ME).status == 'active'
    coach_store.close(db, again, 'flat', 20.0, 0.0)
    assert not coach_store.extend(db, ME, first.id)
    coach_store.start(db, ME, a_goal('adr'))
    coach_store.close(db, coach_store.latest(db, ME), 'improved', 150.0, 90.0)
    assert not coach_store.extend(db, ME, coach_store.latest(db, ME).id)


def test_company_is_counted_per_person_and_team(db):
    mine = play(db, 3)
    seasons.store(db, FRIEND, [dict(mine[0]), dict(mine[1], team='blue', won=1 - mine[1]['won'])],
                  'friend', 'Kai')
    seasons.store(db, FRIEND, [dict(mine[0])], 'other', 'Kai2')
    assert coach_store.teammates(db, ME, mine) == {'m0': 1, 'm1': 0, 'm2': 0}


# --- The goal card -----------------------------------------------------------

def test_someone_new_can_start_with_what_needs_no_analysis(db):
    play(db, 60, analysed=False)
    view = goal_card()
    assert "Nova, pick a goal" in shown(view)
    (title, rows), = db.drawn
    assert [r.label for r in rows if r.recent is None] == ['First death %', '2+ kill rounds %']
    options = controls(view)[f'shooty:coach:goal:{ME}']['options']
    assert {o['value'] for o in options} == {'hs', 'adr', 'apr'}
    goal_card(start='fdr')
    assert coach_store.latest(db, ME) is None
    view = goal_card(start='hs')
    assert coach_store.latest(db, ME).goal.stat == 'hs'
    assert "Next game:" in shown(view) and db.drawn[-1][0].tag == "0 of 20 games"


def test_forty_games_come_first(db):
    play(db, 30)
    assert "That's 10 more" in shown(goal_card(start='hs'))
    assert coach_store.latest(db, ME) is None and db.drawn == []


@pytest.mark.parametrize('failed', [False, True])
def test_no_account_and_no_history(db, failed):
    for view in (goal_card(), review('m1')):
        assert "hasn't linked" in shown(view) and list(controls(view)) == ['shooty:link']
    db.link_valorant_account(ME, 'Mine', 'NA1', 'mine')
    db.client.sync_light_matches.return_value = None if failed else 0
    assert ("Couldn't reach" if failed else "No match history") in shown(goal_card())


def test_a_goal_reached(db):
    before = play(db, 120)
    goal = set_goal(db, 'fdr', before)
    play(db, 20, first=120, seed=5, first_deaths=0.05)
    view = goal_card()
    saved = coach_store.latest(db, ME)
    assert (saved.id, saved.status) == (goal.id, 'improved')
    assert re.search(r"about \d+ fewer first deaths in 20 games", shown(view))
    assert 'New goal' in labels(view) and '20 more games' not in labels(view)
    chart, = db.drawn[-1]
    assert (chart.tag, chart.tone, len(chart.games)) == ("Improved", 'good', 20)
    assert not chart.higher_is_better and chart.improved < chart.usual < chart.slipped
    # The review of the game that settled it is the place where they hear it.
    assert "Goal reached!" in shown(review('m139'))
    assert "Goal reached!" not in shown(review('m138'))


def test_a_verdict_stays_what_it_was(db):
    before = play(db, 120)
    set_goal(db, 'hs', before)
    play(db, 20, first=120, seed=3)
    goal_card()
    told = coach_store.latest(db, ME)
    assert told.status != 'active'
    play(db, 20, first=120, seed=3, headshots=0.6)          # as if everything were analysed anew
    play(db, 30, first=140, seed=8, headshots=0.6)
    goal_card()
    assert coach_store.latest(db, ME) == told


def test_no_verdict_while_the_history_may_be_incomplete(db):
    set_goal(db, 'hs', play(db, 120))
    play(db, 20, first=120, seed=3)
    db.client.sync_light_matches.return_value = None
    assert "the verdict waits" in shown(goal_card())
    assert coach_store.latest(db, ME).status == 'active'
    db.client.sync_light_matches.return_value = 0
    assert "the verdict waits" not in shown(goal_card())
    assert coach_store.latest(db, ME).status != 'active'


def test_no_verdict_while_a_game_is_being_analysed(db):
    set_goal(db, 'fdr', play(db, 120, days_ago=43))
    play(db, 19, first=120, seed=3, days_ago=43)
    waiting = play(db, 1, first=139, seed=4, days_ago=48, analysed=False)
    assert NOW - coach.started(waiting[0]) < coach.GIVE_UP
    assert "1 more game being analysed" in shown(goal_card())
    assert coach_store.latest(db, ME).status == 'active'
    asked, = db.client.schedule_rich_backfill.call_args.args
    assert [r['match_id'] for r in asked] == ['m139']


def test_games_on_a_second_account_count(db):
    set_goal(db, 'hs', play(db, 120))
    play(db, 10, first=120, seed=3)
    play(db, 10, first=130, seed=4, puuid='other')
    goal_card()
    assert coach_store.latest(db, ME).status != 'active'
    assert len(db.drawn[-1][0].games) == 20


def test_twenty_more_games(db):
    set_goal(db, 'hs', play(db, 120))
    play(db, 20, first=120, seed=3)
    view = goal_card()
    goal = coach_store.latest(db, ME)
    assert goal.status in ('flat', 'better', 'slipped')
    assert f'shooty:coach:go:extend:{ME}:{goal.id}' in controls(view)
    view = goal_card(extend=goal.id)
    assert db.drawn[-1][0].tag == "20 of 40 games" and 'Change goal' in labels(view)
    play(db, 20, first=140, seed=6)
    assert '20 more games' not in labels(goal_card())
    assert coach_store.latest(db, ME).status != 'active'


def test_changing_a_goal_is_asked_about_first(db):
    first = set_goal(db, 'hs', play(db, 120))
    play(db, 5, first=120)
    text = shown(goal_card(pick=True))
    assert "ends headshot % without an answer, 5 games in" in text
    # From a review's button it isn't started right away...
    view = goal_card(start='adr', ask=True)
    assert "change the goal?" in shown(view) and coach_store.latest(db, ME) == first
    # ...and the goal you have can't be picked again by accident.
    assert 'hs' not in {o['value'] for o in controls(view)[f'shooty:coach:goal:{ME}']['options']}
    goal_card(start='hs')
    assert coach_store.latest(db, ME) == first
    goal_card(start='adr')
    assert coach_store.latest(db, ME).goal.stat == 'adr'


def test_a_goal_starts_from_now(db):
    rows = play(db, 120)
    goal_card(start='adr')
    goal = coach_store.latest(db, ME).goal
    assert goal.baseline == coach.baseline('adr', rows)
    assert abs(goal.started_at - datetime.now(timezone.utc)) < timedelta(minutes=1)


def test_past_goals_are_listed(db):
    rows = play(db, 120)
    for stat, verdict in (('hs', 'improved'), ('adr', 'flat')):
        coach_store.close(db, set_goal(db, stat, rows), verdict, 25.0, 3.0)
    set_goal(db, 'apr', rows)
    text = shown(goal_card())
    assert text.index("ADR") < text.index("Headshot %") and "no clear change" in text


def test_a_player_who_has_been_away(db):
    set_goal(db, 'hs', play(db, 120, days_ago=100))
    assert "so the goal waits" in shown(goal_card())


def test_team_deathmatch_is_shown_as_practice_only(db):
    rows = play(db, 120)
    set_goal(db, 'hs', rows)
    warm_up = [dict(r, mode='teamdeathmatch', match_id=f't{i}', headshots=50, bodyshots=50,
                    legshots=0, rounds_played=None)
               for i, r in enumerate(seasons.season(3, start=NOW - timedelta(days=5)))]
    seasons.store(db, ME, warm_up, 'mine')
    assert "50.0% in 3 Team Deathmatches" in shown(goal_card())
    assert db.drawn[-1][0].games == ()


@pytest.mark.parametrize('verdict, block', [
    (v, b) for v in ('improved', 'better', 'flat', 'slipped') for b in (20, 40)])
@pytest.mark.parametrize('stat', coach.GOALS)
def test_every_verdict_has_words(verdict, block, stat):
    goal = a_goal(stat)._replace(block_games=block)
    text = coach_view._verdict_text(
        coach_store.SavedGoal(1, goal, verdict, 24.0, 17.6, NOW), 'duelist')
    assert text.startswith("**") and "playing more duelists" in text
    assert not re.search(r"\u2014|\bNone\b|  ", text)
    assert ("wenty more" in text) <= (block == 20)
    assert stat in coach_view.CUES


def test_praise_counts_things_that_happened():
    assert coach_view.praise('fdr', 17.6, 20) == "about 18 fewer first deaths in 20 games"
    assert coach_view.praise('hs', 1.2, 20) == "about 1 more headshot in 20 games"
    assert coach_view.praise('adr', 5_200, 20) == "about 260 more damage a game"


# --- The review --------------------------------------------------------------

def test_a_review_shows_form_and_what_stood_out(db):
    rows = play(db, 100)
    great = dict(rows[-1], match_id='m100', headshots=40, bodyshots=30, legshots=0, first_deaths=10,
                 started_at=(coach.started(rows[-1]) + timedelta(hours=9)).isoformat())
    seasons.store(db, ME, [great], 'mine')
    view = review('m100')
    form, tracks, strip = db.drawn[-1]
    assert form.score.isdigit() and form.caption.endswith("of the last 100 games")
    assert len(form.recent) == 8 and form.current == 7
    assert [(t.tag, t.label) for t in tracks] == [
        ("Went well", "Headshot %"), ("Work on this", "First death %")]
    assert strip is None and "Work on first death %" in labels(view)
    assert f'shooty:coach:go:work:{ME}:fdr' in controls(view)


def test_a_review_has_a_line_about_unused_abilities(db, monkeypatch):
    play(db, 30)
    asked = MagicMock(return_value="-# **Omen's abilities:** 1.3 used a round")
    monkeypatch.setattr(coach_view.ability_use, 'line', asked)
    view = review('m29')
    assert "**Omen's abilities:** 1.3 used" in shown(view)
    (puuids, games, game), _ = asked.call_args
    assert (puuids, len(games), game['match_id']) == (['mine'], 30, 'm29')
    asked.side_effect = OSError('disk')                 # and does without it
    assert "abilities" not in shown(review('m29')) and len(db.drawn) == 2


def test_a_review_says_how_far_off_form_is(db):
    play(db, 200, analysed=False)
    play(db, 30, first=200, seed=2)
    db.get_analysis_progress = lambda puuids: SimpleNamespace(analysed=30, waiting=0)
    review('m229')
    form, *_ = db.drawn[-1]
    assert (form.score, form.analysed, form.needed) == (None, 29, 60)
    assert form.caption == "First score comes in 31 analysed games"
    db.get_analysis_progress = lambda puuids: SimpleNamespace(analysed=30, waiting=40)
    review('m229')
    assert "Older games are being analysed" in db.drawn[-1][0].caption


def test_a_review_before_the_analysis_is_done(db):
    play(db, 100)
    play(db, 1, first=100, analysed=False)
    review('m100')
    form, tracks, _ = db.drawn[-1]
    assert form.score == "-" and form.current is None and len(form.recent) == 8
    assert not {t.label for t in tracks} & {"First death %", "KAST", "Survival %"}
    asked, = db.client.schedule_rich_backfill.call_args.args
    assert [r['match_id'] for r in asked] == ['m100']


def test_a_review_carries_the_goal(db):
    rows = play(db, 120)
    set_goal(db, 'hs', rows)
    play(db, 4, first=120, seed=2)
    review('m122')
    strip = db.drawn[-1][2]
    assert (strip.label, len(strip.marks), strip.current, strip.block) == ("Headshot %", 4, 2, 20)
    assert strip.note.startswith("This game ") and ", so far " in strip.note
    review('m50')
    assert db.drawn[-1][2].current is None


def test_an_old_verdict_leaves_the_review(db):
    set_goal(db, 'hs', play(db, 120))
    play(db, 25, first=120, seed=3)
    review('m144')
    assert db.drawn[-1][2].heading in {name for name, *_ in coach_view.VERDICTS.values()}
    play(db, 1, first=145, seed=4)
    view = review('m145')
    assert db.drawn[-1][2] is None and "My goal" in labels(view)


def test_matches_that_are_not_compared(db):
    rows = play(db, 60)
    late = coach.started(rows[-1]) + timedelta(hours=8)
    for match_id, change in (('u', dict(mode='unrated')), ('short', dict(rounds_played=8))):
        seasons.store(db, ME, [dict(rows[-1], match_id=match_id, started_at=late.isoformat(),
                                    **change)], 'mine')
    assert "this one was Unrated" in shown(review('u'))
    assert "cut short" in shown(review('short'))
    assert "You weren't in this match" in shown(review('elsewhere'))
    assert db.drawn == []


def test_the_first_games_are_reviewed_without_comparisons(db):
    play(db, 12)
    text = shown(review('m11'))
    assert "after 20 ranked games. This was number 12." in text
    assert db.drawn[-1][1] == ()


def rewatchable(db, match_id='m59'):
    raw = raw_match(
        ('red', (5, 'red0', 'blue0'), (7, 'red0', 'blue1'), (9, 'red0', 'blue2')),
        ('blue', (9, 'blue0', 'red0'), (30, 'blue1', 'red1')), match_id=match_id)
    replay = build(json.loads(json.dumps(raw).replace('"red0"', '"mine"')))
    db.client.get_replay.return_value = replay
    return replay


def test_rounds_to_watch_again(db):
    play(db, 60)
    rewatchable(db)
    view = review('m59')
    assert {'shooty:coach:watch:m59:1', 'shooty:coach:watch:m59:2'} <= set(controls(view))
    assert "won 1-1" in shown(view) or "lost 1-1" in shown(view)
    db.client.get_replay.side_effect = RuntimeError('no luck')
    assert not any('watch' in c for c in controls(review('m59')))


def test_a_review_survives_without_its_picture(db, monkeypatch):
    play(db, 100)
    for render in (AsyncMock(return_value=None), AsyncMock(side_effect=RuntimeError('no fonts'))):
        monkeypatch.setattr(coach_view.chart_runtime, 'render_cached', render)
        view, files = asyncio.run(coach_view.build_review('m99', ME, GUILD, CLIENT))
        assert files == [] and re.search(r"Form \d+: Better than", shown(view))


def test_headlines_say_when_the_result_hides_how_it_went():
    say = coach_view._headline
    assert "well in a loss" in say(75, 0, None, None, True)
    assert "still a win" in say(20, 1, None, None, True)
    assert "One of the best" in say(95, 1, None, None, True)
    assert "A rough one" in say(5, 0, None, None, True)
    assert "A normal game" in say(50, 0, None, None, True)
    assert say(50, 0, 'something', None, True) == "" == say(None, None, None, None, False)


# --- Who sees what -----------------------------------------------------------

def test_no_card_gives_an_account_id_away(db):
    set_goal(db, 'hs', play(db, 120, puuid='mine'))
    rewatchable(db, 'm119')
    for view in (review('m119'), goal_card(), goal_card(pick=True)):
        sent = json.dumps(view.to_components())
        assert '"mine"' not in sent and ':mine' not in sent
        assert '\u2014' not in sent


async def test_a_review_is_private_and_leaves_the_recap_alone(db):
    play(db, 60)
    press = pressed()
    press.message.flags.ephemeral = False
    await ReviewButton('m59').callback(press)
    press.response.defer.assert_awaited_once_with(ephemeral=True, thinking=True)
    assert press.followup.send.await_args.kwargs['ephemeral'] is True
    press.edit_original_response.assert_not_called()


async def test_everyone_gets_their_own_review(db):
    play(db, 60)
    press = pressed(FRIEND)
    await ReviewButton('m59').callback(press)
    text = shown(press.followup.send.await_args.kwargs['view'])
    assert "hasn't linked" in text and "Kai" in text


async def test_a_failure_is_answered(db, monkeypatch):
    monkeypatch.setattr(coach_view, 'load_player_data', AsyncMock(side_effect=RuntimeError('x')))
    for button in (ReviewButton('m1'), CoachButton('open', ME), CoachButton('last', ME)):
        press = pressed()
        await button.callback(press)
        assert "Try again" in press.followup.send.await_args.args[0]
        assert press.followup.send.await_args.kwargs['ephemeral'] is True


async def test_a_goal_can_be_posted_whatever_it_says(db):
    set_goal(db, 'fdr', play(db, 120))
    play(db, 5, first=120, first_deaths=0.4)
    view, _ = await coach_view.build_goal(ME, GUILD, CLIENT)
    press = pressed()
    await MENU.publish(press, view.place)
    sent = press.followup.send.await_args.kwargs
    assert 'ephemeral' not in sent and "Nova's goal" in shown(sent['view'])
    assert labels(sent['view']) == ['My goal']              # nothing of Nova's to press
    press.edit_original_response.assert_not_called()


async def test_a_review_can_be_posted(db):
    play(db, 60)
    rewatchable(db)
    view, _ = await build_game('m59', ME, GUILD, CLIENT)
    press = pressed()
    await MENU.publish(press, view.place)
    sent = press.followup.send.await_args.kwargs
    assert 'ephemeral' not in sent and "### Nova: " in shown(sent['view'])
    assert [x for x in labels(sent['view']) if x != 'Watch'] == ['My review', 'My goal']


async def test_what_has_nothing_to_show_cannot_be_posted(db):
    for view, _ in (await coach_view.build_goal(ME, GUILD, CLIENT),
                    await build_game('', ME, GUILD, CLIENT)):
        assert view.place.state is None
    play(db, 60)                                            # nobody else picks a goal
    assert (await coach_view.build_goal(ME, GUILD, CLIENT))[0].place == Place('goal')


async def test_pressing_post_twice_posts_once(db):
    set_goal(db, 'hs', play(db, 120))
    first, second, later = pressed(), pressed(), pressed()
    release = asyncio.Event()

    async def slow(**_):
        await release.wait()
    first.followup.send.side_effect = slow
    posting = asyncio.create_task(MENU.publish(first, Place('goal', ME, '')))
    while not first.followup.send.await_count:
        await asyncio.sleep(0)
    await MENU.publish(second, Place('goal', ME, ''))
    second.response.defer.assert_awaited_once_with()        # answered, so Discord shows no error
    second.followup.send.assert_not_called()
    release.set()
    await posting
    first.followup.send.assert_awaited_once()
    # A card that changed since can be posted again.
    await MENU.publish(later, Place('goal', ME, ''))
    later.followup.send.assert_awaited_once()


async def test_a_post_that_fails_can_be_tried_again(db):
    set_goal(db, 'hs', play(db, 120))
    press = pressed()
    press.followup.send.side_effect = [RuntimeError('no luck'), None]
    await MENU.publish(press, Place('goal', ME, ''))
    assert "Couldn't post it" in press.followup.send.await_args.args[0]
    press = pressed()
    await MENU.publish(press, Place('goal', ME, ''))
    press.followup.send.assert_awaited_once()


async def test_all_games_are_a_choice_away(db):
    rows = play(db, 60)
    view, _ = await build_game('', ME, GUILD, CLIENT)       # the last one
    ids = controls(view)
    assert {'shooty:advstats:m59', 'shooty:replay:m59'} <= set(ids)
    options = ids['shooty:games:pick']['options']
    assert [o['value'] for o in options] == [f'm{k}' for k in range(59, 59 - GAMES, -1)]
    assert [o['value'] for o in options if o.get('default')] == ['m59']
    last = rows[-1]
    assert options[0]['label'].startswith(f"{last['map']}, ")
    assert f"{last['agent']} · {last['kills']}/{last['deaths']}/{last['assists']}" in options[0]['description']
    press = pressed(values=['m40'])
    await GameSelect().callback(press)
    view = press.edit_original_response.await_args.kwargs['view']
    assert 'shooty:replay:m40' in controls(view) and view.place == Place('games', state='m40')
    # An older one, from its recap, is there without being on the list.
    view, _ = await build_game('m3', ME, GUILD, CLIENT)
    assert 'shooty:replay:m3' in controls(view)
    # Nothing leads to the rounds of a match without them.
    view, _ = await build_game('elsewhere', ME, GUILD, CLIENT)
    assert not any('elsewhere' in i for i in controls(view)) and 'shooty:games:pick' in controls(view)


async def test_no_ranked_games_yet(db):
    rows = play(db, 1)
    seasons.store(db, ME, [dict(rows[0], mode='unrated')], 'mine')
    view, files = await build_game('', ME, GUILD, CLIENT)
    assert "No ranked games yet" in shown(view) and not files and not controls(view)


async def test_nobody_changes_someone_elses_goal(db):
    set_goal(db, 'hs', play(db, 120))
    play(db, 60, user=FRIEND, puuid='friend')
    nova = coach_store.latest(db, ME)
    for item, data in ((CoachButton('start', ME, 'adr'), {}), (GoalSelect(ME), {'values': ['adr']}),
                       (CoachButton('pick', ME), {}), (CoachButton('extend', ME, str(nova.id)), {})):
        press = pressed(FRIEND, **data)
        press.message.flags.ephemeral = False
        await item.callback(press)
        press.edit_original_response.assert_not_called()    # the card stays Nova's
        assert press.followup.send.await_args.kwargs['ephemeral'] is True
        assert "Kai" in shown(press.followup.send.await_args.kwargs['view'])
    assert coach_store.latest(db, ME) == nova
    assert coach_store.latest(db, FRIEND).goal.stat == 'adr'
    press = pressed(FRIEND)                                 # and is asked before their own ends
    await CoachButton('start', ME, 'apr').callback(press)
    assert "change the goal?" in shown(press.followup.send.await_args.kwargs['view'])
    assert coach_store.latest(db, FRIEND).goal.stat == 'adr'


@pytest.mark.parametrize('ephemeral', [True, False])
async def test_your_own_goal_changes_only_where_nobody_else_looks(db, ephemeral):
    play(db, 120)
    press = pressed(values=['adr'])
    press.message.flags.ephemeral = ephemeral
    await GoalSelect(ME).callback(press)
    assert coach_store.latest(db, ME).goal.stat == 'adr'
    answer = press.edit_original_response if ephemeral else press.followup.send
    assert 'Change goal' in labels(answer.await_args.kwargs['view'])
    if not ephemeral:
        press.edit_original_response.assert_not_called()
        assert answer.await_args.kwargs['ephemeral']


async def test_the_goal_buttons(db):
    play(db, 120)
    press = pressed(values=['adr'])
    await GoalSelect(ME).callback(press)
    assert coach_store.latest(db, ME).goal.stat == 'adr'
    press.edit_original_response.assert_awaited_once()
    await CoachButton('work', ME, 'hs').callback(pressed())     # asks before ending the other
    assert coach_store.latest(db, ME).goal.stat == 'adr'
    await CoachButton('start', ME, 'hs').callback(pressed())
    assert coach_store.latest(db, ME).goal.stat == 'hs'
    press = pressed()
    await CoachButton('last', ME).callback(press)
    assert db.drawn[-1][2].label == "Headshot %"
    await CoachButton('start', ME, 'nonsense').callback(pressed())
    assert coach_store.latest(db, ME).goal.stat == 'hs'


async def test_a_round_that_cannot_be_looked_up_leaves_the_review(db, monkeypatch):
    play(db, 60)
    rewatchable(db)
    monkeypatch.setattr(coach_view.replay_video, 'available', lambda: False)
    view, files = await coach_view.build_review('m59', ME, GUILD, CLIENT)
    monkeypatch.setattr(coach_view, '_as_it_is', lambda message: (view, files))
    db.client.get_replay.side_effect = RuntimeError('no luck')
    press = pressed()
    await WatchButton('m59', 2).callback(press)
    press.edit_original_response.assert_awaited_once_with(view=view, attachments=files)
    parts = view.children[0].children
    at = next(n for n, part in enumerate(parts) if part.id == coach_view.PLAYING)
    assert "couldn't be made" in parts[at].content and 'Round 2' in parts[at - 1].children[0].content
    assert 'Hide' not in labels(view)


def test_a_round_the_review_no_longer_tells_of_goes_below_the_others(db):
    """A posted review was made with the goal of that day."""
    play(db, 60)
    rewatchable(db)
    view = review('m59')
    for number in (1, 9):
        coach_view._put_round(view, coach_view.ReplayState('m59', number),
                              discord.ui.TextDisplay('the video'), hide=True)
        assert labels(view).count('Hide') == (number == 1)
    parts = view.children[0].children
    assert [n for n, part in enumerate(parts) if part.id == coach_view.PLAYING] == [
        max(n for n, part in enumerate(parts) if isinstance(part, discord.ui.Section)) + 1]


MATCH_ID = '0a1b2c3d-0a1b-4c2d-8e3f-0a1b2c3d4e5f'


@pytest.mark.parametrize('item', [
    ReviewButton(MATCH_ID), WatchButton(MATCH_ID, 24), WatchButton(MATCH_ID, 24, hide=True),
    CoachButton('open', ME),
    CoachButton('start', ME, 'mk2'), CoachButton('extend', ME, '12345'),
    GoalSelect(ME)],
    ids=lambda item: item.custom_id)
async def test_controls_come_back_after_a_restart(item):
    match = type(item).__discord_ui_compiled_template__.fullmatch(item.custom_id)
    again = await type(item).from_custom_id(None, None, match)
    assert again.custom_id == item.custom_id and len(item.custom_id) <= 100
    others = [t for t in coach_view.DYNAMIC_ITEMS if t is not type(item)]
    assert not any(t.__discord_ui_compiled_template__.fullmatch(item.custom_id) for t in others)


async def test_a_button_from_before_leads_to_the_same_round():
    """It had the moment in the round as well."""
    match = WatchButton.__discord_ui_compiled_template__.fullmatch(f'shooty:coach:watch:{MATCH_ID}:24:113')
    button = await WatchButton.from_custom_id(None, None, match)
    assert button.state == (MATCH_ID, 24) and not button.hide


# --- The pictures ------------------------------------------------------------

@pytest.mark.parametrize('stat, value', [('adr', 170), ('fdr', 4)])
def test_right_is_better_whichever_way_a_stat_goes(stat, value):
    usual, low, high = (130, 110, 150) if stat == 'adr' else (10, 6, 14)
    track = coach_view._track(coach.Comparison(
        stat, value, usual, low, high, 2.0, 100, None, usual, 2.0), "Went well", 'good')
    assert track.low < track.usual < track.high < track.value
    assert track.shown == coach.text(stat, value) and '-' not in track.note + track.shown


def test_every_picture_can_be_drawn(monkeypatch):
    from PIL import Image
    rnd = random.Random(1)
    marks = tuple((rnd.randrange(101), rnd.choice('WLD')) for _ in range(8))
    track = coach_chart.Track("Went well", 'good', "Headshot %", 38.2, 24, 17, 31, "38.2%", "Usually")
    strip = coach_chart.GoalStrip("ADR", "Goal", 'plain', (True, False), 1, 20, "So far 120")
    goal = coach_chart.GoalChart(
        "ADR", "2 of 20 games", 'plain', "120", "so far", (100.0, 140.0), (100.0, 120.0), 130, 140,
        136, 120, "usual 130", "140", 20, True)
    row = coach_chart.StandingRow("ADR", "120", 'bad', 120, 130, 125, 135, "usual 130")
    review, goals = coach_chart.render_review, coach_chart.render_goal
    made = []
    for render, *args in (
            (review, coach_chart.Form("72", "Better", marks, 7), (track,), strip),
            (review, coach_chart.Form(None, "Soon", (), None, 0, 60), (), None),
            (review, coach_chart.Form("0", "Lowest", marks[:1], 0),
             (track._replace(tag="", tone='plain'),) * 3, None),
            (goals, goal), (goals, goal._replace(games=(), running=())),
            (goals, goal._replace(higher_is_better=False, improved=120, better=124, slipped=140, block=40)),
            (coach_chart.render_standings, "Lately", (row, row._replace(recent=None, shown="")))):
        chart_words(monkeypatch, lambda: made.append(render(*args)) or made[-1])
        image = Image.open(made[-1])
        assert image.width == 900 and image.height > 150

"""The recap of a session and the list of a channel's sessions, over a real
database: what they show, how they are posted and what their controls do."""

import asyncio
import io
import re
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest

import coach
import coach_recap
import coach_store
import coach_view
import replay_posts
import session_card
import session_view
import sessions
import trend_view
from coach_recap import Note
from database import DatabaseManager
from match_facts import Line
from player_card import Gallery
from session_view import SessionsButton, SessionSelect, build_list, build_session, post_recap
from tests import seasons
from tests.drawings import check_words, words_of
from tests.evenings import JUNO, KAI, MIKA, NOVA, NOW, history, match, session
from tests.layouts import controls, shown
from tests.matches import FakeArt

CHANNEL = 50
PEOPLE = {p.id: p for p in (NOVA, MIKA, JUNO, KAI)}
CLIENT = SimpleNamespace(get_user=lambda i: None)
GUILD = SimpleNamespace(id=1, get_member=lambda i: i in PEOPLE and SimpleNamespace(
    id=i, display_name=PEOPLE[i].name) or None)
START = NOW - timedelta(hours=4)


@pytest.fixture
def db(tmp_path, monkeypatch):
    database = DatabaseManager(str(tmp_path / 'sessions.db'))
    client = MagicMock()
    client._usable_puuid = bool
    client.get_all_linked_accounts.side_effect = lambda user: [
        dict(username=f'riot {a["username"]}', tag='NA1', puuid=a['puuid'])
        for a in database.get_linked_accounts([p.puuid for p in PEOPLE.values()])
        if a['discord_id'] == user]
    client.get_recent_competitive_updates = AsyncMock(return_value=None)
    client.sync_light_matches = AsyncMock(return_value=0)
    client.analyse_match = AsyncMock(return_value=True)
    for module in (session_view, coach_recap, coach_view, trend_view, replay_posts):
        monkeypatch.setattr(module, 'database_manager', database)
        if hasattr(module, 'valorant_client'):
            monkeypatch.setattr(module, 'valorant_client', client)
    monkeypatch.setattr(coach_recap.assets, 'agent_role', seasons.role_of)
    monkeypatch.setattr('player_view.assets', FakeArt())
    monkeypatch.setattr(session_view, 'context_manager', SimpleNamespace(contexts={}))
    replays = {}
    monkeypatch.setattr(session_view, '_saved_replay', replays.get)
    database.client, database.replays, database.drawn = client, replays, []

    async def render(key, draw, *spec):
        hash(key)
        database.drawn.append((draw, spec))
        return io.BytesIO(b'png')
    monkeypatch.setattr('player_view.chart_runtime', SimpleNamespace(render_cached=render))
    return database


def play(db, people, results, start=START, name='evening', end=None, seed=1, **options):
    """A session with a match for each of ``results``."""
    session(db, people, start, end or start + timedelta(hours=1, minutes=45 * len(results)),
            name=name)
    for k, (map_name, result) in enumerate(results):
        found = match(db, people, start + timedelta(minutes=5 + 45 * k), result, map_name,
                      seed=seed + k, name=f'{name}-{k}', **options)
        db.replays[f'{name}-{k}'] = found
    return name


def alt(view):
    return ' '.join(item['description'] for c in view.to_components()[0]['components']
                    for item in c.get('items', []))


def labels(view):
    return [c.get('label') for c in controls(view).values()]


# ---------------------------------------------------------------------------
# One session
# ---------------------------------------------------------------------------

async def test_a_session_and_everyone_in_it(db):
    for k, person in enumerate((NOVA, MIKA, JUNO)):
        history(db, person, seed=k + 1)
    play(db, [NOVA, MIKA, JUNO], [('Ascent', (13, 7)), ('Haven', (9, 13)), ('Lotus', (13, 11))],
         strangers=['Remy', 'Zed'])
    view, files = await build_session('evening', GUILD, CLIENT)
    assert shown(view).startswith("### 📊 Session recap: 2 wins, 1 loss\n-# 3 players · <t:")
    words = alt(view)
    assert words.startswith("Won 13-7 on Ascent\nLost 9-13 on Haven\nWon 13-11 on Lotus\n")
    for name in ('Nova', 'Mika', 'Juno', 'Remy', 'Zed'):
        assert re.search(rf"{name}: \d+/\d+/\d+, \d+ ACS", words), name
    assert len(re.findall(r"\(usually \d+\)", words)) == 3
    assert "/shootylink" in shown(view)         # Remy and Zed haven't
    # Their rounds are a press away, and a match with a thread leads there.
    assert labels(view) == ["1. Ascent", "2. Haven", "3. Lotus"]
    assert set(controls(view)) == {f'shooty:replay:evening-{k}' for k in range(3)}
    assert len(files) == 1
    assert not re.search(r"red\d|blue\d", str(view.to_components()))        # nobody's PUUID


async def test_what_the_coach_says_is_there_for_all(db):
    rows = history(db, NOVA, 100)
    history(db, MIKA, 100, seed=2)
    at = coach.started(rows[-1]) + timedelta(minutes=30)
    coach_store.start(db, NOVA.id, coach.Goal('fdr', at, coach.baseline('fdr', rows), 20))
    play(db, [NOVA, MIKA], [('Ascent', (13, 7)), ('Bind', (13, 8))], headshots=.6, first_deaths=.5)
    view, _ = await build_session('evening', GUILD, CLIENT)
    words = alt(view)
    assert re.search(r"▲ [5-7]\d% headshots, usually \d+%", words)
    assert re.search(r"▼ To work on: .*, usually ", words)
    assert re.search(r"🎯 First death %: [\d.]+% so far, goal [\d.]+% \\?\(2 of 20 games", words)


async def test_ranks_and_new_matches_are_asked_for(db):
    play(db, [NOVA, MIKA], [('Ascent', (13, 7)), ('Bind', (13, 8))])

    async def updates(name, tag, puuid):
        if puuid == MIKA.puuid:
            return None                             # Henrik doesn't know everyone
        return [dict(match_id=m, started_at=START + timedelta(minutes=at), rr_change=rr, tier_name=t)
                for m, at, rr, t in (('missing', 95, 22, 'Gold 2'), ('evening-1', 50, 20, 'Gold 1'),
                                     ('evening-0', 5, -4, 'Silver 3'), ('old', -600, 9, 'Silver 3'))]
    db.client.get_recent_competitive_updates.side_effect = updates

    async def analyse(match_id, puuids):
        assert (match_id, puuids) == ('missing', [NOVA.puuid])
        db.replays['missing'] = match(db, [NOVA, MIKA], START + timedelta(minutes=95), (13, 2),
                                      'Split', name='missing')
    db.client.analyse_match.side_effect = analyse
    view, _ = await build_session('evening', GUILD, CLIENT)
    assert "3 wins" in shown(view) and "Won 13-2 on Split" in alt(view)
    assert re.search(r"Nova: [^\n]*, Gold 2 \+38 RR\n▲ Ranked up: Silver 3 → Gold 2", alt(view))
    # Opened again, the same card needs nobody but the database.
    asked = db.client.get_recent_competitive_updates.await_count
    await build_session('evening', GUILD, CLIENT, live=False)
    assert db.client.get_recent_competitive_updates.await_count == asked


async def test_a_rank_lost_is_said_plainly(db):
    play(db, [NOVA], [('Ascent', (3, 13))])
    db.client.get_recent_competitive_updates.return_value = [
        dict(match_id='evening-0', started_at=START, rr_change=-21, tier_name='Gold 3'),
        dict(match_id='old', started_at=START - timedelta(days=1), rr_change=1, tier_name='Platinum 1')]
    words = alt((await build_session('evening', GUILD, CLIENT))[0])
    assert "Gold 3 -21 RR\n▼ Down to Gold 3 from Platinum 1" in words


async def test_old_sessions_find_the_rank_in_the_replays(db):
    day = START - timedelta(days=3)
    play(db, [NOVA, MIKA], [('Ascent', (13, 7))], day, rank='Gold 1')
    play(db, [NOVA], [('Bind', (13, 7))], day + timedelta(days=1), 'next', rank='Gold 2')
    words = alt((await build_session('evening', GUILD, CLIENT))[0])
    assert re.search(r"Nova: [^\n]*, Gold 2\n▲ Ranked up: Gold 1 → Gold 2", words)
    assert re.search(r"Mika: \d+/\d+/\d+, \d+ ACS(\n|$)", words)
    db.client.get_recent_competitive_updates.assert_not_called()


@pytest.mark.parametrize('trouble', ['slow', 'broken'])
async def test_without_henrik_there_is_what_is_saved(db, monkeypatch, trouble):
    play(db, [NOVA, MIKA], [('Ascent', (13, 7))])

    async def fail(*_, **__):
        await asyncio.sleep(5 if trouble == 'slow' else 0)
        raise OSError("down")
    db.client.get_recent_competitive_updates.side_effect = fail
    monkeypatch.setattr(session_view, 'ASK_SECONDS', .05)
    view, files = await build_session('evening', GUILD, CLIENT)
    assert "1 win" in shown(view) and files


async def test_a_match_that_cannot_be_analysed_costs_only_itself(db):
    play(db, [NOVA, MIKA], [('Ascent', (13, 7))])
    db.client.get_recent_competitive_updates.return_value = [
        dict(match_id=m, started_at=START + timedelta(minutes=5), rr_change=20, tier_name='Gold 1')
        for m in ('gone', 'evening-0')]
    db.client.analyse_match.side_effect = OSError("no answer")
    view, _ = await build_session('evening', GUILD, CLIENT)
    assert "1 win" in shown(view) and "Gold 1 +20 RR" in alt(view)


async def test_a_session_without_ranked_matches(db):
    history(db, NOVA, 3)
    session(db, [NOVA], START, START + timedelta(hours=1))
    text = shown((await build_session('evening', GUILD, CLIENT))[0])
    assert text.startswith("### 📊 Session ended\n-# 1 player · ") and "No ranked games" in text
    assert "/shootylink" not in text
    session(db, [NOVA, KAI], START, START + timedelta(hours=1), name='with Kai')
    view, files = await build_session('with Kai', GUILD, CLIENT)
    assert "/shootylink" in shown(view) and not files and not controls(view)
    assert "isn't saved any more" in shown((await build_session('gone', GUILD, CLIENT))[0])


async def test_a_running_session_knows_who_is_queued(db, monkeypatch):
    session(db, [NOVA], START)
    for k, map_name in enumerate(('Ascent', 'Bind')):
        match(db, [NOVA, MIKA], START + timedelta(minutes=10 + 50 * k), map_name=map_name,
              name=f'm{k}')
    match(db, [NOVA], START + timedelta(minutes=120), name='solo')
    queue = SimpleNamespace(current_session_id='evening', bot_fullstack_user_set=set(),
                            bot_soloq_user_set={MIKA, MagicMock(id=9, bot=True)})
    monkeypatch.setattr(session_view.context_manager, 'contexts', {CHANNEL: queue})
    view, _ = await build_session('evening', GUILD, CLIENT)
    assert shown(view).startswith("### 📊 Session so far: 2 wins\n-# 2 players")
    listed, _ = await build_list(CHANNEL, 0, GUILD, CLIENT)
    assert "2 players: 2 wins" in alt(listed)


async def test_only_an_end_near_the_last_match_is_worth_showing(db):
    play(db, [NOVA], [('Ascent', (13, 7))])
    assert re.search(r"<t:\d+:t> to <t:\d+:t>$",
                     shown((await build_session('evening', GUILD, CLIENT))[0]))
    play(db, [NOVA], [('Ascent', (13, 7))], START - timedelta(days=2), 'open',
         end=START - timedelta(days=1))
    assert " to " not in shown((await build_session('open', GUILD, CLIENT))[0])


async def test_somebody_who_linked_but_never_queued_is_no_stranger(db):
    history(db, KAI)
    play(db, [NOVA, MIKA, JUNO], [('Ascent', (13, 7))])
    db.link_valorant_account(KAI.id, 'Kai', 'NA1', KAI.puuid)
    seasons.store(db, KAI.id, [dict(db.get_trend_rows([NOVA.puuid])[-1], puuid=KAI.puuid)],
                  KAI.puuid, 'Kai')
    words = alt((await build_session('evening', GUILD, CLIENT))[0])
    assert re.search(r"Kai: \d+/\d+/\d+, \d+ ACS \\?\(usually \d+", words)


# ---------------------------------------------------------------------------
# Posting it
# ---------------------------------------------------------------------------

class Channel:
    """Takes messages, or turns down those with a picture."""

    def __init__(self, pictures=True, anything=True):
        self.pictures, self.anything, self.posted = pictures, anything, []

    async def send(self, **message):
        if not self.anything or message.get('files') and not self.pictures:
            raise discord.Forbidden(MagicMock(status=403), "no")
        self.posted.append(message)
        return MagicMock(id=len(self.posted), edit=AsyncMock())


async def test_a_channel_without_pictures_gets_the_recap_in_words(db):
    play(db, [NOVA, MIKA], [('Ascent', (13, 7))])
    db.client.get_recent_competitive_updates.return_value = [
        dict(match_id='evening-0', started_at=START, rr_change=20, tier_name='Gold 1')]
    channel = Channel(pictures=False)
    await post_recap(channel.send, 'evening', GUILD, CLIENT)
    message, = channel.posted
    text = shown(message['view'])
    assert 'files' not in message and "Won 13-7 on Ascent" in text and "Gold 1 +20 RR" in text
    assert labels(message['view']) == ["1. Ascent"] and len(db.drawn) == 1
    with pytest.raises(discord.Forbidden):
        await post_recap(Channel(anything=False).send, 'evening', GUILD, CLIENT)


async def test_a_slow_henrik_does_not_hold_the_recap_back(db, monkeypatch):
    play(db, [NOVA, MIKA], [('Ascent', (13, 7))])
    monkeypatch.setattr(trend_view, 'PATIENCE', .05)
    answered = asyncio.Event()

    async def updates(name, tag, puuid):
        await answered.wait()
        return [dict(match_id='evening-0', started_at=START, rr_change=20, tier_name='Gold 1')]
    db.client.get_recent_competitive_updates.side_effect = updates
    channel, message = Channel(), MagicMock(id=5, edit=AsyncMock())

    async def send(**content):
        await channel.send(**content)
        answered.set()
        return message
    await post_recap(send, 'evening', GUILD, CLIENT)
    quick, = channel.posted
    assert "1 win" in shown(quick['view']) and "RR" not in alt(quick['view'])
    assert "Gold 1 +20 RR" in alt(message.edit.call_args.kwargs['view'])


# ---------------------------------------------------------------------------
# The list
# ---------------------------------------------------------------------------

def many(db, count):
    for k in range(count):
        play(db, [NOVA, MIKA], [('Ascent', (13, 7) if k % 2 else (4, 13))],
             START - timedelta(days=k), f'night{k}')


async def test_the_list_and_a_way_through_it(db):
    many(db, 18)
    session(db, [NOVA], START - timedelta(days=2, hours=3), START - timedelta(days=2, hours=2), name='quiet')
    session(db, [NOVA], START - timedelta(days=9, hours=3), START - timedelta(days=9, hours=2), name='calm')
    view, files = await build_list(CHANNEL, 0, GUILD, CLIENT)
    assert files and "Page 1 of 3" in shown(view) and "1 more in that time had no ranked" in shown(view)
    select, newer, older = controls(view).values()
    assert [o['value'] for o in select['options']] == [f'night{k}' for k in range(8)]
    assert select['options'][0]['label'].endswith(": 1 loss")
    assert select['options'][0]['description'] == "Ascent · started by Nova"
    assert newer['disabled'] and not older.get('disabled')
    assert older['custom_id'] == f'shooty:session:list:{CHANNEL}:1'
    last, _ = await build_list(CHANNEL, 99, GUILD, CLIENT)
    assert "Page 3 of 3" in shown(last) and "no ranked" not in shown(last)
    assert [o['value'] for o in list(controls(last).values())[0]['options']] == ['night16', 'night17']
    db.client.get_recent_competitive_updates.assert_not_called()


async def test_a_list_with_nothing_in_it(db):
    assert "`/st` starts one" in shown((await build_list(CHANNEL, 0, GUILD, CLIENT))[0])
    session(db, [NOVA], START, START + timedelta(hours=1))
    view, files = await build_list(CHANNEL, 0, GUILD, CLIENT)
    assert "No session in this channel had ranked games yet" in shown(view)
    assert not files and not controls(view)


def press(item_type, custom_id, values=(), owner=None, user=1):
    match_ = item_type.__discord_ui_compiled_template__.fullmatch(custom_id)
    message = MagicMock(id=7, flags=SimpleNamespace(ephemeral=False),
                        interaction_metadata=SimpleNamespace(user=SimpleNamespace(id=owner)))
    interaction = MagicMock(message=message, user=SimpleNamespace(id=user), guild=GUILD, client=CLIENT,
                            data={'values': list(values)}, response=AsyncMock(), followup=AsyncMock(),
                            edit_original_response=AsyncMock())
    return match_, interaction


async def test_opening_a_session_and_going_back(db):
    many(db, 10)
    match_, asked = press(SessionSelect, f'shooty:session:open:{CHANNEL}:1', ['night9'], 1)
    item = await SessionSelect.from_custom_id(asked, None, match_)
    await item.callback(asked)
    opened = asked.edit_original_response.call_args.kwargs['view']
    assert "Session recap: 1 win" in shown(opened)
    assert labels(opened) == ["1. Ascent", "All sessions"]
    back = list(controls(opened))[-1]
    match_, asked = press(SessionsButton, back, (), 1)
    await (await SessionsButton.from_custom_id(asked, None, match_)).callback(asked)
    assert "Page 2 of 2" in shown(asked.edit_original_response.call_args.kwargs['view'])
    # Anybody else gets their own.
    match_, asked = press(SessionsButton, back, (), 1, user=2)
    await (await SessionsButton.from_custom_id(asked, None, match_)).callback(asked)
    asked.edit_original_response.assert_not_called()
    assert asked.followup.send.call_args.kwargs['ephemeral']


def test_the_controls_are_known_after_a_restart():
    assert set(session_view.DYNAMIC_ITEMS) == {SessionSelect, SessionsButton}
    for item in (SessionSelect(CHANNEL, 3), SessionsButton(CHANNEL, -1, label="Newer")):
        assert type(item).__discord_ui_compiled_template__.fullmatch(item.item.custom_id)


# ---------------------------------------------------------------------------
# The pictures
# ---------------------------------------------------------------------------

LONG = "The Longest Name Anyone Ever Had In This Game"


def gallery(*agents, maps=()):
    return Gallery('Ascent', agents[:1], agents, maps=maps).fetch(FakeArt())


def member(k, acs, games, line=(148, 131, 122), climb=None, usual=True):
    numbers = Line(*line, acs, 160, 33, 78, None, None, None)
    return sessions.Member(k, f'p{k}', 'x', 'Jett', games, numbers, numbers if usual else None, climb)


def night(games, members):
    return sessions.Night(sessions.Session('s', 1, 1, START, NOW, (1,)), tuple(games), tuple(members))


def games(count, won=lambda k: k % 3 != 1, score=(13, 11)):
    return [sessions.Game(f'm{k}', START, 'Ascent' if k % 2 else 'A Very Long Map', won(k), score)
            for k in range(count)]


NOTES = (Note('up', "0.52 assists a round, usually 0.28"), Note('down', "To work on: " + "x" * 90),
         Note('goal', "Headshot %: 25.1% so far, goal 26.6%", "8 of 20 games", played=.4))


@pytest.mark.parametrize('count', [1, 2, 3, 4, 5, 6, 7, 8, 9, 13])
def test_nothing_overlaps_on_a_card(monkeypatch, count):
    members = [member(0, 301, count, climb=sessions.Climb('Ascendant 3', 'Ascendant 2', 118)),
               member(1, 250, count, climb=sessions.Climb('Platinum 1', None, None)),
               member(2, 249, 1, (9, 8, 7), usual=False)]
    names = {'p0': LONG, 'p1': 'Mika', 'p2': LONG}
    check_words(monkeypatch, lambda: session_card.render_session(
        night(games(count), members), names, {'p0': NOTES}, START, gallery('Jett', maps=['Ascent'])))


def test_a_session_nobody_ended_still_fits(monkeypatch):
    """Its matches used to fill the picture, and the players came out black."""
    members = [member(k, 200 - k, 150) for k in range(12)]
    said = [w for w, _ in words_of(monkeypatch, lambda: session_card.render_session(
        night(games(150), members), {m.puuid: f'P{m.user}' for m in members},
        {m.puuid: NOTES for m in members}, START, gallery('Jett', maps=['Ascent'])))]
    assert "130 earlier matches, then" in said and {"131", "150"} <= set(said) and "130" not in said
    assert "P11" in said


def test_what_a_card_says(monkeypatch):
    members = [member(0, 200, 3, (30, 40, 10), sessions.Climb('Gold 2', 'Gold 1', 41)),
               member(1, 190, 3, (20, 30, 20), sessions.Climb('Gold 1', None, -8), usual=False),
               member(2, 320, 1, (12, 5, 9), sessions.Climb('Gold 1', None, 0), usual=False)]

    def words(shape, people, start=START.replace(hour=20)):
        return [w for w, _ in words_of(monkeypatch, lambda: session_card.render_session(
            night(shape, people), {m.puuid: f'P{m.user}' for m in people}, {}, start,
            gallery('Jett')))]
    said = words(games(3, lambda k: k != 1), members)
    assert "WINNING NIGHT" in said and "Ended on a win" in said and said.count("MVP") == 1
    assert ["41 RR", "8 RR", "0 RR"] == [w for w in said if w.endswith(" RR")]
    assert "1 game" in said and "3 games" not in said and "is best, grey is their usual" in said
    # Without a score there is still a result, and alone nobody is the best.
    said = words(games(2, lambda k: False, None), members[1:2], START.replace(hour=11))
    assert "TOUGH DAY" in said and said.count("Lost") == 2 and "MVP" not in said
    assert "Gold" not in said and "is best of the squad" not in said
    assert "Grey is their usual" in words(games(2), members[:1])
    assert "is best of the squad" in words(games(3), members[1:])
    assert {"EVEN NIGHT", "Draw"} <= set(words(games(1, lambda k: None, None), members,
                                               START.replace(hour=2)))


def test_gold_goes_to_those_who_can_be_compared():
    regular, other = member(0, 200, 4, (30, 40, 10)), member(1, 180, 4, (20, 44, 20))
    guest = member(2, 320, 1, (12, 5, 9))
    best = session_card.squads_best([regular, other, guest], 4)
    assert (best['acs'], best['kills'], best['assists']) == (200, 30, 20) and 'deaths' not in best
    assert session_card.squads_best([regular, other], 4)['deaths'] == 40


@pytest.mark.parametrize('count, across', [(1, 1), (4, 4), (5, 3), (6, 3), (7, 4), (8, 4), (9, 3),
                                           (10, 4), (13, 4)])
def test_no_match_stands_alone_below_the_others(count, across):
    assert session_card.per_row(count) == across


def test_nothing_overlaps_in_the_list(monkeypatch):
    entries = [session_card.Entry("Wed, Sep 30", "12:45 PM · 10 players", tuple(
        [True, False, None] * 9)[:k], 'Jett') for k in (1, 2, 8, 24)]
    check_words(monkeypatch, lambda: session_card.render_sessions(entries, gallery('Jett')))

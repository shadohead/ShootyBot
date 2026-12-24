"""Face-offs over a real database: which games they are about, what is said without any, and
what the button, the picker and the selects do."""

import io
import json
import re
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

import faceoff_view
import player_view
import session_view
import trend_view
from commands.faceoff_commands import FaceoffCommands
from database import DatabaseManager
from faceoff import ALWAYS, LAST, MATCH, NIGHT, STATS
from faceoff_view import (GamesSelect, PeopleSelect, QuestionSelect, State, StatSelect,
                          build_faceoff, build_question, page_builders)
from menu import FaceoffButton, Place
from tests.evenings import JUNO, KAI, MIKA, NOVA, NOW, history, match
from tests.layouts import controls, shown
from tests.matches import FakeArt

PEOPLE = {p.id: p for p in (NOVA, MIKA, JUNO, KAI)}
NEW = 700000000000000900                    # somebody without an account
GONE = 700000000000000901                   # who left the server
MEMBERS = {i: SimpleNamespace(id=i, display_name=name, bot=False) for i, name in (
    *((p.id, p.name) for p in PEOPLE.values()), (NEW, 'Remy'))}
CLIENT = SimpleNamespace(get_user=lambda i: None)
GUILD = SimpleNamespace(id=1, members=list(MEMBERS.values()), get_member=MEMBERS.get)
MATCH_ID = '0a1b2c3d-0a1b-4c2d-8e3f-0a1b2c3d4e5f'       # as long as a real one
YESTERDAY = NOW - timedelta(days=1, hours=2)


@pytest.fixture
def db(tmp_path, monkeypatch):
    database = DatabaseManager(str(tmp_path / 'faceoff.db'))
    client = MagicMock(_usable_puuid=bool, sync_light_matches=AsyncMock(return_value=0))
    client.get_all_linked_accounts.side_effect = lambda user: [
        dict(username='riot name', tag='NA1', puuid=a['puuid'])
        for a in database.get_linked_accounts([p.puuid for p in PEOPLE.values()])
        if a['discord_id'] == user]
    for module in (faceoff_view, session_view, player_view, trend_view):
        monkeypatch.setattr(module, 'database_manager', database)
        monkeypatch.setattr(module, 'valorant_client', client)
    monkeypatch.setattr(player_view, 'assets', FakeArt())
    database.client, database.drawn = client, []

    async def render(key, draw, *spec):
        hash(key)
        database.drawn.append(spec[0])
        return io.BytesIO(b'picture')
    monkeypatch.setattr(player_view, 'chart_runtime', SimpleNamespace(render_cached=render))
    return database


def nights(db):
    """Yesterday three of them played twice and two of them once more; today two did."""
    for k, people in enumerate(((NOVA, MIKA, JUNO), (NOVA, MIKA, JUNO), (NOVA, MIKA))):
        match(db, people, YESTERDAY + timedelta(minutes=45 * k), map_name=('Ascent', 'Bind', 'Split')[k],
              seed=k + 1, name=f'yesterday-{k}')
    match(db, [MIKA, JUNO], NOW - timedelta(hours=1), seed=9, name='today-0')


def group(db, *people, **chosen):
    return State(db.get_or_create_stack_id([getattr(p, 'id', p) for p in people]), **chosen)


async def built(state, **how):
    view, files = await build_faceoff(state, GUILD, CLIENT, **how)
    for custom_id in controls(view):
        assert len(custom_id) <= 100
    assert not re.search(r'red\d', json.dumps(view.to_components()))        # nobody's PUUID
    return view, files


def games_offered(view):
    select = next(c for i, c in controls(view).items() if ':faceoff:games:' in i)
    return {o['value']: o['description'] for o in select['options']}, next(
        o['value'] for o in select['options'] if o['default'])


# ---------------------------------------------------------------------------
# Which games it is about
# ---------------------------------------------------------------------------

async def test_the_last_night_they_all_played(db):
    nights(db)
    view, files = await built(group(db, NOVA, MIKA, JUNO))
    assert [f.filename for f in files] == ['player.jpg']
    assert re.match(r"### ⚔️ (\w+ beats \w+ and \w+|\w+ and \w+ are even)\n-# <t:\d+:D>, "
                    r"2 games together$", shown(view))
    card, = db.drawn
    # Not the third match, which Juno wasn't in, and nobody's games are listed.
    assert [p.name for p in card.players] == ['Nova', 'Mika', 'Juno'] and card.players[0].games == ''
    offered, now = games_offered(view)
    assert now == NIGHT and list(offered) == [NIGHT, MATCH, LAST, ALWAYS]
    assert offered[NIGHT].endswith(', 2 games together') and offered[MATCH].endswith(', Bind')


async def test_each_time_there_is(db):
    nights(db)
    history(db, NOVA, 30), history(db, MIKA, 10, seed=2)
    state = group(db, NOVA, MIKA)
    for games, about, each in ((NIGHT, r"<t:\d+:D>, 3 games together", ['', '']),
                               (MATCH, r"Split, <t:\d+:D>", ['', '']),
                               (LAST, "Each one's last 20 ranked games: Nova 20, Mika 14", ['20 games', '14 games']),
                               (ALWAYS, "Every ranked game that is saved: Nova 33, Mika 14", ['33 games', '14 games'])):
        view, _ = await built(state._replace(games=games))
        assert re.search(f"-# {about}$", shown(view)), games
        assert [p.games for p in db.drawn[-1].players] == each
        assert games_offered(view)[1] == games


async def test_a_face_off_stays_about_its_night(db):
    nights(db)
    view, _ = await built(group(db, MIKA, JUNO, match='yesterday-0'))
    assert '2 games together' in shown(view)
    pinned = next(i for i in controls(view) if ':faceoff:stat:' in i)
    view, _ = await built(group(db, MIKA, JUNO))            # today
    assert '1 game together' in shown(view) and 'today-0' in str(list(controls(view)))
    # The one from yesterday goes on about yesterday, whatever is looked at in between.
    found = re.fullmatch(StatSelect.__discord_ui_compiled_template__, pinned)
    select = await StatSelect.from_custom_id(None, None, found)
    state = GamesSelect(select.chosen('hs')._replace(games=ALWAYS)).chosen(MATCH)
    assert state == select.state._replace(stat='hs', games=MATCH, match='yesterday-0')


async def test_a_match_that_is_known(db):
    nights(db)
    view, _ = await built(group(db, NOVA, JUNO, games=MATCH, match='yesterday-0'))
    assert shown(view).splitlines()[1].startswith('-# Ascent, ')
    assert games_offered(view)[0][MATCH].endswith(', Ascent')


async def test_who_never_played_together_still_can(db):
    history(db, NOVA, 30), history(db, KAI, 25, seed=2)
    view, files = await built(group(db, NOVA, KAI))
    assert files and shown(view).endswith("-# These two have no ranked match together on record, so this "
                                          "is each one's last 20 games")
    assert games_offered(view) == ({LAST: "Each one's own, together or not",
                                    ALWAYS: "Every ranked game that is saved"}, LAST)


async def test_not_together_on_that_night(db):
    nights(db)
    match(db, [KAI, NOVA], NOW - timedelta(days=9), name='long-ago')
    view, _ = await built(group(db, NOVA, KAI, match='yesterday-0'))
    assert "These two weren't in a match together that night" in shown(view)
    # Without a night in mind it is the one they had.
    assert '1 game together' in shown((await built(group(db, NOVA, KAI)))[0])


async def test_opponents_dont_share_a_match(db):
    """Two against two: a night belongs to a squad."""
    match(db, [NOVA, MIKA], NOW - timedelta(hours=2), name='both')
    rows = db.get_trend_rows([NOVA.puuid])
    from tests import seasons
    for person in (JUNO, KAI):
        seasons.store(db, person.id, [dict(rows[0], puuid=person.puuid, team='blue')], person.puuid,
                      person.name)
    assert 'no ranked match together' in shown((await built(group(db, NOVA, JUNO)))[0])


# ---------------------------------------------------------------------------
# What it says
# ---------------------------------------------------------------------------

async def test_one_stat_answers_the_question_in_a_line(db):
    nights(db)
    view, _ = await built(group(db, NOVA, MIKA, stat='hs'))
    assert re.match(r"### ⚔️ Headshots: \w+ beats \w+, [\d.]+% to [\d.]+%\n", shown(view))
    card, = db.drawn
    first, second = sorted(card.values, reverse=True)
    assert f"{first:.1f}% to {second:.1f}%" in shown(view) and not card.whole
    alt = next(c['items'][0]['description'] for c in view.to_components()[0]['components']
               if c.get('items'))
    assert card.verdict in alt and all(side.text in alt for side in card.bouts[0].sides)


async def test_everything_has_a_score(db):
    nights(db)
    view, _ = await built(group(db, NOVA, MIKA))
    card, = db.drawn
    first, second = sorted(card.values, reverse=True)
    assert " beats " in shown(view) and shown(view).splitlines()[0].endswith(f" {first}-{second}")


async def test_a_tie(db):
    nights(db)
    with db._get_connection() as conn:
        conn.execute("UPDATE player_match_light SET assists = 4")
    view, _ = await built(group(db, NOVA, MIKA, stat='assists'))
    assert shown(view).startswith("### ⚔️ Assists: Nova and Mika are even\n")


async def test_nothing_to_compare_leaves_the_rest_open(db):
    nights(db)                              # made-up matches have no clutches
    view, files = await built(group(db, NOVA, MIKA, stat='clutch'))
    assert not files and shown(view).startswith("### ⚔️ Not enough Clutches to compare\n")
    assert len(controls(view)) == 2


async def test_a_name_cannot_break_the_message(db, monkeypatch):
    nights(db)
    monkeypatch.setitem(MEMBERS, NOVA.id, SimpleNamespace(id=NOVA.id, display_name='*N*\U0001f98a', bot=False))
    monkeypatch.setitem(MEMBERS, MIKA.id, SimpleNamespace(id=MIKA.id, display_name='\U0001f98a', bot=False))
    view, _ = await built(group(db, NOVA, MIKA))
    assert '\\*N\\*' in shown(view)
    assert [p.name for p in db.drawn[0].players] == ['N', 'Player 2']


# ---------------------------------------------------------------------------
# Who can't be compared
# ---------------------------------------------------------------------------

async def test_somebody_without_an_account_gets_a_way_to_link(db):
    nights(db)
    view, files = await built(group(db, NOVA, NEW))
    assert not files and "**Remy** hasn't linked" in shown(view)
    assert list(controls(view)) == ['shooty:link']
    # The others don't have to wait for them.
    view, files = await built(group(db, NOVA, NEW, MIKA))
    assert files and "**Remy** hasn't linked" in shown(view) and 'shooty:link' in controls(view)
    assert len(db.drawn[0].players) == 2


async def test_somebody_without_games(db):
    nights(db)
    db.link_valorant_account(KAI.id, 'Kai', 'NA1', KAI.puuid)
    view, files = await built(group(db, NOVA, KAI))
    assert not files and "**Kai** has no ranked games on record yet." in shown(view)
    assert not controls(view)


async def test_somebody_who_left(db):
    nights(db)
    view, _ = await built(group(db, NOVA, GONE))
    assert shown(view) == "**Player** isn't in this server any more."


# ---------------------------------------------------------------------------
# New games
# ---------------------------------------------------------------------------

async def test_only_the_first_look_asks_for_new_games(db):
    nights(db)
    state = group(db, NOVA, MIKA)
    await built(state)
    db.client.sync_light_matches.assert_not_called()
    db.client.schedule_rich_backfill.assert_not_called()
    await built(state, live=True)
    assert db.client.sync_light_matches.await_count == 2
    db.client.schedule_rich_backfill.assert_called_once_with([])


# ---------------------------------------------------------------------------
# The controls
# ---------------------------------------------------------------------------

def asked(values=(), user=NOVA.id, private=False):
    sent = MagicMock(id=5, edit=AsyncMock())
    return MagicMock(user=SimpleNamespace(id=user), guild=GUILD, client=CLIENT, response=AsyncMock(),
                     message=MagicMock(id=7, flags=SimpleNamespace(ephemeral=private),
                                       interaction_metadata=SimpleNamespace(user=SimpleNamespace(id=1))),
                     data={'values': [str(v) for v in values]}, edit_original_response=AsyncMock(),
                     followup=MagicMock(send=AsyncMock(return_value=sent)))


async def restored(item):
    """What a click finds after a restart."""
    known = (*faceoff_view.DYNAMIC_ITEMS, FaceoffButton)
    found = [t for t in known if t.__discord_ui_compiled_template__.fullmatch(item.custom_id)]
    assert found == [type(item)] and len(item.custom_id) <= 100
    return await type(item).from_custom_id(None, None, found[0].__discord_ui_compiled_template__
                                           .fullmatch(item.custom_id))


@pytest.mark.parametrize('kind', [StatSelect, GamesSelect, QuestionSelect, PeopleSelect])
async def test_the_controls_carry_all_of_their_state(kind):
    state = State(10 ** 9, ALWAYS, MATCH_ID, max(STATS, key=len))
    assert (await restored(kind(state))).state == state
    # From a version with things this one doesn't have.
    odd = kind.__discord_ui_compiled_template__.fullmatch(
        kind(state).custom_id.replace(':all:', ':season:').replace('assists', 'aces'))
    assert (await kind.from_custom_id(None, None, odd)).state == State(10 ** 9, NIGHT, MATCH_ID)


async def test_the_result_changes_for_everybody_in_place(db):
    nights(db)
    view, _ = await built(group(db, NOVA, MIKA))
    for part, value, sign in (('stat', 'kd', '⚔️ K/D: '), ('games', LAST, 'last 20 ranked')):
        custom_id = next(i for i in controls(view) if f':faceoff:{part}:' in i)
        kind = {'stat': StatSelect, 'games': GamesSelect}[part]
        select = await kind.from_custom_id(None, None, re.fullmatch(
            kind.__discord_ui_compiled_template__, custom_id))
        click = asked([value], user=KAI.id)         # who isn't in it and didn't ask for it
        await select.callback(click)
        view = click.edit_original_response.call_args.kwargs['view']
        assert sign in shown(view) and not click.followup.send.called
        assert 'shooty:menu:to' not in str(list(controls(view)))
    db.client.sync_light_matches.assert_not_called()


async def test_the_question_under_a_match_and_a_night(db):
    nights(db)
    for games, last, others in ((MATCH, 'yesterday-2', ['Mika']), (NIGHT, 'yesterday-2', ['Mika', 'Juno'])):
        view, _ = await build_question(State(0, games, last), GUILD, CLIENT, NOVA.id)
        stat, people = controls(view).values()
        assert [o['label'] for o in people['options']] == others and people['min_values'] == 1
        assert people['max_values'] == len(others)
        assert [o['value'] for o in stat['options']] == ['all', *STATS]
    # Who wasn't there picks both sides.
    view, _ = await build_question(State(0, NIGHT, 'yesterday-2'), GUILD, CLIENT, KAI.id)
    people = list(controls(view).values())[1]
    assert (people['min_values'], people['max_values']) == (2, 3) and len(people['options']) == 3
    view, _ = await build_question(State(0, NIGHT, 'gone'), GUILD, CLIENT, NOVA.id)
    assert 'nobody to compare' in shown(view) and not controls(view)


async def test_no_more_than_five(db, monkeypatch):
    crowd = {n: SimpleNamespace(id=n, display_name=f'P{n}', bot=False) for n in range(1, 9)}
    monkeypatch.setattr(faceoff_view, '_people', lambda state, guild: tuple(crowd))
    guild = SimpleNamespace(id=1, get_member=crowd.get)
    for viewer, most in ((1, 4), (99, 5)):
        view, _ = await build_question(State(0, NIGHT, 'm'), guild, CLIENT, viewer)
        assert list(controls(view).values())[1]['max_values'] == most


async def test_picking_a_stat_and_then_people_posts_it_for_all(db):
    nights(db)
    click = asked(['hs'], private=True)
    await QuestionSelect(State(0, NIGHT, 'yesterday-2')).callback(click)
    view = click.edit_original_response.call_args.kwargs['view']
    custom_id = list(controls(view))[1]
    assert ':hs:' in custom_id
    select = await PeopleSelect.from_custom_id(None, None, re.fullmatch(
        PeopleSelect.__discord_ui_compiled_template__, custom_id))
    click = asked([JUNO.id], private=True)
    await select.callback(click)
    sent = click.followup.send.await_args.kwargs
    assert 'ephemeral' not in sent and '⚔️ Headshots: ' in shown(sent['view'])
    assert '2 games together' in shown(sent['view'])
    assert {p.name for p in db.drawn[-1].players} == {'Nova', 'Juno'}
    # Somebody who wasn't there isn't put in it.
    click = asked([JUNO.id, MIKA.id], user=KAI.id, private=True)
    await select.callback(click)
    assert {p.name for p in db.drawn[-1].players} == {'Mika', 'Juno'}
    db.client.sync_light_matches.assert_not_called()


async def test_trouble_is_told_to_whoever_asked(db, monkeypatch):
    monkeypatch.setattr(faceoff_view, 'build_faceoff', AsyncMock(side_effect=OSError('disk')))
    click = asked([JUNO.id], private=True)
    await PeopleSelect(State(0, NIGHT, 'm')).callback(click)
    click.followup.send.assert_awaited_once_with(
        "Couldn't draw that just now. Try again in a moment.", ephemeral=True)


async def test_the_menu_shows_it_in_private_and_can_post_it(db):
    nights(db)
    live, saved = page_builders(NOVA.id, MIKA.id, '', GUILD, CLIENT)      # as old buttons have it
    view, _ = await saved()
    page, player, state = view.place
    assert (page, player) == ('versus', MIKA.id) and state.startswith(f'{NIGHT}:yesterday-2:all:')
    switched = state.replace(':all:', ':kd:')
    view, _ = await page_builders(NOVA.id, MIKA.id, switched, GUILD, CLIENT)[0]()
    assert '⚔️ K/D: ' in shown(view) and view.place == Place('versus', MIKA.id, switched)


# ---------------------------------------------------------------------------
# The command
# ---------------------------------------------------------------------------

async def command(*people, user=NOVA.id, **options):
    cog, click = FaceoffCommands(MagicMock()), asked(user=user)
    await FaceoffCommands.faceoff.callback(cog, click, *(MEMBERS[getattr(p, 'id', p)] for p in people),
                                           **options)
    return click


async def test_one_name_is_me_against_them_and_more_are_just_them(db):
    nights(db)
    await command(MIKA)
    assert {p.name for p in db.drawn[-1].players} == {'Nova', 'Mika'}
    await command(MIKA, JUNO, stat='adr', games=LAST)
    assert {p.name for p in db.drawn[-1].players} == {'Mika', 'Juno'}
    assert db.drawn[-1].bouts[0].stat.key == 'adr'
    await command(MIKA, JUNO, NOVA, JUNO)
    assert len(db.drawn[-1].players) == 3


async def test_nobody_faces_themselves(db):
    click = await command(NOVA)
    said = click.response.send_message.await_args
    assert 'always a tie' in said.args[0] and said.kwargs['ephemeral'] and not db.drawn


def test_what_the_command_offers():
    options = {p.name: p for p in FaceoffCommands.faceoff.parameters}
    assert [n for n, p in options.items() if n.startswith('player')] == [
        'player', 'player2', 'player3', 'player4', 'player5']
    assert [n for n, p in options.items() if p.required] == ['player']
    assert [c.value for c in options['stat'].choices] == ['all', *STATS]
    assert [c.value for c in options['games'].choices] == [NIGHT, MATCH, LAST, ALWAYS]
    assert FaceoffCommands.faceoff.guild_only


async def test_the_button_asks_in_private():
    cog = SimpleNamespace(ask=AsyncMock())
    click = SimpleNamespace(client=SimpleNamespace(get_cog={'FaceoffCommands': cog}.get))
    await (await restored(FaceoffButton(MATCH, MATCH_ID))).callback(click)
    cog.ask.assert_awaited_once_with(click, MATCH, MATCH_ID)

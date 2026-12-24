"""The brief of a map: from saved games and files on disk, and from nothing else."""

import asyncio
from io import BytesIO
from types import SimpleNamespace

import pytest
from PIL import Image

import chart_runtime
import config
import map_brief
import map_card
import replay_store
from database import DatabaseManager
from map_facts import ATTACK, CAREFUL, DEFENSE, FIGHT, PLANT
from tests import maps
from vstats import Everyone

ME, YOU, OTHER = (SimpleNamespace(id=n) for n in (1, 2, 3))


@pytest.fixture
def db(tmp_path):
    return DatabaseManager(str(tmp_path / 'maps.db'))


@pytest.fixture
def everyone(tmp_path, monkeypatch):
    monkeypatch.setattr(config, 'VSTATS', True)
    return Everyone(tmp_path / 'vstats.json')


@pytest.fixture
def played(db, everyone, monkeypatch):
    """Six games of two people, and all there is on the site."""
    maps.stand_in(monkeypatch, db, maps.rich(everyone))
    maps.save(db, [maps.usual()] * 6)


def size(picture):
    return Image.open(BytesIO(picture)).size


async def test_the_brief_of_a_map(played):
    brief = await map_brief.build(maps.NAME, [ME, YOU, OTHER], None)
    assert [(line.kind, line.side) for line in brief.lines] == [
        (PLANT, ATTACK), (CAREFUL, ATTACK), (FIGHT, DEFENSE)]
    assert brief.in_words() == (
        "**Testmap: 6 of 6 won together**\n"
        "Attack: Plant A here. 80% won, rest of A 70%. 0 of your 12 A plants.\n"
        "Attack: Careful in A Main. 12 of 12 early deaths. 12 shot from A Site.\n"
        "Defense: Hold A Site. Most fights there are won. 12 of 12 in your games.")
    assert brief.alt == brief.in_words().replace('**', '') and len(brief.alt) <= 1024
    files = brief.file(), brief.file()
    assert files[0].fp is not files[1].fp                       # one for every message
    assert size(files[0].fp.read()) == (1620, 945)


async def test_games_alone_or_with_strangers_are_not_the_squads(db, everyone, monkeypatch):
    maps.stand_in(monkeypatch, db, maps.rich(everyone))
    maps.save(db, [maps.replay([('red',)] * 4, squad=('me',))] * 3 + [maps.usual()])
    assert (await map_brief.build(maps.NAME, [ME, YOU], None)).title == "Testmap: 1 of 1 won together"
    assert (await map_brief.build(maps.NAME, [ME], None)).title == "Testmap: 4 of 4 won"


async def test_there_is_none_when_there_is_nothing_to_say(db, everyone, monkeypatch):
    maps.stand_in(monkeypatch, db, everyone)
    assert await map_brief.build(maps.NAME, [ME, YOU], None) is None       # nobody has an account
    maps.save(db, [maps.replay([('red',)] * 4)])
    assert await map_brief.build(maps.NAME, [ME, YOU], None) is None       # a game without anything in it
    assert await map_brief.build('Elsewhere', [ME, YOU], None) is None     # a map nobody knows


async def test_a_map_we_never_played_has_one_from_everybody(db, everyone, monkeypatch):
    maps.stand_in(monkeypatch, db, maps.rich(everyone))
    maps.save(db, [maps.replay([('red',)] * 4, name='Elsewhere')])
    brief = await map_brief.build(maps.NAME, [ME, YOU], None)
    assert brief.title == "Testmap: No games there yet"
    assert [line.title for line in brief.lines] == ['Plant A here', 'Careful in A Main', 'Hold A Site']


async def test_without_the_site_it_is_about_us_alone(db, everyone, monkeypatch):
    maps.stand_in(monkeypatch, db, everyone)
    maps.save(db, [maps.usual()] * 6)
    brief = await map_brief.build(maps.NAME, [ME, YOU], None)
    assert [line.title for line in brief.lines] == [
        'You plant here the most', 'Careful in A Main', 'Early fights in A Site']
    assert not any(line.everybody for line in brief.lines)


async def test_each_side_has_its_plan(played):
    found = map_brief.known(maps.NAME, ['me', 'you'], 2)
    attack, defense = [await map_brief.draw_side(found, side) for side in (ATTACK, DEFENSE)]
    assert [line.kind for line in attack.lines] == [PLANT, FIGHT, CAREFUL]
    assert attack.title == 'Testmap: 67% of 18 rounds won' and {line.side for line in defense.lines} == {DEFENSE}


def test_how_good_we_are_decides_whom_we_are_compared_with(db, everyone, monkeypatch):
    maps.stand_in(monkeypatch, db, everyone)
    maps.save(db, [maps.replay([('red',)] * 2, rank=rank) for rank in
                   ('Silver 1', 'Ascendant 1', 'Immortal 2', 'Unrated')])
    assert map_brief.tier(['me', 'you']) == 'high' and map_brief.tier(['nobody']) == 'mid'


# --- Getting the numbers ----------------------------------------------------------

@pytest.fixture
def web(db, everyone, monkeypatch):
    files, asked = maps.site(), []

    def get(path):
        asked.append(path)
        return files[path]
    everyone._get, everyone._sleep = get, lambda seconds: None
    maps.stand_in(monkeypatch, db, everyone)
    monkeypatch.setattr(replay_store, 'newest_act', lambda db: maps.ACT)
    maps.save(db, [maps.usual()])
    return asked


async def test_only_maps_that_are_played_are_asked_for(web, everyone):
    await map_brief.keep_fresh()
    assert len(web) == 12 and everyone.plants(maps.CODE, 'mid')
    await map_brief.keep_fresh()
    assert len(web) == 12


async def test_a_loading_map_gets_what_is_missing(web):
    await map_brief.warm(['Elsewhere'])
    assert len(web) == 6 and not any(maps.CODE in path for path in web)
    await map_brief.warm([maps.NAME, maps.NAME])
    assert len(web) == 12


async def test_a_brief_asks_nobody(web):
    await map_brief.build(maps.NAME, [ME, YOU], None)
    assert web == []


async def test_warming_never_raises(web, db, monkeypatch):
    monkeypatch.setattr(replay_store, 'newest_act', lambda db: None)
    await map_brief.warm([maps.NAME])                       # no match says which act it is
    assert web == []
    monkeypatch.setattr(db, 'get_linked_puuids', lambda: 1 / 0)
    await map_brief.warm([maps.NAME])


async def test_nobody_linked_is_no_reason_to_ask(web, db, monkeypatch):
    monkeypatch.setattr(db, 'get_linked_puuids', set)
    await map_brief.warm([maps.NAME])
    await map_brief.keep_fresh()
    assert web == []


# --- Looking back -----------------------------------------------------------------

@pytest.fixture
def drawn(monkeypatch):
    """The pictures that were asked for, as what is on them."""
    seen, draw = [], map_card.render_match

    def render(match, ground):
        seen.append(match)
        return draw(match, ground)
    monkeypatch.setattr(map_card, 'render_match', render)
    monkeypatch.setattr(chart_runtime, '_pngs', chart_runtime.OrderedDict())   # none from before
    monkeypatch.setattr(chart_runtime, '_png_bytes', 0)
    return seen


async def test_a_match_is_set_against_what_is_usual(played, drawn):
    picture = await map_brief.look_back(maps.usual(), 'red')
    assert size(picture.getvalue()) == (1620, 945)
    (ours, (a, b)), (theirs, (defended,)) = drawn[0].planted
    assert (ours, a.name, a.rounds) == ('We planted', 'A', ((1, True), (2, True)))
    assert a.usual == pytest.approx(.72) and (b.name, b.rounds) == ('B', ((3, False),))
    assert (theirs, defended.rounds) == ('They planted', ((4, False),))
    assert defended.usual == pytest.approx(1 - .68)
    # Everybody on the team counts, and of the first ten seconds only
    assert drawn[0].early == ('3 in the first 10 seconds', '2 in A Main')


async def test_a_match_without_a_plant_or_the_site(db, everyone, monkeypatch, drawn):
    maps.stand_in(monkeypatch, db, everyone)
    await map_brief.look_back(maps.replay([('red',), ('blue',)]), 'red')
    assert drawn[0].planted == (('We planted', ()), ('They planted', ()))
    assert drawn[0].early == ('None in the first 10 seconds',)
    await map_brief.look_back(maps.usual(), 'blue')
    assert all(site.usual is None for _, sites in drawn[1].planted for site in sites)
    with pytest.raises(LookupError):
        await map_brief.look_back({**maps.usual(), 'map': 'Elsewhere'}, 'red')


# --- What is saved ----------------------------------------------------------------

def test_which_matches_were_played_together(db):
    maps.save(db, [maps.usual(), maps.replay([('red',)] * 2, squad=('me', *'abcd', 'you')),
                   maps.replay([('red',)] * 2, name='Elsewhere')])
    assert replay_store.played(db, ['me', 'you'], 2) == [
        ('testmap-2', 'Elsewhere'), ('testmap-0', 'Testmap')]           # not against each other
    assert [match_id for match_id, _ in replay_store.played(db, ['me'])] == [
        'testmap-2', 'testmap-1', 'testmap-0']
    assert replay_store.newest_act(db) is None


def test_a_match_with_two_of_us_on_either_team_is_one_match(db):
    maps.save(db, [maps.usual(), maps.replay([('red',)] * 2, squad=('me', 'you', *'abc', 'him', 'her'))])
    assert replay_store.played(db, ['me', 'you', 'him', 'her'], 2) == [
        ('testmap-1', 'Testmap'), ('testmap-0', 'Testmap')]


async def test_the_numbers_are_looked_after_once_a_day(monkeypatch):
    from handlers import map_numbers
    calls = []

    async def keep_fresh():
        calls.append(1)
        raise OSError('disk')
    monkeypatch.setattr(map_brief, 'keep_fresh', keep_fresh)
    monkeypatch.setattr(map_numbers, '_SETTLE_SECONDS', 0)

    async def ready():
        pass
    cog = map_numbers.MapNumbers(SimpleNamespace(wait_until_ready=ready))
    await cog.cog_load()
    while not calls:
        await asyncio.sleep(.01)
    await asyncio.sleep(.01)
    assert cog.keep_fresh.is_running() and cog.keep_fresh.hours == 24       # it goes on tomorrow
    await cog.cog_unload()

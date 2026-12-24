"""What is read from vstats.gg, and how rarely it is asked."""

import base64
import io
import json
import logging
from urllib.error import HTTPError

import numpy as np
import pytest
from PIL import Image

import config
import vstats
from tests import maps
from vstats import DAY, FRESH, GENERAL, Everyone, about

NOW = 1_800_000_000
EVERYTHING = [*GENERAL, *about(maps.CODE, 'mid', maps.art)]


@pytest.fixture
def clock(monkeypatch):
    now = [NOW]
    monkeypatch.setattr(vstats.time, 'time', lambda: now[0])
    monkeypatch.setattr(config, 'VSTATS', True)
    return now


@pytest.fixture
def web(clock, tmp_path):
    """The site, what was asked of it, and somebody who asks."""
    class Web:
        files, asked, slept = maps.site(), [], []

        def get(self, path):
            self.asked.append(path)
            found = self.files.get(path)
            if isinstance(found, Exception):
                raise found
            if found is None:
                raise HTTPError(path, 404, 'gone', {}, None)
            return found

        def everyone(self):
            return Everyone(tmp_path / 'vstats.json', self.get, self.slept.append)
    return Web()


# --- Reading ----------------------------------------------------------------------

def test_ranks_belong_to_the_groups_of_the_heat_maps():
    assert [vstats.tier_of(rank) for rank in ('Silver 3', 'Gold 1', 'Ascendant 2', 'Radiant')] == [
        'low', 'mid', 'high', 'high']
    assert vstats.tier_of('Unrated') is vstats.tier_of(None) is None
    assert vstats.code_of('/Game/Maps/Rook/Rook') == 'Rook'


def test_ranks_of_a_group_are_added_up_by_how_much_they_play():
    data = maps.rows({'r': 13, 'm': 'x/Made', 'ro': 30_000, 'a_wr': 50},
                     {'r': 19, 'm': 'x/Made', 'ro': 10_000, 'a_wr': 46},
                     {'r': 27, 'm': 'x/Made', 'ro': 500, 'a_wr': 90},        # too few to say
                     {'r': 0, 'm': 'x/Made', 'ro': 90_000, 'a_wr': 1})       # not a rank
    assert vstats.read_maps(data) == {'mid': {'Made': pytest.approx(.49)}}


def test_the_spots_of_a_site_are_part_of_it():
    found = vstats.read_plants(maps.plants(A=(2000, 60), A0=(6000, 80), B1=(2000, 50)))['mid']
    share, after, spots = found['A']
    assert (share, after) == pytest.approx((.8, .75)) and spots == {'0': pytest.approx([.75, .8])}
    assert found['B'][:2] == pytest.approx([.2, .5])


def test_agents_count_against_teams_without_them():
    data = maps.rows({'r': 13, 'a': 'ID-Jett', 'm': 8000, 'nm': 4000, 'nwr': 55, 'ro': 80_000},
                     {'r': 13, 'a': 'ID-Omen', 'm': 2000, 'nm': 1500, 'nwr': 60, 'ro': 20_000})
    assert vstats.read_agents(data) == {'mid': {'id-jett': pytest.approx([.55, 4])}}
    casts = maps.rows({'r': 13, 'a': 'id-jett', 'c': 300_000}, {'r': 13, 'a': 'id-omen', 'c': 5})
    # 80,000 rounds in the 4,000 games without the same agent on the other side, so twice that
    assert vstats.read_casts(data, casts) == {'mid': {'id-jett': pytest.approx(300 / 160),
                                                      'id-omen': pytest.approx(5 / (40_000 / 1.5))}}


@pytest.mark.parametrize('read, data', [
    (vstats.read_maps, maps.rows()), (vstats.read_plants, maps.plants(A=(10, 50))),
    (vstats.read_agents, maps.rows({'r': 13, 'a': 'x', 'm': 9, 'nm': 5, 'nwr': 50, 'ro': 9})),
    (vstats.read_maps, b'<html>'), (vstats.read_plants, maps.rows({'r': 13}))])
def test_what_says_too_little_or_nothing_is_not_taken(read, data):
    with pytest.raises(Exception):
        read(data)


def test_a_heat_map_is_read_from_its_colours():
    data = maps.heat([(400, 200, 40, 240), (700, 700, 40, 90)])
    values = np.asarray(Image.open(io.BytesIO(base64.b64decode(vstats.read_falls(data, maps.art())))))
    assert values.shape == (vstats.CELLS,) * 2
    assert abs(int(values[50, 100]) - 240) <= 4 and abs(int(values[175, 175]) - 90) <= 4
    assert not values[:40].any() and not values[100:160].any()


def test_good_spots_are_the_red_ones_the_best_first():
    data = maps.heat([(300, 300, 24, 230), (600, 600, 40, 230), (800, 300, 40, 20)], 'seismic')
    best, second = vstats.read_holds(data, maps.art())
    assert best[0] > second[0] > .1 and best[0] + second[0] == pytest.approx(1, abs=.05)
    middle = [np.mean(spot[1][k::2]) * 4 + 2 for spot in (best, second) for k in (0, 1)]
    assert middle == pytest.approx([600, 600, 300, 300], abs=4)


@pytest.mark.parametrize('read, data', [
    (vstats.read_falls, maps.heat([(400, 200, 40, 200)], size=512)),        # another size
    (vstats.read_falls, maps.heat([])),                                     # nothing on it
    (vstats.read_falls, maps.heat([(500, 500, 400, 200)])),                 # all of it
    (vstats.read_holds, maps.heat([])), (vstats.read_holds, maps.heat([(300, 300, 40, 230)], 'seismic'))])
def test_other_pictures_are_no_heat_maps(read, data):
    with pytest.raises(ValueError):
        read(data, maps.art())


def test_the_spots_are_in_the_script_of_a_page():
    files = maps.site()
    found = vstats.find_spots(files.__getitem__)
    assert found[maps.CODE] == {name: list(at) for name, at in maps.SPOTS.items()}


@pytest.mark.parametrize('path, now', [
    ('/', b'<html>'), ('/assets/index-Ab_1.js', b'nothing'),
    ('/assets/PlantsTierlist-Cd-2.js', maps.script(codes=[maps.CODE]))])
def test_a_page_that_changed_has_no_spots(path, now):
    with pytest.raises(ValueError):
        vstats.find_spots({**maps.site(), path: now}.__getitem__)


# --- Asking -----------------------------------------------------------------------

def test_everything_is_asked_for_once_and_kept(web, clock):
    everyone = web.everyone()
    assert everyone.refresh(maps.ACT, EVERYTHING) == len(web.asked) == len(set(web.asked)) == 12
    assert set(web.asked) == set(web.files)
    assert web.slept == [vstats.PAUSE] * 11                 # none before the first
    clock[0] += DAY
    again = web.everyone()                                  # after a restart
    assert again.refresh(maps.ACT, EVERYTHING) == 0 and len(web.asked) == 12
    assert again.attack(maps.CODE, 'mid') == pytest.approx(.48)
    assert again.plants(maps.CODE, 'mid')['A'][1] == pytest.approx(.72)
    assert again.spots(maps.CODE)['A0'] == [900, 900] and again.spots('Other') == {}
    assert len(again.holds(maps.CODE, 'attack', 'mid')) == 1
    assert again.agents(maps.CODE, 'mid')['id-sage'][0] == pytest.approx(.53)
    assert again.casts('mid')['id-omen'] == pytest.approx(1.5)
    assert Image.open(io.BytesIO(again.falls(maps.CODE, 'attack', 'mid'))).size == (vstats.CELLS,) * 2


def test_nothing_is_known_about_others():
    nobody = Everyone('/nowhere/at/all')
    assert nobody.attack('Made', 'mid') is None and nobody.falls('Made', 'attack', 'mid') is None
    assert nobody.plants('Made', 'mid') == nobody.agents('Made', 'mid') == nobody.casts('mid') == {}
    assert nobody.holds('Made', 'attack', 'mid') == []


def test_what_is_old_comes_anew_a_few_at_a_time(web, clock):
    everyone = web.everyone()
    maps_played = [w for code in ('Made', 'B1', 'C1') for w in about(code, 'mid', maps.art)]
    web.files.update({path.replace('/Made/', f'/{code}/'): data for path, data in maps.site().items()
                      for code in ('B1', 'C1')})
    everyone.refresh(maps.ACT, maps_played)
    first = len(web.asked)
    assert first == 18
    clock[0] += FRESH + 1
    assert everyone.refresh(maps.ACT, maps_played, renew=False) == 0        # a game is loading
    assert everyone.refresh(maps.ACT, maps_played) == vstats.RENEWED
    clock[0] += DAY
    everyone.refresh(maps.ACT, maps_played)
    clock[0] += DAY
    everyone.refresh(maps.ACT, maps_played)
    assert sorted(web.asked[first:]) == sorted(web.asked[:first])


def test_a_file_that_is_gone_is_not_asked_for_again_that_day(web, clock, caplog):
    gone = f'/statistics/{maps.ACT}/ALL/{maps.CODE}/agent.json.gz'
    data = web.files.pop(gone)
    everyone = web.everyone()
    with caplog.at_level(logging.WARNING):
        assert everyone.refresh(maps.ACT, EVERYTHING) == 12
    assert len(caplog.records) == 1 and 'agents:Made' in caplog.text
    assert everyone.plants(maps.CODE, 'mid') and not everyone.agents(maps.CODE, 'mid')
    clock[0] += DAY - 60
    assert everyone.refresh(maps.ACT, EVERYTHING) == 0
    clock[0] += 120
    web.files[gone] = data
    assert everyone.refresh(maps.ACT, EVERYTHING) == 1 and everyone.agents(maps.CODE, 'mid')


def test_a_map_that_is_no_longer_played_keeps_nobody_waiting(web, clock, caplog):
    everyone = web.everyone()
    both = [*GENERAL, *about('Gone', 'mid', maps.art), *about(maps.CODE, 'mid', maps.art)]
    with caplog.at_level(logging.WARNING):
        assert everyone.refresh(maps.ACT, both) == 12
    assert everyone.plants(maps.CODE, 'mid') and not caplog.records
    assert not any('Gone' in path for path in web.asked)


def test_another_act_has_its_own_list_of_maps(web, clock):
    everyone = web.everyone()
    everyone.refresh(maps.ACT, EVERYTHING)
    del web.asked[:]
    clock[0] += DAY
    web.files = {path.replace(maps.ACT, 'act-2').replace(maps.CODE, 'Newer'): data
                 for path, data in maps.site().items()}
    web.files['/statistics/act-2/ALL/maps.json.gz'] = maps.rows(
        {'r': 13, 'm': '/Game/Maps/Newer/Newer', 'ro': 50_000, 'a_wr': 52})
    everyone.refresh('act-2', [*EVERYTHING, *about('Newer', 'mid', maps.art)])
    assert web.asked[0] == '/statistics/act-2/ALL/maps.json.gz' and len(web.asked) == 7
    assert everyone.plants('Newer', 'mid') and everyone.plants(maps.CODE, 'mid')    # as it was
    clock[0] += FRESH + DAY
    everyone.refresh('act-2', EVERYTHING)
    assert not any(f'/{maps.CODE}/' in path for path in web.asked)


@pytest.mark.parametrize('problem', [HTTPError('/', 403, 'no', {}, None), HTTPError('/', 429, 'slow', {}, None),
                                     HTTPError('/', 503, 'down', {}, None), OSError('no network'),
                                     TimeoutError()])
def test_a_site_that_refuses_is_left_alone_for_a_day(web, clock, caplog, problem):
    everyone = web.everyone()
    everyone.refresh(maps.ACT, EVERYTHING[:2])
    known, web.files = len(web.asked), dict.fromkeys(web.files, problem)
    with caplog.at_level(logging.WARNING):
        assert everyone.refresh(maps.ACT, EVERYTHING) == 1
        for _ in range(3):
            assert web.everyone().refresh(maps.ACT, EVERYTHING) == 0
    assert len(web.asked) == known + 1 and len(caplog.records) == 1
    assert everyone.attack(maps.CODE, 'mid')                # what was known still is
    clock[0] += DAY + 1
    assert everyone.refresh(maps.ACT, EVERYTHING) == 1


def test_a_site_that_changed_is_given_up_on(web, caplog):
    web.files = dict.fromkeys(web.files, b'<html>Welcome to our new page</html>')
    with caplog.at_level(logging.WARNING):
        assert web.everyone().refresh(maps.ACT, EVERYTHING) == 4
        assert web.everyone().refresh(maps.ACT, EVERYTHING) == 0
    assert len(caplog.records) == 1


def test_it_can_be_turned_off(web, monkeypatch):
    monkeypatch.setattr(config, 'VSTATS', False)
    assert web.everyone().refresh(maps.ACT, EVERYTHING) == 0 and web.asked == []


@pytest.mark.parametrize('kept', ['', '[]', '{"version": 0}', json.dumps({'version': vstats.VERSION})])
def test_a_broken_file_starts_over(web, tmp_path, kept):
    (tmp_path / 'vstats.json').write_text(kept)
    everyone = web.everyone()
    assert everyone.plants(maps.CODE, 'mid') == {}
    assert everyone.refresh(maps.ACT, EVERYTHING) == 12 and everyone.plants(maps.CODE, 'mid')


def test_without_room_on_the_disk_it_is_still_known(web, monkeypatch, caplog):
    everyone = web.everyone()
    monkeypatch.setattr(vstats.os, 'replace', lambda *a: (_ for _ in ()).throw(OSError('full')))
    everyone.refresh(maps.ACT, EVERYTHING[:2])
    assert everyone.attack(maps.CODE, 'mid') and "Couldn't keep" in caplog.text
    assert list(everyone.path.parent.iterdir()) == []


def test_what_is_asked_names_nobody():
    assert vstats.HEADERS == {'User-Agent': 'Mozilla/5.0 (compatible; stats-reader/1.0)'}


def test_a_file_that_never_ends_is_not_read(monkeypatch):
    monkeypatch.setattr(vstats, 'urlopen', lambda request, timeout: io.BytesIO(bytes(vstats.MAX_BYTES + 5)))
    with pytest.raises(ValueError):
        vstats._get('/x')

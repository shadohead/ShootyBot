"""The paintings and portraits behind a match card: fetched, shrunk and kept."""

import io
import json
from concurrent.futures import ThreadPoolExecutor

from PIL import Image

from replay_assets import PORTRAIT_PIXELS, SPLASH_PIXELS, Assets

UUID = '0' * 8 + '-0000-0000-0000-' + '0' * 12
HOST = 'https://media.valorant-api.com/'
SCALE = {'xMultiplier': 1e-4, 'yMultiplier': -1e-4, 'xScalarToAdd': .5, 'yScalarToAdd': .5}


def api(calls, host=HOST, **missing):
    painting = {'splash.png': (1920, 1080), 'full.png': (1000, 2000)}

    def get(url, limit):
        calls.append(url)
        if '/v1/' in url:
            item = {'uuid': UUID, 'displayIcon': HOST + 'i.png'}
            if 'maps' in url:
                item.update(SCALE, displayName='Sunset', splash=host + 'splash.png')
            elif 'agents' in url:
                item.update(displayName='KAY/O', displayIconSmall=HOST + 'a.png',
                            fullPortrait=host + 'full.png')
            else:
                item.update(displayName='Vandal', killStreamIcon=HOST + 'w.png')
            item.update({k: v for k, v in missing.items() if k in item})
            return json.dumps({'data': [item]}).encode()
        out = io.BytesIO()
        Image.new('RGBA', painting.get(url.rsplit('/', 1)[1], (8, 8)), (1, 2, 3, 255)).save(out, 'PNG')
        return out.getvalue()
    return get


def test_large_pictures_are_shrunk_without_changing_their_shape(tmp_path):
    calls = []
    art = Assets(tmp_path, api(calls))
    assert art.map_splash('sunset').size == (1080, 608) == SPLASH_PIXELS
    assert art.agent_portrait('kay/o').size == (450, 900) and max(PORTRAIT_PIXELS) == 900
    asked = len(calls)
    assert art.map_splash('Sunset') and art.agent_portrait('KAY/O')
    assert len(calls) == asked                              # the second time from the folder
    assert not art._images                                  # and not kept in memory


def test_pictures_that_do_not_exist_are_done_without(tmp_path):
    art = Assets(tmp_path, api([], splash=None, fullPortrait=None))
    assert art.map_splash('Sunset') is None and art.agent_portrait('KAY/O') is None
    assert art.map_splash('Newmap') is None and art.map_splash(None) is None
    assert art.agent_icon('KAY/O') and art.map_art('Sunset')    # these don't depend on them


def test_large_pictures_only_come_from_the_expected_host(tmp_path):
    calls = []
    art = Assets(tmp_path, api(calls, 'https://example.com/'))
    assert art.map_splash('Sunset') is None and art.agent_portrait('KAY/O') is None
    assert not any('example.com' in url for url in calls)


def test_an_index_saved_before_there_were_paintings_is_replaced(tmp_path):
    (tmp_path / 'index.json').write_text(json.dumps({
        'version': 2, 'maps': {'sunset': dict(SCALE, uuid=UUID, url=HOST + 'i.png')},
        'agents': {}, 'weapons': {}, 'armour': {}}))
    assert Assets(tmp_path, api([])).map_splash('Sunset')


def test_a_portrait_is_kept_without_the_empty_part_around_it(tmp_path):
    """So that all of its pixels are the agent's, however much room Riot left."""
    figure = Image.new('RGBA', (1000, 2000), (0, 0, 0, 0))
    figure.paste((9, 9, 9, 255), (400, 1000, 600, 2000))
    out = io.BytesIO()
    figure.save(out, 'PNG')
    plain = api([])
    art = Assets(tmp_path, lambda url, limit: out.getvalue() if 'full' in url else plain(url, limit))
    kept = art.agent_portrait('KAY/O')
    assert kept.size == (180, 900) and kept.getchannel('A').getextrema()[0] == 255


def test_many_pictures_at_once_ask_for_the_index_once(tmp_path):
    calls = []
    art = Assets(tmp_path, api(calls))
    with ThreadPoolExecutor(8) as pool:
        found = list(pool.map(lambda load: load('KAY/O'), [art.agent_portrait, art.agent_icon] * 4))
    assert all(found) and len([url for url in calls if '/v1/' in url]) == len(
        {url for url in calls if '/v1/' in url})

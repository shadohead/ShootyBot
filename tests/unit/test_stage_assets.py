"""The files that 3D replays are drawn from: which, from where, and what is made of them."""

import base64
import fcntl
import os
import struct

import pytest

import stage_assets
from stage_assets import StageAssets, blob, chosen, listing, motion
from stage_maps import MAPS

CODE = ('x=1,Zw=["root","spine"],vw={parents:[-1,0],t:[[0,0,0],[0,.5,-.25]],q:[[0,0,0,1],[0,0,0,1]]},'
        'PD=["spine"],MC={idle:__aimB(0,4)},go={run:{t:__aimB(4,4)}},'
        'TQ={run:{frames:2,duration:.5,ground:3.1,track:"run",note:"x}"}},'
        'fD={jett:{code:"Wushu",verts:1,tris:2,bin:"a.bin",albedo:"a.jpg",layout:[1],extra:9}},'
        'Uo={vandal:{at:__aimB(0,8)},phantom:{}};')
DATA = struct.pack('<ff', 1.5, 2.5)


@pytest.fixture
def stage(tmp_path, monkeypatch):
    """A list with one map of two files and what every map needs, and a stand-in for GitHub."""
    there = {'maps/triad.glb': b'the map', 'maps/triad.collision.json': b'{}', 'maps/ascent.glb': b'another',
             'guns/vandal.bin': b'a gun', 'code/CnrSARj_.js': CODE.encode(), 'code/CnrSARj_.models.bin': DATA}
    files = {name: stage_assets.Source(f'app/{name}', len(data), blob(data)) for name, data in there.items()}
    monkeypatch.setattr(stage_assets, 'listing', lambda: {'commit': 'abc', 'files': files})

    class Stage:
        asked, content = [], dict(there)

        @staticmethod
        def get(url, limit):
            Stage.asked.append(url)
            assert url.startswith('https://raw.githubusercontent.com/unkwsr/open-aim/abc/app/')
            return Stage.content[url.split('/abc/app/')[1]]
        assets = StageAssets(tmp_path / 'stage', get=get.__func__)
    return Stage


def test_a_map_is_fetched_once_with_what_every_map_needs(stage):
    assert stage.assets.ready('triad') and len(stage.asked) == 5
    assert not (stage.assets.folder / 'maps/ascent.glb').exists()
    assert (stage.assets.folder / 'maps/triad.glb').read_bytes() == b'the map'
    assert (stage.assets.folder / 'motion.json').exists()
    assert stage.assets.ready('triad') and len(stage.asked) == 5
    assert stage.assets.ready('ascent') and len(stage.asked) == 6
    assert not stage.assets.ready('nowhere')
    assert not list(stage.assets.folder.rglob('.part-*'))


def test_a_file_that_is_not_what_it_should_be_is_not_used(stage, monkeypatch):
    stage.content['maps/triad.glb'] = b'the mob'
    assert not stage.assets.ready('triad') and not (stage.assets.folder / 'maps/triad.glb').exists()
    asked = len(stage.asked)
    stage.content['maps/triad.glb'] = b'the map'
    assert not stage.assets.ready('triad') and len(stage.asked) == asked        # not again right away
    monkeypatch.setattr(stage_assets, 'RETRY_SECONDS', 0)
    assert stage.assets.ready('triad')


def test_two_workers_do_not_fetch_the_same_files(stage):
    stage.assets.folder.mkdir(parents=True)
    with open(stage.assets.folder / '.lock', 'w') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        with open(stage.assets.folder / '.lock', 'w') as other, pytest.raises(BlockingIOError):
            fcntl.flock(other, fcntl.LOCK_EX | fcntl.LOCK_NB)
    get = stage.assets._get

    def while_locked(url, limit):
        with open(stage.assets.folder / '.lock', 'w') as other, pytest.raises(BlockingIOError):
            fcntl.flock(other, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return get(url, limit)
    stage.assets._get = while_locked
    assert stage.assets.ready('triad')


def test_how_agents_move_is_read_out_of_the_script():
    found = motion(CODE, DATA)
    assert found['bones'] == ['root', 'spine'] and found['bind']['t'][1] == [0, .5, -.25]
    assert base64.b64decode(found['poses']['idle']) == DATA[:4]
    assert base64.b64decode(found['tracks']['run']['t']) == DATA[4:]
    assert found['clips'] == {'run': {'frames': 2, 'duration': .5, 'ground': 3.1, 'track': 'run'}}
    assert found['agents']['jett'] == {'code': 'Wushu', 'verts': 1, 'tris': 2, 'bin': 'a.bin', 'albedo': 'a.jpg',
                                       'layout': [1]}


def test_the_list_has_all_of_every_map_and_nothing_else():
    found = listing()
    assert len(found['commit']) == 40
    for name, stage_map in MAPS.items():
        kinds = {n.split('.', 1)[1] for n in found['files'] if n.startswith(f'maps/{stage_map.file}.')}
        assert {'glb', 'collision.json', 'lightmaps.json'} <= kinds, name
    assert {n.split('/')[0] for n in found['files']} == {'maps', 'agents', 'guns', 'hands', 'code'}
    assert {n.split('/')[1].split('.')[0] for n in found['files'] if n.startswith('maps/')} == {
        m.file for m in MAPS.values()}
    assert all(len(s.blob) == 40 and s.size > 0 and '..' not in n for n, s in found['files'].items())


def test_only_what_is_used_is_chosen():
    def entry(path):
        return {'type': 'blob', 'path': path, 'size': 1, 'sha': 'a' * 40}
    found = chosen([entry('app/site/aim-maps/triad.glb'), entry('base/aim-maps/triad.glb'),
                    entry('app/site/aim-maps/range.glb'), entry('app/site/index.html'),
                    entry('base/aim-viewmodel/viewmodel.bin'), entry('base/aim-viewmodel/ghost.gun.png'),
                    {'type': 'tree', 'path': 'app/site/aim-maps'}])
    assert {name: source.path for name, source in found.items()} == {
        'maps/triad.glb': 'app/site/aim-maps/triad.glb', 'hands/vandal.bin': 'base/aim-viewmodel/viewmodel.bin',
        'guns/ghost.gun.png': 'base/aim-viewmodel/ghost.gun.png'}


def test_none_of_the_games_own_files_are_in_the_repository():
    here = os.path.dirname(os.path.abspath(stage_assets.__file__))
    kinds = {name.rsplit('.', 1)[-1] for _, _, names in os.walk(os.path.join(here, 'stage')) for name in names}
    assert kinds <= {'js', 'html', 'tsv', 'wasm', 'LICENSE'}

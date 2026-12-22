"""What a round's video sounds like, and where the sounds come from."""

import json
import re
import subprocess
import wave
from urllib.parse import urlparse

import numpy as np
import pytest

import replay_assets
import replay_video
from replay_assets import Assets
from replay_pace import Pace
from replay_sound import (BEEPS, CEILING, VOLUME, CHIME_MS, GUNS, LINES, RATE, RECORDINGS, Cue, Recording,
                          _loudness, cues, made, save)
from round_replay import SPIKE_MS, Cast, build, tell
from tests.replays import raw_match

needs_ffmpeg = pytest.mark.skipif(not replay_video.available(), reason='ffmpeg is not installed')
ACE = [(5 * n + 5, 'red0', f'blue{n}') for n in range(5)]


def heard(*events, winner='red', us='red', change=None):
    """The story, its pace and its cues in the order they are heard."""
    raw = raw_match((winner, *events))
    if change:
        change(raw['rounds'][0])
    replay = build(raw)
    cast = Cast(replay, {f'{us}0': 'Seleção'})
    story = tell(replay, 1, cast)
    pace = Pace(story)
    return story, pace, sorted(cues(story, cast, pace))


def named(found, *sounds):
    return [c for c in found if c.sound in sounds]


def weapon(name):
    def change(rnd):
        for player in rnd['player_stats']:
            for kill in player['kill_events']:
                kill['damage_weapon_name'] = name
    return change


def test_an_ace_climbs_one_chime_per_kill_and_ends_in_the_call():
    story, pace, found = heard((3, 'blue0', 'red4'), *ACE)
    chimes = [c for c in found if c.sound.startswith('kill')]
    assert [c.sound for c in chimes] == ['kill 1'] + [f'kill {n}' for n in range(1, 6)]
    assert [c.at for c in chimes] == [at + CHIME_MS for at in pace.beats]
    assert chimes[0].level < chimes[1].level            # theirs, then ours
    assert [c.at for c in named(found, 'vandal')] == pace.beats
    assert found[-1].sound == 'ace' and pace.result <= found[-1].at < pace.length


def test_a_kill_sounds_like_its_weapon():
    kill = (5, 'red0', 'blue0')
    for name, sound in (('Operator', 'operator'), ('Melee', 'knife'), ('Golden Gun', 'shot')):
        assert named(heard(kill, change=weapon(name))[2], sound)
    ability = [c.sound for c in heard(kill, change=weapon(None))[2]]
    assert 'kill 1' in ability and not set(ability) & {'shot', 'knife', *GUNS}
    fall = [c.sound for c in heard((5, 'blue1', 'blue1'), winner='red')[2]]
    assert not [s for s in fall if s.startswith('kill') or s in ('shot', 'headshot')]


def test_the_spike_beeps_faster_until_it_is_defused():
    story, pace, found = heard((10, 'red0', 'blue0'), (20, 'plant', 'red1'),
                               (62, 'defuse', 'blue1'), winner='blue')
    beeps = [c.at for c in named(found, 'beep')]
    gaps = np.diff(beeps)
    assert pace.ends[1] == beeps[0] and beeps[-1] < pace.beats[2]
    assert set(gaps) == {gap for _, gap in BEEPS} and list(gaps) == sorted(gaps, reverse=True)
    assert [c.at for c in named(found, 'plant', 'defuse')] == pace.beats[1:]
    assert named(found, 'spike planted') and not named(found, 'explosion')
    assert found[-1].sound == 'defenders win'


def test_the_spike_goes_off_when_its_time_is_up():
    story, pace, found = heard((20, 'plant', 'red1'), (70, 'red0', 'blue0'))
    blast, = named(found, 'explosion')
    assert pace.at(blast.at)[0] == pytest.approx(20_000 + SPIKE_MS)
    assert max(c.at for c in named(found, 'beep')) < blast.at


LAST_TWO = [(n + 1, 'blue0', f'red{n}') for n in range(1, 5)]
EACH = [(5 * n + 5, f'red{n}', f'blue{n}') for n in range(5)]


@pytest.mark.parametrize('events,winner,verdict', [
    (ACE, 'red', 'ace'),
    ([*LAST_TWO, (20, 'red0', 'blue0'), (30, 'red0', 'blue1')], 'red', 'clutch'),
    ([(2, 'blue0', 'red0'), *EACH], 'red', 'team ace'),
    ([(5, 'red0', 'blue0'), (9, 'red0', 'blue1')], 'red', 'flawless'),
    ([(5, 'red0', 'blue0'), (9, 'blue1', 'red0'), (12, 'plant', 'red1')], 'red', 'attackers win'),
    ([(5, 'red0', 'blue0'), (9, 'blue1', 'red0'), (12, 'plant', 'red1'),
      (30, 'defuse', 'blue2')], 'blue', 'defenders win'),
    ([(5, 'red0', 'blue0'), (9, 'blue1', 'red0')], 'red', None)])      # sides unknown
def test_the_announcer_calls_the_round_the_same_for_both_teams(events, winner, verdict):
    for us in ('red', 'blue'):
        found = heard(*events, winner=winner, us=us)[2]
        calls = named(found, 'ace', 'clutch', 'team ace', 'flawless', 'attackers win',
                      'defenders win')
        assert [c.sound for c in calls] == ([verdict] if verdict else [])


def test_only_one_voice_at_a_time_and_never_over_the_call():
    found = heard(*LAST_TWO, (5.1, 'red0', 'blue0'), (5.2, 'red0', 'blue1'), (5.3, 'red0', 'blue2'),
                  (5.4, 'red0', 'blue3'), (5.5, 'plant', 'red0'), (5.6, 'red0', 'blue4'))[2]
    lines = [c for c in found if c.sound in LINES]
    assert [c.sound for c in lines][0] == 'last player standing' and len(lines) >= 3
    for one, other in zip(lines, lines[1:]):
        assert one.at + LINES[one.sound].length * 1000 <= other.at


def read(path):
    with wave.open(str(path)) as sound:
        assert (sound.getnchannels(), sound.getsampwidth(), sound.getframerate()) == (1, 2, RATE)
        return np.frombuffer(sound.readframes(sound.getnframes()), np.int16) / 32768


def test_sounds_land_where_they_happen_and_never_clip(tmp_path):
    click = np.zeros(RATE, np.int16)
    click[RATE // 2:RATE // 2 + 4800] = 20_000
    lead = RECORDINGS['plant'].lead
    save(str(tmp_path / 'a.wav'), [Cue(3_000, 'plant', -20)], 5, lambda name: click.tobytes())
    track = read(tmp_path / 'a.wav')
    assert len(track) == 5 * RATE
    assert np.flatnonzero(track)[0] == pytest.approx((3 - lead + .5) * RATE, abs=2)

    many = [Cue(1_000, name, -6) for name in GUNS] + [Cue(-200, 'shot', -6), Cue(9e9, 'beep', -6)]
    save(str(tmp_path / 'b.wav'), many, 3, lambda name: None)
    full = CEILING * 10 ** (VOLUME / 20)
    assert .7 * full < np.abs(read(tmp_path / 'b.wav')).max() <= full
    save(str(tmp_path / 'c.wav'), [], 1, lambda name: None)
    assert not read(tmp_path / 'c.wav').any()


def test_a_long_heavy_gun_is_no_louder_than_a_short_sharp_one(tmp_path):
    def burst(seconds, decay, spike):
        t = np.arange(int(seconds * RATE)) / RATE
        sound = np.random.default_rng(1).normal(0, .1, len(t)) * np.exp(-t / decay)
        sound[:200] *= spike
        return (np.clip(sound, -1, 1) * 32767).astype(np.int16).tobytes()
    guns = {'operator': burst(1, .5, 1), 'spectre': burst(.3, .08, 3)}
    level, peak = {}, {}
    for name in guns:
        save(str(tmp_path / 'a.wav'), [Cue(500, name, -20)], 3, guns.get)
        track = read(tmp_path / 'a.wav')
        level[name], peak[name] = _loudness(track), np.abs(track).max()
    assert level['operator'] == pytest.approx(-20 + VOLUME, abs=1)
    assert level['spectre'] == pytest.approx(level['operator'], abs=2)
    assert max(peak.values()) < CEILING * 10 ** (VOLUME / 20)


def test_what_cannot_be_fetched_is_made_or_left_out(tmp_path):
    for name in (*GUNS, 'kill 1', 'kill 6', 'shot', 'knife', 'headshot', 'beep', 'explosion'):
        samples = made(name)
        assert np.isfinite(samples).all() and np.abs(samples).max() > .1
    pitch = [np.abs(np.fft.rfft(made(f'kill {n}'))).argmax() for n in range(1, 6)]
    assert pitch == sorted(set(pitch))
    assert made('ace') is None and made('plant') is None
    save(str(tmp_path / 'a.wav'), [Cue(0, 'ace', -20)], 1, lambda name: None)
    assert not read(tmp_path / 'a.wav').any()


# --- where recordings come from ---------------------------------------------

def test_every_recording_names_a_known_source():
    for name, recording in RECORDINGS.items():
        if name in GUNS:
            assert re.fullmatch(r'[0-9a-f-]{36}', recording.source)
        else:
            url = urlparse(recording.source)
            assert url.scheme == 'https' and url.path.endswith('.mp3')
        assert 0 < recording.length <= 5 and 0 <= recording.lead < recording.length


def test_a_sound_is_fetched_once_and_a_dead_source_is_not_asked_again(tmp_path, monkeypatch):
    asked = []

    def cut(recording, get):
        asked.append(recording.source)
        if recording.source == RECORDINGS['ace'].source:
            raise OSError('gone')
        return b'\1\0' * 10
    monkeypatch.setattr(replay_assets, '_cut', cut)
    first = Assets(tmp_path)
    assert first.sound('vandal') == first.sound('vandal') == b'\1\0' * 10
    assert Assets(tmp_path).sound('vandal') == b'\1\0' * 10 and len(asked) == 1
    assert first.sound('ace') is None and first.sound('clutch') is None and len(asked) == 2
    assert first.sound('phantom') and first.sound('defuse')     # other places still work


def test_a_preview_anywhere_but_riots_own_server_is_refused(monkeypatch):
    monkeypatch.setattr(replay_assets.subprocess, 'run', lambda *a, **k: pytest.fail('opened it'))
    for video in ('https://example.com/a.mp4', 'http://valorant.dyn.riotcdn.net/a.mp4',
                  'file:///etc/passwd'):
        with pytest.raises(ValueError):
            replay_assets._cut(GUNS['vandal'], lambda url, limit: json.dumps(
                {'data': {'streamedVideo': video}}).encode())


@needs_ffmpeg
def test_a_recording_is_cut_to_length(tmp_path):
    subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', 'sine=440:d=3', '-ac', '2',
                    str(tmp_path / 'tone.mp3')], check=True)
    tone = (tmp_path / 'tone.mp3').read_bytes()
    data = replay_assets._cut(Recording('https://x/tone.mp3', 1, .5), lambda url, limit: tone)
    samples = np.frombuffer(data, np.int16)
    assert len(samples) == pytest.approx(RATE / 2, abs=50)
    assert np.abs(np.fft.rfft(samples)).argmax() == pytest.approx(220, abs=1)      # half a second
    with pytest.raises(RuntimeError):
        replay_assets._cut(Recording('https://x/tone.mp3', 0, 1), lambda url, limit: b'<html>no')

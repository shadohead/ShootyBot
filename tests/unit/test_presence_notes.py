"""What the bot writes down about the way Discord shows Valorant."""

from types import SimpleNamespace

import discord
import pytest

import presence_notes
from database import DatabaseManager
from presence_notes import DETECTED, LINKED, describe

NOW = 1_800_000_000


def member(*activities, name='jettmain', nick=None):
    return SimpleNamespace(id=1, name=name, global_name='Jo Doe', nick=nick, activities=activities)


def linked(details=None, state=None, **more):
    return discord.Activity(type=0, name='VALORANT', application_id=str(LINKED),
                            details=details, state=state, **more)


def one(activity, **who):
    note, = describe(member(activity, **who), NOW)
    return note


def test_a_match_is_one_kind_whatever_the_score():
    def shown(score, minutes, size):
        return one(linked(f'Competitive (Sunset) {score}', party={'id': 'secret', 'size': [size, 5]},
                          timestamps={'start': (NOW - 60 * minutes) * 1000},
                          assets={'large_image': '1514484181319811163'}))
    first, later = shown('0 - 0', 3, 2), shown('10 - 9', 41, 5)
    assert first.example == ('app: linked | large_image: 1514484181319811163 | name: VALORANT | '
                             'details: Competitive (Sunset) 0 - 0 | party: 2 of 5 | start: 3 min ago')
    assert first.kind == later.kind and '#' in first.kind
    assert one(linked('Competitive (Haven) 0 - 0')).kind != one(linked('Competitive (Bind) 0 - 0')).kind
    assert 'secret' not in first.example + first.kind


def test_both_ways_discord_shows_the_game_are_told_apart():
    game = discord.Activity(type=0, name='VALORANT', application_id=str(DETECTED))
    plain = discord.Game('VALORANT', platform='ps5')
    assert [n.example for n in describe(member(linked(), game, plain), NOW)] == [
        'app: linked | name: VALORANT', 'app: detected | name: VALORANT',
        'app: none | platform: ps5 | name: VALORANT']


def test_only_a_running_valorant_is_noted():
    others = (discord.Game('League of Legends'), discord.CustomActivity('valorant later?'),
              discord.Streaming(name='Twitch', url='https://twitch.tv/x', game='VALORANT'),
              discord.Activity(type=3, name='VALORANT Champions'))
    assert describe(member(*others), NOW) == [] == describe(SimpleNamespace(id=1), NOW)


def test_nobody_is_named():
    shown = one(linked('Jettmain and JO DOE, with Big J', assets={
        'large_text': 'Big J', 'large_image': 'mp:external/hash/https/riot.example/agents/jett.png?user=1'}),
        nick='Big J')
    assert shown.example == ('app: linked | large_image: riot.example/agents/jett.png | name: VALORANT | '
                             'details: (name) and (name), with (name) | large_text: (name)')


def test_of_other_programs_only_words_of_the_game_are_kept():
    shown = one(discord.Activity(
        type=0, name='Valorant RPC', application_id='77', details='Someone Else - Competitive // 7-3',
        state='call me', assets={'large_image': 'mp:external/h/https/pics.example/someone.png',
                                 'large_text': 'Ascent', 'small_image': 'someone'}))
    assert shown.example == ('app: other | large_image: pics.example | small_image: own picture | '
                             'name: Valorant | details: Competitive 7-3 | state: other words | '
                             'large_text: Ascent')


@pytest.mark.parametrize('nasty', ['a\nERROR - b\x1b[31m\u202e\x00c' + 'x' * 500, '\u200b' * 300])
def test_text_from_others_stays_one_short_line(nasty):
    shown = one(linked(nasty, nasty, timestamps={'start': -10 ** 30}, party={'size': [10 ** 30, 5]}))
    assert shown.example.isprintable() and len(shown.example) < 400


def test_notes_outlive_a_restart(tmp_path):
    db = DatabaseManager(str(tmp_path / 'x.db'))
    note = one(linked('Competitive (Sunset) 0 - 0'))
    presence_notes.save(db, note, 1)
    presence_notes.save(db, note, 3)
    presence_notes.save(db, note, 2)
    assert presence_notes.load(DatabaseManager(str(tmp_path / 'x.db'))) == {note.kind: 3}

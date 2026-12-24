"""What a player's Discord tells about the match they are in."""

from types import SimpleNamespace

import discord
import pytest

from live_game import Shown, just_started, read, squad
from presence_notes import DETECTED, LINKED

MAPS = ['Ascent', 'Bind', 'Sunset']


def riots(details=None, party=None, **more):
    return discord.Activity(type=0, name='VALORANT', application_id=str(LINKED), details=details,
                            **({'party': {'id': 'x', 'size': [party, 5]}} if party else {}), **more)


OPEN = discord.Activity(type=0, name='VALORANT', application_id=str(DETECTED))
LEAGUE = discord.Game('League of Legends')


def member(*activities):
    return SimpleNamespace(activities=activities)


@pytest.mark.parametrize('activity, expected', [
    (riots('Competitive (Sunset) 10 - 9', 2), Shown('Sunset', 19, 2)),
    (riots('Competitive (Sunset) 0 - 0', 1), Shown('Sunset', 0, 1)),
    (riots('Deathmatch (Sunset) 0 - 0', 1), None),
    (riots('Premier (Nowhere Else) 0 - 0'), Shown('Nowhere Else', 0, 0)),       # a new map
    (riots('Unrated', state='Bind'), Shown('Bind', None, 0)),
    (riots('Competitive (Agent Select)'), Shown(None, None, 0)),
    (riots('Competitive 0 - 0'), Shown(None, 0, 0)),
    (riots('Competitive', state='In Queue'), None),
    (riots('Team Deathmatch (Ascent) 0 - 0'), None),
    (riots('Swiftplay (Ascent) 0 - 0'), None),
    (riots(party=1), None),
    (OPEN, None),
    (LEAGUE, None),
    # Of another program's text only what is a map is taken for one.
    (discord.Activity(type=0, name='Valorant', application_id='5', details='Competitive (ha ha) 0-0'),
     Shown(None, 0, 0)),
])
def test_what_is_read(activity, expected):
    assert read(member(OPEN, activity), MAPS) == expected


@pytest.mark.parametrize('before, after, expected', [
    (riots(party=2), riots('Competitive (Bind) 0 - 0'), True),
    (OPEN, riots('Competitive (Bind) 0 - 0'), True),
    (riots('Competitive (Bind) 0 - 0'), riots('Competitive (Bind) 1 - 0'), False),
    (OPEN, riots('Competitive (Bind) 7 - 4'), False),               # half over
    (riots(party=2), riots('Competitive (Bind)'), True),
    (OPEN, riots('Competitive (Bind)'), False),                     # nobody knows since when
    (LEAGUE, riots('Competitive (Bind)'), False),
    (riots('Competitive (Agent Select)'), riots('Competitive (Bind)'), True),
    (riots('Competitive (Bind)'), riots('Competitive (Bind)', 3), False),
    (riots('Competitive (Bind) 13 - 9'), riots(party=2), False),
])
def test_when_a_match_starts(before, after, expected):
    assert just_started(member(before), member(after), MAPS) is expected


def test_who_is_in_it():
    me = member(OPEN, riots('Competitive (Bind) 0 - 0', 3))
    same, elsewhere = (member(riots(f'Competitive ({name}) 0 - 0')) for name in ('Bind', 'Ascent'))
    menu, just_open, league, away = member(riots(party=3)), member(OPEN), member(LEAGUE), member()
    around = [same, elsewhere, menu, just_open, league, away]
    assert squad(me, around, MAPS) == [me, same, just_open]
    alone = member(riots('Competitive (Bind) 0 - 0', 1))
    assert squad(alone, around, MAPS) == [alone, same]

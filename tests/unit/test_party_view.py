"""What the party card shows, and that it always fits in a Discord message."""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import help_view
import party_view
from context_manager import ShootyContext
from tests.e2e.fake_discord import check_message
from tests.layouts import controls, shown

V2 = 1 << 15


def person(uid, name=None, bot=False):
    user = Mock(id=uid, bot=bot, mention=f'<@{uid}>')
    user.name = user.display_name = name or f'Player{uid}'
    return user


def valid(layout):
    """Discord would accept this layout as a message."""
    check_message({'flags': V2, 'components': layout.to_components()})
    return layout


@pytest.fixture
def context():
    c = ShootyContext(123)
    c.role_code = '<@&42>'
    c.current_session_id = 'live'
    c.current_st_message_id = 1 << 60
    c.channel = SimpleNamespace(id=123, guild=SimpleNamespace(id=9, get_channel=lambda _id: None))
    return c


def fill(context, solo=0, stack=0):
    for i in range(1, solo + 1):
        context.add_soloq_user(person(i))
    for i in range(101, 101 + stack):
        context.add_fullstack_user(person(i))


@pytest.mark.parametrize('solo, stack, headline, bar', [
    (0, 0, '## sadge/5 <:viper:725612569716326422>', '⬜⬜⬜⬜⬜'),
    (3, 0, '## 3/5\n', '🟩🟩🟩⬜⬜'),
    (0, 2, '## (2)/5\n', '🟦🟦⬜⬜⬜'),
    (2, 1, '## 2(3)/5\n', '🟩🟩🟦⬜⬜'),
    (5, 0, '## 5/5 <:jettpog:724145370023591937>', '🟩🟩🟩🟩🟩'),
    (3, 2, '## 5/5 <:jettpog:724145370023591937>', '🟩🟩🟩🟦🟦'),
    (7, 0, '## 7/5 <:jettpog:724145370023591937>', '🟩🟩🟩🟩🟩\n'),
])
def test_headline_and_seats(context, solo, stack, headline, bar):
    fill(context, solo, stack)
    text = shown(valid(party_view.party_layout(context)))
    assert headline in text and bar in text


def test_roster_shows_guests_ready_and_escapes_names(context):
    user = person(1, '*_sneaky_* @everyone')
    context.add_soloq_user(user)
    context.set_plus_ones(user, 2)
    context.bot_ready_user_set.add(user)
    text = shown(party_view.party_layout(context))
    assert ' +2 ✅' in text
    assert r'\*\_sneaky\_\*' in text and '@everyone' not in text


def test_role_line_only_on_the_announcement(context):
    assert '<@&42>' in shown(party_view.party_layout(context))
    assert '<@&42>' not in shown(party_view.party_layout(context, announce=False))
    for unset in (None, '', '  '):
        context.role_code = unset
        assert '/shootysetup' in shown(valid(party_view.party_layout(context)))


def test_controls_carry_the_session(context):
    ids = set(controls(party_view.party_layout(context)))
    assert ids == {f'shooty:party:{a}:live' for a in
                   ('join', 'stack', 'ready', 'leave', 'guest', 'ping', 'bump', 'more')}
    context.current_session_id = None
    assert set(controls(party_view.party_layout(context))) == {'shooty:party:start:none'}


def test_worst_case_party_still_fits(context):
    """50 people with the longest names Discord allows, all of it escaped."""
    context.set_party_max_size(50)
    context.voice_channel_id = 5
    context.scheduled_for = 1800000000
    for i in range(50):
        user = person(10 ** 18 + i, '*' * 32)
        (context.add_soloq_user if i % 2 else context.add_fullstack_user)(user)
        context.set_plus_ones(user, 99)
        context.bot_ready_user_set.add(user)
    context.is_in_voice = lambda user: True
    valid(party_view.party_layout(context, note='x' * 100))
    valid(party_view.ended_layout(party_view.EndedParty.capture(context)))
    valid(party_view.panel_layout(context, user, can_restore=True, note='x' * 200))


def test_every_other_card_is_valid(context):
    fill(context, 1)
    valid(party_view.panel_layout(context, person(77), can_restore=False))
    valid(party_view.ended_layout())
    valid(party_view.moved_layout(None))
    valid(party_view.moved_layout('https://discord.com/channels/1/2/3'))
    valid(party_view.notice_layout('Session ended.'))


def test_unknown_action_from_another_version_still_builds(context):
    party_view.PartyButton('teleport', 'live')
    party_view.PanelButton('teleport', 'live')


@pytest.mark.parametrize('topic', sorted(help_view.TOPICS))
def test_help_topics_fit(topic):
    valid(help_view.help_layout(topic))


@pytest.mark.parametrize('typed, topic', [('reactions', 'party'), ('VAL', 'valorant'),
                                          ('config', 'admin'), ('nonsense', None)])
def test_help_accepts_the_old_category_names(typed, topic):
    assert help_view.resolve_topic(typed) == topic


def test_help_mentions_every_command():
    """A command nobody can find might as well not exist."""
    import re
    from pathlib import Path
    root = Path(party_view.__file__).parent
    names = set()
    for source in (root / 'commands').glob('*.py'):
        names |= set(re.findall(r'hybrid_command\(\s*name="(\w+)"', source.read_text(encoding='utf-8')))
    text = '\n'.join(shown(help_view.help_layout(t)) for t in help_view.TOPICS)
    assert names and not {n for n in names if f'/{n}' not in text} - {'shootyhelp'}

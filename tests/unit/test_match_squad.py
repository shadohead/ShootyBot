"""Who of a match is ours."""

from types import SimpleNamespace

import discord
import pytest

import match_squad
from database import DatabaseManager
from match_squad import called, members_in, one_party, puuid_of, someone_to_link, teammates
from tests.matches import game


@pytest.fixture
def server(tmp_path, monkeypatch):
    """A server with members 1 to 4 (4 is a bot), and accounts linked to ids."""
    db = DatabaseManager(str(tmp_path / 'bot.db'))
    monkeypatch.setattr(match_squad, 'database_manager', db)
    members = {i: SimpleNamespace(id=i, bot=i == 4, display_name=f'Member{i}') for i in (1, 2, 3, 4)}

    def link(user_id, puuid):
        db.create_or_update_user(user_id)
        db.link_valorant_account(user_id, f'riot-{puuid}', 'NA1', puuid)
    return SimpleNamespace(guild=SimpleNamespace(get_member=members.get), link=link, db=db)


def test_members_are_found_by_their_accounts_in_match_order(server):
    for user_id, puuid in ((2, 'blue1'), (1, 'red3'), (3, 'someone else'), (4, 'red1'), (99, 'red2')):
        server.link(user_id, puuid)
    found = members_in(server.guild, game('r'))
    assert [(dm['member'].id, puuid_of(dm)) for dm in found] == [(1, 'red3'), (2, 'blue1')]
    assert (found[0]['account']['username'], found[0]['account']['tag']) == ('riot-red3', 'NA1')
    assert found[0]['player_data']['puuid'] == 'red3'


def test_looking_for_members_asks_once_and_adds_nobody(server, monkeypatch):
    """It used to look up every member of the server, which made each of them a
    user in the database and kept the bot from answering anyone meanwhile."""
    server.link(1, 'red0')
    connect, asked = server.db._get_connection, []
    monkeypatch.setattr(server.db, '_get_connection', lambda: asked.append(1) or connect())
    members_in(server.guild, game('r'))
    assert len(asked) == 1
    with server.db._get_connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 1


@pytest.mark.parametrize('match', [{}, {'players': {}}, {'players': {'all_players': [{'name': 'x'}]}}])
def test_a_match_without_players_has_none_of_ours(server, match):
    assert members_in(server.guild, match) == []


def ours(match, *puuids):
    players = {p['puuid']: p for p in match['players']['all_players']}
    return [{'member': SimpleNamespace(id=i, display_name=f'_{p}_'), 'account': {'puuid': p},
             'player_data': players[p]} for i, p in enumerate(puuids)]


def test_teammates_are_the_rest_of_the_team():
    match = game('r')
    rest = teammates(match, ours(match, 'red0', 'red3'))
    assert [puuid_of(dm) for dm in rest] == ['red1', 'red2', 'red4']
    assert rest[0]['member'].id == 'red1' and called(rest[0]) == 'riot-red1'
    assert called(ours(match, 'red0')[0]) == '\\_red0\\_'


def test_without_a_team_nobody_is_a_teammate():
    match = game('r')
    members = ours(match, 'red0')
    members[0]['player_data'] = {}
    assert teammates(match, members) == [] and teammates(match, []) == []


def test_a_teammate_without_a_name_still_has_one():
    match = game('r')
    match['players']['all_players'][1].update(name='', puuid=None)
    assert called(teammates(match, ours(match, 'red0'))[0]) == 'Unknown'


def test_who_queued_together():
    match = game('r')
    everyone = match['players']['all_players']
    team = [p['puuid'] for p in everyone[:5]]
    assert not one_party(match, team)                       # nothing says so
    for k, player in enumerate(everyone):
        player['party_id'] = 'ours' if k < 4 else f'party{k}'
    assert one_party(match, team[:4]) and not one_party(match, team)
    everyone[1]['party_id'] = None
    assert not one_party(match, team[:4]) and one_party(match, team[2:4])
    assert not one_party(match, ['nobody'])


class Person(SimpleNamespace):
    __hash__ = object.__hash__


@pytest.mark.parametrize('queued, talking, ask', [
    ((1, 2), (), False), ((1, 2, 3), (), True), ((3,), (), False), ((), (1, 2), False),
    ((), (1, 3), True), ((1, 4), (2, 4), False), ((), (3,), False)])
def test_who_is_asked_to_link_an_account(server, monkeypatch, queued, talking, ask):
    """Members 1 and 2 played. Number 3 has no account, and 4 is a bot."""
    for user_id in (1, 2):
        server.link(user_id, f'red{user_id}')
    people = {i: Person(id=i, bot=i == 4, voice=None) for i in (1, 2, 3, 4)}
    channel = SimpleNamespace(members=[people[i] for i in talking])
    for i in talking:
        people[i].voice = SimpleNamespace(channel=channel)
    queue = SimpleNamespace(users={people[i] for i in queued})
    monkeypatch.setattr(match_squad, 'channel_games', SimpleNamespace(
        queues=lambda guild: [('channel', queue)]))
    guild = SimpleNamespace(get_member=people.get)
    assert someone_to_link(guild, [1, 2]) == ask
    assert server.db.get_user(3) is None                # asking about somebody adds nobody
    assert not someone_to_link(None, [1, 2])
    # Talking to a friend who plays something else is no reason to ask either.
    people[3].activities = [discord.Game('League of Legends')]
    assert someone_to_link(guild, [1, 2]) == (3 in queued and ask)

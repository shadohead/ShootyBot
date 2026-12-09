"""Adding a player to the stats site from an "Add a player" request."""

import json
from unittest.mock import AsyncMock, patch

import pytest

import site_roster
from site_roster import (ADDED, ALREADY, REJECTED, UNAVAILABLE, add_player, clean_name,
                         issue_fields, parse_riot_id, plan_addition, roster_text)

BODY = """### Riot ID

spooky meme slam#kewk

### Name to show on the site

_No response_
"""

ROSTER = [
    {"name": "xpfc", "accounts": ["xpfc#NA1"]},
    {"name": "Seleção", "accounts": ["Seleção#NA1"]},
]


class TestIssueForm:
    def test_reads_answers_by_heading(self):
        fields = issue_fields(BODY)
        assert fields == {'Riot ID': 'spooky meme slam#kewk', 'Name to show on the site': ''}

    def test_windows_line_endings_and_missing_body(self):
        assert issue_fields(BODY.replace('\n', '\r\n'))['Riot ID'] == 'spooky meme slam#kewk'
        assert issue_fields('') == {}
        assert issue_fields(None) == {}

    def test_the_template_headings_match_the_parser(self):
        template = (site_roster.Path(__file__).parents[2] / '.github/ISSUE_TEMPLATE/add-player.yml').read_text()
        assert f'label: {site_roster.RIOT_ID_FIELD}\n' in template
        assert f'label: {site_roster.NAME_FIELD}\n' in template


class TestRiotId:
    @pytest.mark.parametrize('text, expected', [
        ('Player#NA1', ('Player', 'NA1')),
        ('  spooky meme slam # kewk ', ('spooky meme slam', 'kewk')),
        ('Seleção#NA1', ('Seleção', 'NA1')),
        ('Foil#001', ('Foil', '001')),
    ])
    def test_accepts(self, text, expected):
        assert parse_riot_id(text) == expected

    @pytest.mark.parametrize('text', [
        '', 'Player', 'Player#', '#NA1', 'ab#NA1', 'a' * 17 + '#NA1', 'Player#N1',
        'Player#NA123X', 'Player#N-1', 'Pla#yer#NA1', 'Play\x00er#NA1', 'Play\ner#NA1',
    ])
    def test_rejects(self, text):
        assert parse_riot_id(text) is None

    def test_display_names(self):
        assert clean_name('  Big   Lens ') == 'Big Lens'
        assert clean_name('') == ''
        assert clean_name('x' * 33) is None
        assert clean_name('bad‮name') is None


class TestPlan:
    def test_new_player_goes_ahead(self):
        outcome = plan_addition(ROSTER, 'Lens#NA1', '')
        assert outcome.code == ADDED and outcome.riot_id == 'Lens#NA1'

    def test_an_account_already_listed_is_not_added_twice(self):
        outcome = plan_addition(ROSTER, 'XPFC#na1', 'Someone')
        assert outcome.code == ALREADY
        assert 'already on the site as xpfc' in outcome.message

    def test_a_taken_display_name_is_turned_down(self):
        assert plan_addition(ROSTER, 'Other#NA1', 'selecao').code == REJECTED
        assert plan_addition(ROSTER, 'xpfc#EUW', '').code == REJECTED

    def test_bad_input_says_what_a_riot_id_looks_like(self):
        outcome = plan_addition(ROSTER, 'nonsense', '')
        assert outcome.code == REJECTED and '`Player#NA1`' in outcome.message

    def test_the_roster_limit(self):
        full = [{"name": f"p{i}", "accounts": [f"p{i}x#NA1"]} for i in range(40)]
        assert plan_addition(full, 'Lens#NA1', '').code == REJECTED


def _roster(tmp_path, entries=ROSTER):
    path = tmp_path / 'roster.json'
    path.write_text(roster_text(entries))
    return path


class TestAddPlayer:
    async def test_adds_with_riots_spelling_and_keeps_one_member_per_line(self, tmp_path):
        path = _roster(tmp_path)
        account = {'name': 'Lens', 'tag': 'NA1', 'puuid': 'p-1'}
        with patch.object(site_roster, 'look_up', AsyncMock(return_value=account)) as look_up:
            outcome = await add_player(path, 'lens#na1', '')
        look_up.assert_awaited_once_with('lens', 'na1')
        assert outcome.code == ADDED
        assert outcome.message == 'Added Lens (Lens#NA1) to the stats site.'
        text = path.read_text()
        assert json.loads(text)[-1] == {'name': 'Lens', 'accounts': ['Lens#NA1']}
        assert text.count('\n') == len(ROSTER) + 3
        assert 'Seleção' in text            # not escaped

    async def test_keeps_the_requested_display_name(self, tmp_path):
        path = _roster(tmp_path)
        account = {'name': 'Lens', 'tag': 'NA1', 'puuid': 'p-1'}
        with patch.object(site_roster, 'look_up', AsyncMock(return_value=account)):
            outcome = await add_player(path, 'Lens#NA1', 'The Lens')
        assert json.loads(path.read_text())[-1]['name'] == 'The Lens'
        assert outcome.code == ADDED

    async def test_an_unknown_account_changes_nothing(self, tmp_path):
        path = _roster(tmp_path)
        before = path.read_text()
        with patch.object(site_roster, 'look_up', AsyncMock(return_value=None)):
            outcome = await add_player(path, 'Nobody#NA1', '')
        assert outcome.code == REJECTED and 'no account called Nobody#NA1' in outcome.message
        assert path.read_text() == before

    async def test_an_outage_is_not_a_no(self, tmp_path):
        path = _roster(tmp_path)
        before = path.read_text()
        with patch.object(site_roster, 'look_up', AsyncMock(side_effect=RuntimeError('Henrik answered 503'))):
            outcome = await add_player(path, 'Lens#NA1', '')
        assert outcome.code == UNAVAILABLE and '503' in outcome.message
        assert path.read_text() == before

    async def test_starts_a_roster_when_there_is_none(self, tmp_path):
        path = tmp_path / 'roster.json'
        account = {'name': 'Lens', 'tag': 'NA1', 'puuid': 'p-1'}
        with patch.object(site_roster, 'look_up', AsyncMock(return_value=account)):
            outcome = await add_player(path, 'Lens#NA1', '')
        assert outcome.code == ADDED
        assert json.loads(path.read_text()) == [{'name': 'Lens', 'accounts': ['Lens#NA1']}]


class TestLookUp:
    async def test_status_codes(self):
        from api_clients import APIResponse
        client = AsyncMock()
        client._unwrap = lambda r: r.data['data']
        cases = [
            (APIResponse({'data': {'puuid': 'p', 'name': 'A b', 'tag': 'NA1'}}, 200), {'puuid': 'p', 'name': 'A b', 'tag': 'NA1'}),
            (APIResponse({}, 404), None),
        ]
        for response, expected in cases:
            client.get = AsyncMock(return_value=response)
            with patch('valorant_client.valorant_client', client), \
                    patch('valorant_client.close_valorant_client', AsyncMock()):
                assert await site_roster.look_up('A b', 'NA1') == expected
        client.get.assert_awaited_with('v1/account/A%20b/NA1', use_cache=False)

        for failure in (AsyncMock(return_value=APIResponse({}, 503)), AsyncMock(side_effect=OSError('down'))):
            client.get = failure
            with patch('valorant_client.valorant_client', client), \
                    patch('valorant_client.close_valorant_client', AsyncMock()):
                with pytest.raises(RuntimeError):
                    await site_roster.look_up('A b', 'NA1')


class TestCommandLine:
    def test_writes_the_reply_and_returns_the_code(self, tmp_path, monkeypatch):
        path = _roster(tmp_path)
        message = tmp_path / 'message.md'
        monkeypatch.setenv('ISSUE_BODY', BODY.replace('spooky meme slam#kewk', 'xpfc#NA1'))
        code = site_roster.main(['--roster', str(path), '--message-file', str(message)])
        assert code == ALREADY
        assert message.read_text() == 'xpfc#NA1 is already on the site as xpfc.\n'

"""The recap with its card, what it falls back to, and the page's buttons."""

import asyncio
import re
import threading
import time
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest
from PIL import Image

import match_awards
import match_recap
import match_view
import rank_ups
import replay_view
from coach_recap import Note
from match_awards import Award
from match_card import Panel
from match_view import AdvancedStatsButton, MatchViewButton, build_page, headline
from match_facts import Facts, chances, flow, support, together
from round_replay import build
from tests import maps
from tests.layouts import controls, shown
from tests.matches import FakeArt, game, scored, surrendered, wipe
from tests.replays import raw_match
from trend_view import DYNAMIC_ITEMS as TREND_ITEMS
from valorant_client import valorant_client
from vstats import Everyone


@pytest.fixture(autouse=True)
def art(monkeypatch):
    monkeypatch.setattr(match_view, 'assets', FakeArt())
    monkeypatch.setattr(match_view.chart_runtime, '_pngs', match_view.chart_runtime.OrderedDict())
    monkeypatch.setattr(match_view.chart_runtime, '_png_bytes', 0)


@pytest.fixture
def ranks(monkeypatch):
    """What is known about rank-ups when a recap is made: nothing, unless told."""
    monkeypatch.setattr('match_recap.coach_recap.notes', AsyncMock(return_value={}))
    check = AsyncMock(return_value=({}, []))
    monkeypatch.setattr(rank_ups, 'check', check)
    return check


def squad(match, *linked):
    everyone = {p['puuid']: p for p in match['players']['all_players']}
    return [{'member': MagicMock(id=k + 1, display_name=name), 'account': {'puuid': puuid},
             'player_data': everyone[puuid]} for k, (puuid, name) in enumerate(linked)]


SOMEONE = 123456789012345678        # as long as Discord's ids are


STOOD_OUT = '🎆 What stood out'


def said(recap):
    """What a recap says where its card can't go, by title."""
    view = recap.in_words().message()['view']
    box = next(c for c in view.children if isinstance(c, discord.ui.Container))
    texts = [text.content for text in box.children]
    return {title.strip('*'): text for title, _, text in (t.partition('\n') for t in texts)}


def buttons(view):
    return [c['label'] for c in view.to_components()[-1]['components']]


def headlined(recap):
    return recap.message()['view'].children[0].content


def recap_pictures(parts):
    return [item for part in parts['view'].children if isinstance(part, discord.ui.MediaGallery)
            for item in part.items]


# ---------------------------------------------------------------------------
# The recap
# ---------------------------------------------------------------------------

async def test_the_recap_is_a_headline_its_pictures_and_buttons(ranks):
    match = game('rrbrrbrrrrbrrrrr')
    recap = await match_recap.build(match, squad(match, ('red0', 'Ming'), ('red1', 'Alex_')), 'the bot')
    parts = recap.message()
    assert set(parts) == {'view', 'files', 'allowed_mentions'}
    headline_, *pictures, row = parts['view'].children
    assert headline_.content == shown(parts['view']) == "🏆 **Victory 13-3** on Testmap"
    # Below each other and outside of a box, or they would be shown smaller.
    assert {type(p) for p in pictures} == {discord.ui.MediaGallery}
    assert {len(p.items) for p in pictures} == {1}
    files = parts['files']
    assert [item.media.url for item in recap_pictures(parts)] == [
        f'attachment://{f.filename}' for f in files] == [
        f'attachment://match-{n + 1}.jpg' for n in range(len(pictures))]
    for file, wide in zip(files, (1080, 1620, 1620)):
        image = Image.open(file.fp)
        assert image.format == 'JPEG' and image.width == wide and image.height <= 945
    words = '\n'.join(item.description for item in recap_pictures(parts))
    assert words.startswith('Victory 13-3 on Testmap, Competitive · 27 min\n')
    assert 'Ming (Jett): ' in words and 'riot-red4' in words and 'The whole squad: ' in words
    assert buttons(parts['view']) == ['Match stats', 'My review', 'All rounds', 'Tracker.gg']


async def test_a_card_has_all_there_is_to_know_about_the_team(ranks):
    """Also what isn't drawn yet, counted like on the match page."""
    match = game('rrbrrbrrrrbrrrrr')
    scene = (await match_recap.build(match, squad(match, ('blue1', 'Ming')), 'the bot')).card.scene
    facts = Facts(build(match))
    assert scene.kind == 'Competitive · 27 min' and scene.squad == facts.ranked('blue')
    assert scene.support == {i: support(facts, i) for i in scene.squad}
    assert (scene.us, scene.them) == (together(facts, 'blue'), together(facts, 'red'))
    assert scene.us.after_first == chances(facts, 'blue')['first']


async def test_nobody_is_pinged_by_a_recap(ranks):
    """Its words can, unlike those of an embed."""
    match = game('rrb')
    match['players']['all_players'][1]['name'] = f'<@{SOMEONE}> @everyone'
    recap = await match_recap.build(match, squad(match, ('red0', f'<@&{SOMEONE}>')), 'the bot')
    for parts in (recap.message(), recap.in_words().message()):
        assert not any(parts['allowed_mentions'].to_dict().get('parse', []))
        text = shown(parts['view'])
        assert not re.search(rf'@[!&]?{SOMEONE}|@everyone', text) and str(SOMEONE) in shown(
            recap.in_words().message()['view'])


async def test_the_longest_recap_fits_a_message(ranks, monkeypatch):
    """4,000 characters and 40 parts are the most a layout can have."""
    match, name = game('rrbbr' * 5), '*_~`' * 8
    for player in match['players']['all_players']:
        player['name'] = '_' * 16
    long = 'x' * 90
    notes = {f'red{i}': (Note('up', long), Note('down', long),
                         Note('goal', long, "Goal reached", 'good', 1.0, long)) for i in range(5)}
    monkeypatch.setattr('match_recap.coach_recap.notes', AsyncMock(return_value=notes))
    award = Award('clutch', 'Generous donation', f'gave {name} {long}')
    monkeypatch.setattr(match_view, 'accolades', lambda facts, team, squad, *_: {
        i: (award, award) for i in (None, *squad)})
    monkeypatch.setattr(match_recap, 'someone_to_link', lambda *_: True)
    ranks.return_value = ({k: 'Ascendant 3' for k in range(1, 5)}, [])
    linked = squad(match, *((f'red{i}', name) for i in range(4)))
    recap = await match_recap.build(match, linked, 'the bot')
    for told in (recap, recap.in_words()):
        view = told.message()['view']
        assert len(shown(view)) <= 4000 and view.total_children_count <= 40
        assert buttons(view) == ['Match stats', 'My review', 'All rounds', 'Tracker.gg',
                                 'Link my Riot account']
    assert all(len(words) <= 1024 for _, words in recap.card.panels)


async def test_an_award_names_the_enemy_it_is_about(ranks, monkeypatch):
    """Only the squad's names used to be known, so this one said "on None"."""
    monkeypatch.setattr(match_awards, 'RULES', [r for r in match_awards.RULES if r.key == 'victim'])
    match = scored(raw_match(*(('red', (5, 'red0', 'blue0')) for _ in range(13))))
    recap = await match_recap.build(match, squad(match, ('red0', 'Ming')), 'the bot')
    assert recap.card.scene.accolades[0][0].text == '13 kills on riot-blue0'


async def test_every_send_gets_its_own_view_and_file(ranks):
    match = game('rrb')
    recap = await match_recap.build(match, squad(match, ('red0', 'Ming')), 'the bot')
    one, two = recap.message(), recap.message()
    assert one['view'] is not two['view']
    for first, second in zip(one['files'], two['files']):
        assert first.fp is not second.fp and first.fp.read() == second.fp.read() != b''


async def test_a_loss_is_told_from_the_other_side(ranks):
    match = game('bbbbbrrrrbbbbbbbb')
    recap = await match_recap.build(match, squad(match, ('red0', 'Ming')), 'the bot')
    assert recap.headline == "💀 **Defeat 4-13** on Testmap"
    assert (await match_recap.build(match, squad(match, ('blue0', 'Ming')), 'the bot')
            ).headline == "🏆 **Victory 13-4** on Testmap"
    draw = game('rb' * 12)
    recap = await match_recap.build(draw, squad(draw, ('blue0', 'Ming')), 'the bot')
    assert recap.headline == "🤝 **Draw 12-12** on Testmap"


async def test_a_surrendered_match_is_told_as_it_was_played(ranks):
    match = surrendered(game('bbbbbrb'), 7, 'blue')
    recap = await match_recap.build(match, squad(match, ('red0', 'Ming')), 'the bot')
    assert recap.headline == "💀 **Defeat 1-6** on Testmap"
    assert recap.card.scene.facts.rounds == 7


async def test_the_accolades_are_told_in_words_without_the_picture(ranks, monkeypatch):
    match = game('bbbbb' + 'r' * 13)
    match['players']['all_players'][3]['name'] = '_x_'
    monkeypatch.setattr(match_view, 'accolades', lambda facts, team, squad, *_: {
        0: (Award('clutch', 'Clutch gene', 'won a 1v3 in round 7', '🧊'),
            Award('casts', 'Utility belt', 'used 40 abilities', '🧰')),
        3: (Award('victim', 'Rent free', '7 kills on *you*', '🏠'),),
        None: (Award('team:heist', 'Heist', f'{team} won round 9', '💰'),)})
    recap = await match_recap.build(match, squad(match, ('red0', 'Ming')), 'the bot')
    # Everyone's first one comes before anybody's second.
    first, second, third, last = said(recap)[STOOD_OUT].splitlines()
    assert {first, second} == {'🧊 **Clutch gene** · Ming: won a 1v3 in round 7',
                               '🏠 **Rent free** · \\_x\\_: 7 kills on \\*you\\*'}
    assert third == '💰 **Heist** · red won round 9'
    assert last == '🧰 **Utility belt** · Ming: used 40 abilities'
    monkeypatch.setattr(match_view, 'accolades', lambda *_: {})
    recap = await match_recap.build(match, squad(match, ('red0', 'Ming')), 'the bot')
    assert recap.card and STOOD_OUT not in said(recap)


@pytest.mark.parametrize('first, second, result', [
    ('red1', 'blue0', "🏆 **Victory 12-6** on Testmap"),
    ('blue0', 'red1', "💀 **Defeat 6-12** on Testmap")])
async def test_with_players_on_both_teams_the_recap_is_about_one(ranks, first, second, result):
    """The card, the squad in words and the result are all the first one's team."""
    match = game('rrb' * 6)
    recap = await match_recap.build(
        match, squad(match, (first, 'Ming'), (second, 'Alex')), 'the bot')
    assert recap.headline == result
    team = first[:-1]
    ours = {recap.card.puuids[i] for i in recap.card.scene.squad}
    assert ours == {f'{team}{n}' for n in range(5)}
    assert {dm['account']['puuid'] for dm in recap.squad} == ours | {second}
    assert 'Ming: ' in said(recap)[STOOD_OUT] and 'Alex' not in said(recap)[STOOD_OUT]


async def test_names_cannot_break_the_words(ranks):
    match = game('r' * 13)
    match['players']['all_players'][1]['name'] = '**_oops_**'
    ranks.return_value = ({1: 'Gold 2', 'red1': 'Gold 3'}, [])
    recap = await match_recap.build(match, squad(match, ('red0', '~~Ming~~')), 'the bot')
    ranks = said(recap)[rank_ups.TITLE]
    assert '**\\~\\~Ming\\~\\~**: ' in ranks
    assert '**\\*\\*\\_oops\\_\\*\\***: ' in ranks        # without the tag, like the card


async def test_a_coachs_line_reaches_the_right_player(ranks, monkeypatch):
    match, drawn = game('rrb'), {}

    def draw(scene):
        drawn.update(scene.notes)
        return [Panel(b'picture', range(3))]
    lines = (Note('up', "38% headshots, usually 24%"), Note('goal', "ADR: 120 so far", "3 of 20"))
    notes = AsyncMock(return_value={'red2': lines, 'blue1': lines, 'someone else': lines})
    monkeypatch.setattr(match_view, 'render_card', draw)
    monkeypatch.setattr('match_recap.coach_recap.notes', notes)
    recap = await match_recap.build(match, squad(match, ('red0', 'Ming')), 'the bot')
    assert drawn == {2: lines}
    notes.assert_awaited_once_with('m1', ['red0'], 'the bot')
    # In words too, for who can't see the picture.
    words = recap.card.panels[0][1].splitlines()
    at = next(k for k, line in enumerate(words) if line.startswith('riot-red2 '))
    assert words[at + 1:at + 3] == ["▲ 38% headshots, usually 24%", "🎯 ADR: 120 so far (3 of 20)"]


@pytest.mark.parametrize('card', [True, False])
async def test_a_goal_that_was_reached_is_celebrated(ranks, monkeypatch, card):
    match = game('rrb')
    monkeypatch.setattr('match_recap.coach_recap.notes', AsyncMock(return_value={'red0': (
        Note('down', "To work on: 9% headshots, usually 24%"),
        Note('goal', "ADR: 120 → 140", "Goal reached", 'good', 1.0, "about 400 more damage a game"))}))
    if not card:
        monkeypatch.setattr(match_view, 'render_card', MagicMock(side_effect=ValueError('pen')))
    recap = await match_recap.build(match, squad(match, ('red0', 'Al_x')), 'the bot')
    assert bool(recap.card) is card
    if card:
        words = '\n'.join(text for _, text in recap.card.panels)
        assert "ADR: 120 → 140 (Goal reached): about 400 more damage a game" in words
    words = said(recap)
    assert words['🎯 Goal reached!'] == "**Al\\_x**: about 400 more damage a game"
    assert "**Al\\_x** ▼ To work on: 9% headshots" in words['📈 Against their usual']


@pytest.mark.parametrize('problem', ['slow', 'broken'])
async def test_a_recap_goes_out_without_the_coach(ranks, monkeypatch, problem):
    async def notes(match_id, puuids, client):
        if problem == 'broken':
            raise OSError('disk')
        await asyncio.sleep(5)
    monkeypatch.setattr('match_recap.coach_recap.notes', notes)
    monkeypatch.setattr(match_recap, 'NOTES_SECONDS', 0.05)
    match = game('rrb')
    recap = await match_recap.build(match, squad(match, ('red0', 'Ming')), 'the bot')
    assert recap.card and headlined(recap) == "🏆 **Victory 2-1** on Testmap"


@pytest.mark.parametrize('what', ['drawing', 'replay', 'no rounds', 'slow'])
async def test_without_a_card_the_squad_is_listed_in_its_place(ranks, monkeypatch, what):
    match = game('rrrrrrrrrrrrr')
    if what == 'drawing':
        monkeypatch.setattr(match_view, 'render_card', MagicMock(side_effect=ValueError('pen')))
    elif what == 'replay':
        monkeypatch.setattr(match_view, 'build', MagicMock(side_effect=KeyError('t')))
    elif what == 'no rounds':
        match['rounds'] = []
    else:
        monkeypatch.setattr(match_view, 'CARD_SECONDS', .05)
        monkeypatch.setattr(match_view, 'render_card', lambda *_: time.sleep(.3))
    ranks.return_value = ({1: 'Gold 2'}, [])
    recap = await match_recap.build(match, squad(match, ('red0', 'Ming'), ('red1', 'Alex')), 'the bot')
    parts = recap.message()
    assert set(parts) == {'view', 'allowed_mentions'} and not recap_pictures(parts)
    assert headlined(recap) == "🏆 **Victory 13-0** on Testmap"
    assert list(said(recap)) == [rank_ups.TITLE, '👥 Squad', '-# Competitive · 22 min']
    assert buttons(parts['view'])[-1] == 'Tracker.gg'
    lines = said(recap)['👥 Squad'].splitlines()
    assert re.fullmatch(r'\*\*Ming\*\* \(Jett\): \d+/\d+/\d+ • 🥇 Gold 1', lines[0])
    assert len(lines) == 5 and lines[2].startswith('**riot-red2**')


async def test_a_match_without_a_result_is_still_posted(ranks):
    match = game('rb')
    match['rounds'], match['teams'] = [], {}
    recap = await match_recap.build(match, squad(match, ('red0', 'Ming')), 'the bot')
    assert recap.headline == "**Match over** on Testmap"
    assert list(said(recap))[0] == '👥 Squad'


async def test_art_that_takes_too_long_is_done_without(ranks, monkeypatch):
    class Slow(FakeArt):
        def map_splash(self, name):
            time.sleep(1)
            return super().map_splash(name)
    monkeypatch.setattr(match_view, 'assets', Slow())
    monkeypatch.setattr(match_view, 'ART_SECONDS', .1)
    match, start = game('rrb'), time.monotonic()
    recap = await match_recap.build(match, squad(match, ('red0', 'Ming')), 'the bot')
    assert recap.card and time.monotonic() - start < .9


@pytest.mark.parametrize('parties, called', [('aaaaa', '5 stack'), ('aaaab', 'Team'), ('', 'Team')])
async def test_who_queued_together_is_called_a_stack(ranks, parties, called):
    match = game('rrbrr')
    for player, party in zip(match['players']['all_players'], parties):
        player['party_id'] = party
    recap = await match_recap.build(match, squad(match, ('red0', 'Ming')), 'the bot')
    assert recap.card.scene.tiles()[-1].name == called


async def test_a_card_does_without_the_portraits_nobody_could_load(ranks, monkeypatch):
    class Faceless(FakeArt):
        def agent_portrait(self, name):
            return None if name in ('Jett', 'Sova') else super().agent_portrait(name)
    whole = await match_recap.build(game('rrbrr'), squad(game('rrbrr'), ('red0', 'Ming')), 'the bot')
    monkeypatch.setattr(match_view, 'assets', Faceless())
    recap = await match_recap.build(game('rrbrr'), squad(game('rrbrr'), ('red0', 'Ming')), 'the bot')
    assert not all(recap.card.scene.art.portraits.values())
    assert [words for _, words in recap.card.panels] == [words for _, words in whole.card.panels]


async def test_everything_on_a_card_is_loaded_before_it_is_drawn(ranks, monkeypatch):
    """The icon of a gun can be a download, and nobody else could draw meanwhile."""
    monkeypatch.setattr('highlights.award_icon', MagicMock(side_effect=AssertionError))
    match = game('rrbrr')
    recap = await match_recap.build(match, squad(match, ('red0', 'Ming')), 'the bot')
    assert len(recap.card.panels) == 3


async def test_the_card_is_drawn_off_the_event_loop(ranks, monkeypatch):
    workers = set()

    def spy(name):
        original = getattr(match_view, name)

        def run(*args):
            workers.add(threading.get_ident())
            return original(*args)
        monkeypatch.setattr(match_view, name, run)
    for name in ('build', 'render_card'):
        spy(name)
    match = game('rrb')
    await match_recap.build(match, squad(match, ('red0', 'Ming')), 'the bot')
    assert workers and threading.get_ident() not in workers


# ---------------------------------------------------------------------------
# Rank-ups, which can come minutes later
# ---------------------------------------------------------------------------

async def test_rank_ups_known_in_time_are_in_the_recap(ranks):
    match = game('r' * 13)
    ranks.return_value = ({1: 'Gold 2'}, [])
    recap = await match_recap.build(match, squad(match, ('red0', 'Ming')), 'the bot')
    assert recap.card.scene.promoted == {0: 'Gold 2'}
    assert 'ranked up to Gold 2' in str([words for _, words in recap.card.panels])
    title, text = next(iter(said(recap).items()))
    assert title == rank_ups.TITLE and '**Ming**: Gold 1 → ' in text and '**Gold 2**' in text


async def test_a_late_rank_up_is_drawn_on_the_same_card(ranks):
    match = game('r' * 13)
    ranks.return_value = ({1: 'Gold 2'}, [])
    recap = await match_recap.build(match, squad(match, ('red0', 'Ming')), 'the bot')
    later = await recap.promoting({1: 'Gold 2', 'red3': None})       # who isn't linked
    assert later.card.scene.promoted == {0: 'Gold 2', 3: None}
    assert later.card.scene._replace(promoted={}) == recap.card.scene._replace(promoted={})
    assert recap.card.scene.promoted == {0: 'Gold 2'}                # which can still be sent
    assert [p for p, _ in later.card.panels] != [p for p, _ in recap.card.panels]
    assert (await recap.in_words().promoting({1: 'Gold 2'})).drawn is False


# ---------------------------------------------------------------------------
# The page
# ---------------------------------------------------------------------------

@pytest.fixture
def saved(monkeypatch):
    """One match with a saved replay, and nobody linked."""
    replays = {'m1': build(game('rrbrrbrrrrbrrrrr'))}

    async def get(match_id):
        return replays.get(match_id)
    monkeypatch.setattr(valorant_client, 'get_replay', get)
    db = MagicMock()
    db.get_linked_accounts.return_value = [
        {'puuid': 'red0', 'discord_id': 1, 'username': 'riot-red0'}]
    monkeypatch.setattr('replay_view.database_manager', db)
    return replays


def client():
    it = MagicMock()
    it.get_user.return_value = MagicMock(display_name='Ming')
    return it


async def test_the_page_has_a_picture_and_a_button_for_every_view(saved, monkeypatch, tmp_path):
    maps.stand_in(monkeypatch, MagicMock(), Everyone(tmp_path / 'vstats.json'))
    for view in match_view.VIEWS:
        page, files = await build_page('m1', view, None, client())
        assert shown(page) == "### Testmap: Victory 13-3"
        assert [f.filename for f in files] == [f"match-{view}.png"]
        buttons = controls(page)
        assert list(buttons) == [f"shooty:match:{name}:m1" for name in match_view.VIEWS]
        assert [key for key, c in buttons.items() if c.get('disabled')] == [f"shooty:match:{view}:m1"]
        assert not re.search(r'(?<!riot-)(red|blue)\d', str(page.to_components()))    # no PUUIDs


async def test_the_scores_can_be_read_without_seeing_the_picture(saved):
    page, _ = await build_page('m1', 'scores', None, client())
    gallery = next(i for i in page.walk_children() if isinstance(i, discord.ui.MediaGallery))
    text = gallery.items[0].description
    assert text.startswith('Ming: ') and len(text.splitlines()) == 10 and 'ACS' in text


async def test_the_play_of_the_match_is_told_in_words_too(saved):
    clutch = ('red', *[(5 + i, f'blue{i}', f'red{i + 1}') for i in range(4)],
              *((60 + i, 'red0', f'blue{i}') for i in range(5)))
    saved['m2'] = build(scored(raw_match(('red', *wipe('blue')), clutch, match_id='m2')))
    said = {}
    for match_id in ('m1', 'm2'):
        page, _ = await build_page(match_id, 'rounds', None, client())
        gallery = next(i for i in page.walk_children() if isinstance(i, discord.ui.MediaGallery))
        said[match_id] = gallery.items[0].description
    assert said['m1'] == "Rounds of this match"         # a match nobody turned
    assert said['m2'].startswith("Rounds of this match. Play of the match: Ming won a 1v5 in round 2, ")


async def test_two_of_us_can_face_off(saved):
    for linked, offered in ((('red0', 'red1', 'blue0'), True), (('red0', 'blue0'), False)):
        replay_view.database_manager.get_linked_accounts.return_value = [
            {'puuid': puuid, 'discord_id': k, 'username': 'x'} for k, puuid in enumerate(linked, 1)]
        page, _ = await build_page('m1', 'scores', None, client())
        assert ('shooty:faceoff:open:m:m1' in controls(page)) == offered


async def test_a_match_without_a_replay_says_so(saved):
    page, files = await build_page('gone', 'scores', None, client())
    assert "No stats for this match" in shown(page) and not files and not controls(page)


async def test_a_view_that_cannot_be_drawn_leaves_the_others_open(saved, monkeypatch):
    monkeypatch.setattr(match_view, 'render_view', MagicMock(side_effect=ValueError('pen')))
    page, files = await build_page('m1', 'duels', None, client())
    assert "couldn't be drawn" in shown(page) and not files
    assert len(controls(page)) == len(match_view.VIEWS)


async def test_views_are_drawn_once_unless_art_was_missing(saved, monkeypatch):
    draw = MagicMock(side_effect=match_view.render_view)
    monkeypatch.setattr(match_view, 'render_view', draw)
    for _ in range(2):
        await build_page('m1', 'team', None, client())
    assert draw.call_count == 1

    class Down(FakeArt):
        def agent_icon(self, name):
            return None
    monkeypatch.setattr(match_view, 'assets', Down())
    for _ in range(2):
        await build_page('m1', 'team', None, client())
    assert draw.call_count == 3


def interaction():
    it = MagicMock()
    it.response.defer, it.followup.send = AsyncMock(), AsyncMock()
    it.guild, it.client = None, client()
    return it


async def test_the_button_of_every_recap_ever_opens_the_page_privately(saved):
    custom_id = 'shooty:advstats:m1'         # posted long before the page existed
    match = AdvancedStatsButton.__discord_ui_compiled_template__.fullmatch(custom_id)
    button = await AdvancedStatsButton.from_custom_id(MagicMock(), MagicMock(), match)
    assert button.item.custom_id == custom_id
    it = interaction()
    await button.callback(it)
    it.response.defer.assert_awaited_once_with(ephemeral=True, thinking=True)
    sent = it.followup.send.await_args.kwargs
    assert sent['ephemeral'] is True and len(sent['files']) == 1
    assert shown(sent['view']) == "### Testmap: Victory 13-3"


async def test_a_page_that_cannot_open_says_so(saved, monkeypatch):
    monkeypatch.setattr(match_view, 'build_page', AsyncMock(side_effect=OSError('disk')))
    it = interaction()
    await AdvancedStatsButton('m1').callback(it)
    assert "Try again" in it.followup.send.await_args.args[0]
    assert it.followup.send.await_args.kwargs['ephemeral'] is True


async def test_view_buttons_carry_their_whole_state():
    pattern = MatchViewButton.__discord_ui_compiled_template__
    for view, expected in (('duels', 'duels'), ('gone', 'scores')):     # a view we once had
        match = pattern.fullmatch(f'shooty:match:{view}:3f2a-11')
        button = await MatchViewButton.from_custom_id(MagicMock(), MagicMock(), match)
        assert (button.match_id, button.shown) == ('3f2a-11', expected)
    longest = MatchViewButton('a' * 48, 'scores').item.custom_id
    assert len(longest) <= 100


def test_no_other_control_answers_to_these_ids():
    for item in TREND_ITEMS:
        for custom_id in ('shooty:match:scores:m1', 'shooty:advstats:m1'):
            assert not item.__discord_ui_compiled_template__.fullmatch(custom_id)


def test_a_map_name_cannot_break_the_headline():
    played = flow(build(game('r')), 'red')
    assert headline(played, '*Bind*') == "🏆 **Victory 1-0** on \\*Bind\\*"

"""The words of a match recap. The card and all of it together are in test_match_view."""

import pytest

import match_recap
from match_recap import Score, comment


def every(score, game_number, monkeypatch):
    """Everything a comment can say about this result."""
    said = set()
    for pick in range(4):
        monkeypatch.setattr(match_recap.random, 'choice', lambda lines: lines[pick % len(lines)])
        name, text = comment(score, game_number).split('\n', 1)
        assert name == ("**🏆 GG**" if score.won else "**😅 Tough Loss**")
        assert '{' not in text and f'{score.us}-{score.them}' not in text   # the headline has it
        said.add(text)
    return said


@pytest.mark.parametrize('won', [True, False])
def test_a_comment_knows_a_close_game_from_a_one_sided_one(monkeypatch, won):
    def result(winner, loser):
        return Score(won, *((winner, loser) if won else (loser, winner)))
    close, normal, stomp = (every(result(13, n), 2, monkeypatch) for n in (11, 8, 5))
    assert not close & normal and not normal & stomp and not close & stomp


def test_a_long_night_ends_on_a_win_and_never_on_a_loss(monkeypatch):
    lost = [every(Score(False, 8, 13), n, monkeypatch) for n in (1, 2, 4)]
    assert all('warm' in text.lower() or 'rust' in text for text in lost[0])
    assert not any('warm' in text.lower() for text in lost[1] | lost[2])
    assert all('4' in text for text in lost[2])
    won = [every(Score(True, 13, 8), n, monkeypatch) for n in (1, 2, 4)]
    assert all(len(text.splitlines()) == 1 for text in won[0] | won[1])
    assert all(len(text.splitlines()) == 2 for text in won[2])


@pytest.mark.parametrize('seconds, text', [(90, '1m 30s'), (7320, '2h 2m')])
def test_facts_are_what_is_known(seconds, text):
    assert match_recap._facts({'mode': 'Competitive', 'game_length': seconds}) == (
        f'-# Competitive • {text}')
    assert match_recap._facts({}) == ''

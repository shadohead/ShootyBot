"""Tests for the post-match recap rendering helpers."""
import match_stats_display as msd


def test_recap_view_none_without_match_id():
    assert msd.recap_view(None) is None
    assert msd.recap_view("") is None


def test_recap_view_encodes_match_id_in_button():
    view = msd.recap_view('match-xyz')
    assert view is not None
    assert [button.custom_id for button in view.children] == [
        'shooty:advstats:match-xyz', 'shooty:review:match-xyz', 'shooty:replay:match-xyz']

"""Where a match's rounds were posted, one thread for each server."""

from types import SimpleNamespace

import pytest

import replay_posts
import replay_store
from database import DatabaseManager
from replay_store import Thread


@pytest.fixture
def db(tmp_path, monkeypatch):
    manager = DatabaseManager(str(tmp_path / 'threads.db'))
    monkeypatch.setattr(replay_posts, 'database_manager', manager)
    return manager


def test_every_server_has_its_own_thread_for_a_match(db):
    replay_store.save_thread(db, Thread('m1', 5, 70, 0, False))
    replay_store.save_thread(db, Thread('m1', 6, 80, 24, True))
    here, there, other = (SimpleNamespace(id=n) for n in (5, 6, 7))
    assert replay_posts.rounds_link('m1', here) == 'https://discord.com/channels/5/70'
    assert replay_posts.rounds_link('m1', there) == 'https://discord.com/channels/6/80'
    assert replay_posts.rounds_link('m1', other) is replay_posts.rounds_link('m2', here) is None


def test_a_thread_is_unfinished_until_it_is_done_or_gone(db):
    first, second = Thread('m1', 5, 70, 0, False), Thread('m2', 5, 71, 12, False)
    for thread in (first, second):
        replay_store.save_thread(db, thread)
    replay_store.save_thread(db, first._replace(posted=9))
    assert replay_store.unfinished_threads(db) == [first._replace(posted=9), second]
    replay_store.save_thread(db, first._replace(posted=24, done=True))
    replay_store.forget_thread(db, second)
    assert replay_store.unfinished_threads(db) == []
    assert replay_store.thread_of(db, 'm1', 5) == first._replace(posted=24, done=True)
    assert replay_store.thread_of(db, 'm2', 5) is None


def test_the_button_is_a_link_once_there_is_somewhere_to_go():
    plain = replay_posts.rounds_button('m1', None, "1. Ascent")
    assert (plain.item.label, plain.custom_id) == ("1. Ascent", 'shooty:replay:m1')
    link = replay_posts.rounds_button('m1', 'https://discord.com/channels/5/70')
    assert (link.label, link.url, link.custom_id) == (
        "All rounds", 'https://discord.com/channels/5/70', None)


def test_a_recap_has_its_buttons_unless_the_match_is_unknown():
    assert replay_posts.recap_buttons(None) == replay_posts.recap_buttons('') == []
    plain, linked = (replay_posts.recap_buttons('m1', link) for link in (None, 'https://discord.test'))
    assert [b.custom_id for b in plain] == [
        'shooty:advstats:m1', 'shooty:review:m1', 'shooty:replay:m1', None]
    assert plain[3].url == 'https://tracker.gg/valorant/match/m1'
    assert linked[2].url == 'https://discord.test'
    assert len(replay_posts.recap_buttons('m1', invite=True)) == 5      # all a row can have

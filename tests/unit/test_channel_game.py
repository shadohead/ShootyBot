"""What a channel is for: said in its setup, seen from what people did, or guessed
from its name. Nothing else about Valorant asks anywhere else."""

import random
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

import channel_game
from channel_game import HOUR, ChannelGames, Queue, Record, records
from context_manager import ContextManager, ShootyContext
from database import DatabaseManager
from tests.evenings import JUNO, KAI, MIKA, NOVA, match, session

DAY = 24 * HOUR
FRIENDS = range(5)
VALORANT, GYM, GYM_ONLY = 1, 2, 3


def evenings(seed, days=400, gym_before=None):
    """More than a year of the same friends. On half of all days some of them play,
    and usually they queue for it first. ``gym_before`` is how many hours earlier
    they queue for the gym on the days they play; otherwise they go whenever."""
    luck, queues, matches = random.Random(seed), [], []

    def queue(channel, at, people):
        taps = sorted((at + luck.uniform(0, 30 * 60), user) for user in people)
        queues.append(Queue(channel, taps, at + 20 * HOUR))
        return taps[1][0]
    for day in range(days):
        people = luck.sample(FRIENDS, luck.choice((2, 3, 4)))
        at = day * DAY + luck.gauss(20, 1.5) * HOUR
        plays = luck.random() < 0.5
        if gym_before is None and luck.random() < 0.6:
            queue(GYM, day * DAY + 18 * HOUR, luck.sample(FRIENDS, 3))
        if plays and gym_before is not None:
            queue(GYM, at - gym_before * HOUR, people)
        if plays:
            if luck.random() < 0.7:
                at = queue(VALORANT, at, people) + luck.uniform(0.1, 1.5) * HOUR
            for k in range(luck.choice((1, 2, 3))):
                matches.append((at + 0.8 * k * HOUR, set(people)))
        elif luck.random() < 0.3:           # nobody came in the end
            queue(VALORANT, at, people)
    return sorted(queues, key=lambda q: q.taps[0]), matches


@pytest.mark.parametrize('seed', range(4))
@pytest.mark.parametrize('gym_before', [None, 1, 2, 4])
def test_the_same_friends_at_the_gym_do_not_make_it_a_valorant_channel(
        db, seed, gym_before):
    games = ChannelGames()
    games.records = records(*evenings(seed, gym_before=gym_before))
    assert games.records[GYM].chance > 10                       # they do play afterwards
    assert [c.id for c in games.valorant_channels(server('one', 'two'))] == [VALORANT]


@pytest.mark.parametrize('hour', range(16, 24))
def test_going_to_the_gym_and_playing_later_without_a_queue_is_chance(hour):
    luck = random.Random(hour)
    queues, matches = [], []
    for day in range(500):
        if luck.random() < 0.6:
            at = day * DAY + hour * HOUR
            queues.append(Queue(GYM_ONLY, sorted((at + luck.uniform(0, HOUR), user)
                                                 for user in luck.sample(FRIENDS, 3)), at + DAY))
        if luck.random() < 0.5:
            matches.append((day * DAY + luck.gauss(20, 2) * HOUR,
                            set(luck.sample(FRIENDS, luck.choice((2, 3, 4))))))
    assert not records(queues, matches)[GYM_ONLY].clear


@pytest.mark.parametrize('record, clear', [
    (Record(9, 0), False), (Record(10, 0), True),               # too few to say anything
    (Record(20, 10), True), (Record(18, 10), False),            # that much is luck
    (Record(1300, 1000), False), (Record(1450, 1000), True),    # certain, but hardly any more
    (Record(159, 92), True)])
def test_when_a_record_is_clear(record, clear):
    assert record.clear == clear


# --- the saved queues -------------------------------------------------------------

@pytest.fixture
def db(tmp_path, monkeypatch):
    db = DatabaseManager(str(tmp_path / 'bot.db'))
    monkeypatch.setattr(channel_game, 'database_manager', db)
    return db


def lived(db, channel, days_ago, people, played_after=None, name=None, end=True):
    """One evening's queue as the bot keeps it, and maybe a match some hours later."""
    start = datetime.now(timezone.utc) - timedelta(days=days_ago)
    name = name or f'{channel}-{days_ago}'
    closed = start + timedelta(hours=20)
    session(db, people, start, closed if end else None, channel, name)
    with db._get_connection() as conn:
        for k, person in enumerate(people):
            # Whoever starts it is only written down when it ends.
            joined = closed if k == 0 else start + timedelta(minutes=k)
            conn.execute("UPDATE session_participants SET joined_at = ? WHERE session_id = ? "
                         "AND discord_id = ?", (joined.isoformat(), name, person.id))
    if played_after:
        match(db, people, start + timedelta(hours=played_after), name=f'match-{name}')


async def test_what_is_saved_is_enough_to_know(db):
    """The answer is there right after a start, without a new match."""
    for day in range(12):
        # Never at the same time in another week, so never by chance.
        lived(db, 1, 30 + 1.2 * day, [NOVA, MIKA], played_after=1)
        lived(db, 2, 30.2 + 1.2 * day, [JUNO, KAI], played_after=5)
    lived(db, 3, 27.5, [NOVA, MIKA], played_after=2, end=False)       # never ended
    games = ChannelGames()
    await games.learn()
    assert games.records[1] == Record(12, 0) and games.records[1].clear
    assert games.records[2].led == 0                    # five hours later is another matter
    assert games.records[3].led == 1 and not games.records[3].clear


async def test_a_database_that_fails_keeps_what_is_known_and_is_asked_again(db, monkeypatch):
    lived(db, 1, 30, [NOVA, MIKA], played_after=1)
    games = ChannelGames()
    monkeypatch.setattr(db, '_get_connection', lambda: 1 / 0)
    await games.learn()
    assert games.records == {}
    monkeypatch.undo()
    monkeypatch.setattr(channel_game, 'database_manager', db)
    await games.learn()
    assert games.records[1].led == 1
    lived(db, 1, 40, [NOVA, MIKA], played_after=1)
    await games.learn()                                 # once a day is enough
    assert games.records[1].led == 1
    games._learned_at -= channel_game.LEARN_AGAIN + 1
    await games.learn()
    assert games.records[1].led == 2


# --- the answer ---------------------------------------------------------------------

def server(*names):
    return SimpleNamespace(text_channels=[SimpleNamespace(id=i, name=name)
                                          for i, name in enumerate(names, 1)])


def answer(db, guild, learned=(), **games):
    for channel_id, game in games.items():
        db.save_channel_settings(int(channel_id[1:]), game_name=game)
    ours = ChannelGames()
    ours.records = {channel_id: Record(100 + channel_id, 20) for channel_id in learned}
    return [c.name for c in ours.valorant_channels(guild)]


def test_what_is_set_wins_in_both_directions(db):
    guild = server('general', 'shooty-lounge', 'valorant', 'gaming')
    assert answer(db, guild) == ['shooty-lounge', 'valorant']
    assert answer(db, guild, learned=[4]) == ['gaming', 'shooty-lounge', 'valorant']
    assert answer(db, guild, learned=[1, 4]) == ['gaming', 'shooty-lounge', 'valorant']
    # Not here, whatever its name and its past say.
    assert answer(db, guild, learned=[4], c3='Gym', c4='League of Legends') == ['shooty-lounge']
    # And here, so names are no longer needed, but what is known stays known.
    assert answer(db, guild, learned=[2], c1='valorant') == ['general', 'shooty-lounge']


@pytest.mark.parametrize('name, ours', [
    ('shooty', True), ('Shooty-Valorant', True), ('valorant-gym', True), ('shooty-gym', False),
    ('shooty-lol', False), ('league-shooty', False), ('fitness', False), ('general', False)])
def test_a_name_is_only_a_careful_guess(db, name, ours):
    assert bool(answer(db, server(name))) == ours


def test_nobody_is_for_valorant_outside_a_server(db):
    assert ChannelGames().valorant_channels(None) == []
    assert not ChannelGames().is_valorant(None, 1)


def test_only_queues_for_valorant_are_its_business(db, monkeypatch):
    contexts = ContextManager()
    monkeypatch.setattr(channel_game, 'context_manager', contexts)
    guild = server('valorant', 'gym', 'valorant-2')
    guild.get_channel = {c.id: c for c in guild.text_channels}.get
    for channel_id, people in ((1, {NOVA}), (2, {NOVA, MIKA}), (3, set())):
        contexts.contexts[channel_id] = ShootyContext(channel_id)
        contexts.contexts[channel_id].bot_soloq_user_set = people
    assert [(c.name, context.users) for c, context in ChannelGames().queues(guild)] == [
        ('valorant', {NOVA})]


def test_the_question_comes_once_and_only_with_a_reason(db):
    guild, games = server('gaming', 'chat', 'valorant', 'gym'), ChannelGames()
    games.records = {1: Record(1, 0), 2: Record(0, 0), 3: Record(1, 0), 4: Record(3, 2)}
    db.save_channel_settings(4, game_name='GYM')
    asked = [[games.should_ask(guild, i) for i in (1, 2, 3, 4, 5)] for _ in range(2)]
    assert asked == [[True, False, False, False, False], [False] * 5]


# --- open queues --------------------------------------------------------------------

@pytest.mark.parametrize('hours, deleted, open_', [
    (1, False, True), (23, False, True), (25, False, False), (1, True, False)])
def test_a_queue_nobody_can_or_did_use_is_not_open(hours, deleted, open_):
    context = ShootyContext(1)
    context.current_st_message_id = 5
    assert not context.is_open()                        # nobody is in it
    context.add_soloq_user(NOVA)
    context.last_active = {NOVA.id: time.time() - hours * 3600}
    context.deleted_message_id = 5 if deleted else 4
    assert context.is_open() == open_

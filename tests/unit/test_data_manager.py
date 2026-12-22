"""Players and sessions over a real database."""


def test_accounts_are_what_the_database_has(temp_manager):
    manager, db = temp_manager
    user = manager.get_user(1)
    assert user.get_primary_account() is None and user.get_all_accounts() == []
    assert user.link_valorant_account("Player1", "NA1", "p1")
    assert user.link_valorant_account("Player2", "EU1", "p2", set_primary=False)
    assert user.get_primary_account()['username'] == "Player1"
    # Typed another way than it was linked, it is still the same account.
    assert user.set_primary_account("player2", "eu1")
    assert not user.set_primary_account("Somebody", "else")
    assert [(a['username'], a['is_primary']) for a in user.get_all_accounts()] == [
        ("Player2", 1), ("Player1", 0)]
    assert user.remove_valorant_account("Player2", "EU1")
    assert user.get_primary_account()['username'] == "Player1"
    assert db.get_user(1)['valorant_accounts'] == user.get_all_accounts()


def test_sessions_started_are_counted(temp_manager):
    manager, db = temp_manager
    manager.get_user(1).increment_session_count()
    assert manager.get_user(1).total_sessions == db.get_user(1)['total_sessions'] == 1


def test_a_session_is_kept_from_start_to_end(temp_manager):
    manager, _ = temp_manager
    started = manager.create_session(123, 1, game_name="VALORANT", party_size=2)
    session = manager.get_session(started.session_id)       # as after a restart
    assert (session.channel_id, session.started_by, session.game_name, session.party_size) == (
        123, 1, "VALORANT", 2)
    for user in (1, 2, 1):
        session.add_participant(user)
    assert session.participants == [1, 2] and session.end_time is None
    session.end_session(party_size=3)
    assert session.end_time and session.duration_minutes == 0 and not session.was_full
    session.end_session(party_size=2)
    assert manager.get_session(session.session_id) == session and session.was_full
    assert manager.get_session('never started') is None


def test_a_channels_sessions_come_newest_first(temp_manager):
    manager, _ = temp_manager
    ids = [manager.create_session(10, user).session_id for user in (1, 2, 3)]
    manager.create_session(11, 1)
    assert [s.session_id for s in manager.get_channel_sessions(10, limit=2)] == [ids[2], ids[1]]

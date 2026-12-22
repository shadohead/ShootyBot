"""Players and queue sessions, the way the rest of the bot sees them.

Everything is kept in the database (``database``), and every change goes there
at once. A player that was looked up stays in memory, because their accounts
are needed all the time.
"""

import uuid
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from database import database_manager


class UserData:
    """A Discord user, with their linked Riot accounts."""

    def __init__(self, discord_id: int) -> None:
        self.discord_id = discord_id
        self._load()

    def _load(self) -> None:
        saved = database_manager.get_user(self.discord_id)
        if saved is None:
            database_manager.create_or_update_user(self.discord_id)
            saved = {}
        self.valorant_accounts: List[Dict[str, Any]] = saved.get('valorant_accounts', [])
        self.total_sessions: int = saved.get('total_sessions', 0)

    def link_valorant_account(self, username: str, tag: str, puuid: str,
                              set_primary: bool = True) -> bool:
        linked = database_manager.link_valorant_account(
            self.discord_id, username, tag, puuid, set_primary)
        self._load()
        return linked

    def remove_valorant_account(self, username: str, tag: str) -> bool:
        removed = database_manager.remove_valorant_account(self.discord_id, username, tag)
        self._load()
        return removed

    def set_primary_account(self, username: str, tag: str) -> bool:
        """Make one of the linked accounts the primary one."""
        for account in self.valorant_accounts:
            if (account['username'].lower(), account['tag'].lower()) == (username.lower(), tag.lower()):
                return self.link_valorant_account(
                    account['username'], account['tag'], account['puuid'])
        return False

    def get_primary_account(self) -> Optional[Dict[str, Any]]:
        return next((a for a in self.valorant_accounts if a['is_primary']),
                    self.valorant_accounts[0] if self.valorant_accounts else None)

    def get_all_accounts(self) -> List[Dict[str, Any]]:
        return self.valorant_accounts.copy()

    def increment_session_count(self) -> None:
        database_manager.increment_user_stats(self.discord_id, sessions=1)
        self._load()


@dataclass
class SessionData:
    """A queue from /st to /stend."""
    session_id: str
    channel_id: int
    started_by: int
    start_time: str
    end_time: Optional[str] = None
    game_name: Optional[str] = None
    party_size: int = 5
    was_full: bool = False
    duration_minutes: int = 0
    participants: List[int] = field(default_factory=list)

    def _reload(self) -> None:
        self.__dict__.update(database_manager.get_session(self.session_id) or {})

    def add_participant(self, discord_id: int) -> None:
        database_manager.add_session_participant(self.session_id, discord_id)
        self._reload()

    def end_session(self, party_size: int) -> None:
        """End it. It was full if as many as ``party_size`` were ever in it."""
        database_manager.end_session(self.session_id, len(self.participants) >= party_size)
        self._reload()


class DataManager:
    def __init__(self) -> None:
        self._users: Dict[int, UserData] = {}

    def get_user(self, discord_id: int) -> UserData:
        if discord_id not in self._users:
            self._users[discord_id] = UserData(discord_id)
        return self._users[discord_id]

    def create_session(self, channel_id: int, started_by: int, game_name: Optional[str] = None,
                       party_size: int = 5) -> SessionData:
        session_id = str(uuid.uuid4())
        database_manager.create_session(session_id, channel_id, started_by, game_name, party_size)
        return self.get_session(session_id)

    def get_session(self, session_id: str) -> Optional[SessionData]:
        saved = database_manager.get_session(session_id)
        return SessionData(**saved) if saved else None

    def get_channel_sessions(self, channel_id: int, limit: int = 10) -> List[SessionData]:
        """The newest sessions of a channel."""
        return [self.get_session(session['session_id'])
                for session in database_manager.get_channel_sessions(channel_id, limit)]


# Global data manager instance
data_manager = DataManager()

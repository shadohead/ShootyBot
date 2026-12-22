import pytest
from unittest.mock import Mock, AsyncMock
from datetime import datetime
import atexit
import tempfile
import os
import shutil

# Tests may run beside a live bot, so they never get its data or its keys: config
# reads these before any .env. Every process has its own folder, so they can also
# run side by side (pytest -n 8). LIVE_TESTS=1 keeps the keys, for the tests that
# compare with real matches.
os.environ['DATA_DIR'] = tempfile.mkdtemp(prefix='shootybot-tests-')
atexit.register(shutil.rmtree, os.environ['DATA_DIR'], ignore_errors=True)
if not os.getenv('LIVE_TESTS'):
    os.environ['BOT_TOKEN'] = os.environ['HENRIK_API_KEY'] = ''

# matplotlib draws the kind of dates it was first imported with, so that must not
# happen in a test with a frozen clock.
import matplotlib.dates  # noqa: F401,E402

import config
import database
import data_manager


@pytest.fixture
def mock_discord_user():
    """Create a mock Discord user object"""
    user = Mock()
    user.id = 123456789
    user.name = "TestUser"
    user.discriminator = "0001"
    user.mention = "<@123456789>"
    user.avatar_url = "https://example.com/avatar.png"
    return user


@pytest.fixture
def mock_discord_member():
    """Create a mock Discord member object"""
    member = Mock()
    member.id = 123456789
    member.name = "TestUser"
    member.discriminator = "0001"
    member.mention = "<@123456789>"
    member.avatar_url = "https://example.com/avatar.png"
    member.guild = Mock()
    member.guild.id = 987654321
    member.guild.name = "Test Guild"
    return member


@pytest.fixture
def discord_member_factory():
    """Factory to create mock Discord members with custom ids and names"""
    def _factory(user_id: int = 123456789, name: str = "TestUser"):
        member = Mock()
        member.id = user_id
        member.name = name
        member.display_name = name
        member.discriminator = "0001"
        member.mention = f"<@{user_id}>"
        member.avatar_url = "https://example.com/avatar.png"
        member.guild = Mock()
        member.guild.id = 987654321
        member.guild.name = "Test Guild"
        return member

    return _factory


@pytest.fixture
def mock_discord_channel():
    """Create a mock Discord channel object"""
    channel = AsyncMock()
    channel.id = 111222333
    channel.name = "test-channel"
    channel.guild = Mock()
    channel.guild.id = 987654321
    channel.send = AsyncMock()
    channel.fetch_message = AsyncMock()
    return channel


@pytest.fixture
def mock_discord_message():
    """Create a mock Discord message object"""
    message = AsyncMock()
    message.id = 555666777
    message.content = "Test message"
    message.author = Mock()
    message.author.id = 123456789
    message.channel = Mock()
    message.channel.id = 111222333
    message.edit = AsyncMock()
    message.add_reaction = AsyncMock()
    message.clear_reactions = AsyncMock()
    return message


@pytest.fixture
def mock_discord_reaction():
    """Create a mock Discord reaction object"""
    reaction = Mock()
    reaction.emoji = "👍"
    reaction.message = Mock()
    reaction.message.id = 555666777
    reaction.count = 1
    return reaction


@pytest.fixture
def mock_discord_context():
    """Create a mock Discord command context"""
    ctx = AsyncMock()
    ctx.author = Mock()
    ctx.author.id = 123456789
    ctx.author.name = "TestUser"
    ctx.channel = AsyncMock()
    ctx.channel.id = 111222333
    ctx.guild = Mock()
    ctx.guild.id = 987654321
    ctx.send = AsyncMock()
    ctx.reply = AsyncMock()
    # A prefix command: no interaction. Left to AsyncMock, the synchronous
    # interaction.response.is_done() would return an un-awaited coroutine.
    ctx.interaction = None
    return ctx


@pytest.fixture
def temp_data_dir():
    """Create a temporary directory for test data files"""
    temp_dir = tempfile.mkdtemp()
    yield temp_dir
    shutil.rmtree(temp_dir)


@pytest.fixture
def sample_channel_data():
    """Sample channel data for testing"""
    return {
        "111222333": {
            "solo_users": ["123456789", "987654321"],
            "full_stack_users": ["111111111"],
            "required_users": 5,
            "channel_id": 111222333,
            "description": "Test Channel"
        }
    }


@pytest.fixture
def sample_user_data():
    """Sample user data for testing"""
    return {
        "123456789": {
            "discord_id": "123456789",
            "valorant_accounts": [
                {
                    "name": "TestPlayer",
                    "tag": "NA1",
                    "puuid": "test-puuid-123",
                    "region": "na",
                    "account_level": 100,
                    "linked_at": "2024-01-01T00:00:00",
                    "is_primary": True
                }
            ]
        }
    }


@pytest.fixture
def sample_session_data():
    """Sample session data for testing"""
    return {
        "session_123": {
            "id": "session_123",
            "channel_id": "111222333",
            "started_at": "2024-01-01T10:00:00",
            "ended_at": "2024-01-01T12:00:00",
            "participants": ["123456789", "987654321"],
            "duration_minutes": 120
        }
    }


@pytest.fixture
def mock_valorant_api_response():
    """Mock Valorant API response for testing"""
    return {
        "status": 200,
        "data": {
            "account": {
                "puuid": "test-puuid-123",
                "gameName": "TestPlayer",
                "tagLine": "NA1"
            },
            "level": 100,
            "progress": {
                "level": 100,
                "xp": 5000
            }
        }
    }


@pytest.fixture
def mock_match_history_response():
    """Mock match history response for testing"""
    return {
        "status": 200,
        "data": [
            {
                "meta": {
                    "id": "match_123",
                    "started_at": "2024-01-01T10:00:00",
                    "season": {
                        "short": "e5a3"
                    }
                },
                "stats": {
                    "puuid": "test-puuid-123",
                    "team": "Red",
                    "score": 25,
                    "kills": 20,
                    "deaths": 10,
                    "assists": 5
                },
                "teams": {
                    "red": {"won": True, "rounds": {"won": 13, "lost": 7}},
                    "blue": {"won": False, "rounds": {"won": 7, "lost": 13}}
                }
            }
        ]
    }


@pytest.fixture
def mock_filelock(mocker):
    """Mock filelock for testing"""
    mock = mocker.patch('filelock.FileLock')
    mock.return_value.__enter__ = Mock()
    mock.return_value.__exit__ = Mock()
    return mock


@pytest.fixture
async def async_mock_response():
    """Create an async mock response for aiohttp"""
    response = AsyncMock()
    response.status = 200
    response.json = AsyncMock(return_value={"status": "ok"})
    response.text = AsyncMock(return_value='{"status": "ok"}')
    return response


@pytest.fixture
def mock_datetime(mocker):
    """Mock datetime for consistent testing"""
    mock_dt = mocker.patch('datetime.datetime')
    mock_dt.now.return_value = datetime(2024, 1, 1, 12, 0, 0)
    mock_dt.utcnow.return_value = datetime(2024, 1, 1, 12, 0, 0)
    return mock_dt

@pytest.fixture
def temp_manager(tmp_path, monkeypatch):
    """Provide a DataManager using a temporary SQLite database."""
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path))
    db_path = os.path.join(tmp_path, "test.db")
    test_db = database.DatabaseManager(db_path=db_path)
    monkeypatch.setattr(database, "database_manager", test_db)
    monkeypatch.setattr(data_manager, "database_manager", test_db)
    manager = data_manager.DataManager()
    yield manager, test_db



@pytest.fixture(autouse=True)
def no_formation_geometry_network(monkeypatch):
    """Full-match recorder tests must never schedule a real map download."""
    from position_geometry import geometry_cache
    monkeypatch.setattr(geometry_cache, 'schedule_refresh', lambda: None)
    monkeypatch.setattr(geometry_cache, 'refresh', geometry_cache.snapshot)


@pytest.fixture(autouse=True)
def no_api_network(monkeypatch):
    """A test that forgot to stub Henrik fails instead of calling the real API."""
    import aiohttp
    attempts = []
    connect = aiohttp.TCPConnector.connect

    async def local_only(self, req, *args, **kwargs):
        if req.url.host == '127.0.0.1':     # the stand-in for Discord
            return await connect(self, req, *args, **kwargs)
        attempts.append(str(req.url))
        raise aiohttp.ClientConnectionError('no network in tests')
    monkeypatch.setattr(aiohttp.TCPConnector, 'connect', local_only)
    yield
    assert not attempts, f'the test tried to reach {attempts}'


@pytest.fixture(autouse=True)
def no_game_art_network(monkeypatch):
    """Nor real game art, which a match card would fetch."""
    from replay_assets import assets

    def refuse(url, limit):
        raise OSError(f"tests don't fetch {url}")
    monkeypatch.setattr(assets, '_get', refuse)

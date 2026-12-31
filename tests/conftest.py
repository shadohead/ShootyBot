import pytest
from unittest.mock import Mock, AsyncMock
import atexit
import tempfile
import os
import shutil

# Tests may run beside a live bot, so they never get its data or its keys: config
# reads these before any .env. Every process has its own folder, so they can also
# run side by side (pytest -n 8).
os.environ['DATA_DIR'] = tempfile.mkdtemp(prefix='shootybot-tests-')
atexit.register(shutil.rmtree, os.environ['DATA_DIR'], ignore_errors=True)
os.environ['BOT_TOKEN'] = os.environ['HENRIK_API_KEY'] = ''
os.environ['VSTATS'] = '0'       # nor do they ask a stranger's site for anything,
os.environ['REPLAY_3D'] = '0'    # or fetch maps and start a Chrome: those that do say so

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
    ctx.guild.text_channels = []
    ctx.send = AsyncMock()
    ctx.reply = AsyncMock()
    # A prefix command: no interaction. Left to AsyncMock, the synchronous
    # interaction.response.is_done() would return an un-awaited coroutine.
    ctx.interaction = None
    return ctx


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

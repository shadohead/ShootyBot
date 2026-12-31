"""Taking in replay files from another computer at home."""

import asyncio
import os
import re
import stat
import subprocess
import sys
from types import SimpleNamespace

import aiohttp
import pytest
from aiohttp import web

import config
import replay_inbox
from replay_inbox import Inbox, token
from stage_recording import recordings
from tests.stages import fake_vrfkit, view

MATCH = '1a2b3c4d-0000-4000-8000-00000000abcd'


@pytest.fixture
async def inbox(tmp_path, monkeypatch):
    monkeypatch.setattr(config, 'DATA_DIR', str(tmp_path))
    monkeypatch.setattr(replay_inbox, 'FREE_BYTES', 0)
    fake_vrfkit(tmp_path / 'vrfkit', MATCH, view([('red', (5, 'red0', 'blue0'))]))
    got = []

    async def received(match_id):
        got.append(match_id)
    made = Inbox(received)
    await made.start(0, '127.0.0.1')
    port = made._runner.addresses[0][1]
    async with aiohttp.ClientSession(f'http://127.0.0.1:{port}') as session:
        def send(data=b'a replay', secret=None):
            return session.put('/replay', data=data, headers={'Authorization': f'Bearer {secret or token()}'})
        yield SimpleNamespace(session=session, send=send, got=got, made=made, folder=tmp_path)
    await made.stop()


async def test_a_file_is_read_and_kept(inbox):
    async with inbox.send() as answer:
        assert answer.status == 200 and await answer.text() == MATCH
    assert inbox.got == [MATCH] and recordings.has(MATCH)
    async with inbox.send() as answer:                  # sent twice, it is only newer
        assert answer.status == 200


async def test_without_the_secret_nothing_is_taken(inbox):
    async with inbox.send(secret='guess') as answer:
        assert answer.status == 401
    async with inbox.session.put('/replay', data=b'a replay') as answer:
        assert answer.status == 401
    for secret, status in ((token(), 200), ('guess', 401)):
        async with inbox.session.get('/hello', headers={'Authorization': f'Bearer {secret}'}) as answer:
            assert answer.status == status
    assert not inbox.got and not recordings.folder.exists()


async def test_a_file_that_cannot_be_read_says_so(inbox):
    async with inbox.send(b'of another version') as answer:
        assert answer.status == 422 and 'this is no replay' in await answer.text()
    os.unlink(inbox.folder / 'vrfkit')
    async with inbox.send() as answer:                  # which is worth another try later
        assert answer.status == (503 if not replay_inbox.stage_recording.tool() else 200)
    assert not [name for name in os.listdir(replay_inbox.tempfile.gettempdir()) if name.startswith('shooty-inbox-')]


async def test_too_much_is_not_taken(inbox, monkeypatch):
    with monkeypatch.context() as patch:
        patch.setattr(replay_inbox, 'MOST_BYTES', 5)
        async with inbox.send() as answer:
            assert answer.status == 413
    monkeypatch.setattr(replay_inbox, 'FREE_BYTES', 1 << 60)
    async with inbox.send() as answer:
        assert answer.status == 507
    assert not inbox.got


@pytest.mark.parametrize('address, allowed', [
    ('192.168.0.7', True), ('10.0.0.2', True), ('127.0.0.1', True), ('fe80::1%en0', True), ('::ffff:192.168.1.2', True),
    ('8.8.8.8', False), ('2606:4700::1111', False), ('::ffff:8.8.8.8', False), (None, False)])
async def test_only_the_home_network_gets_an_answer(address, allowed):
    async def handler(request):
        return 'answer'
    work = Inbox(None)._at_home(SimpleNamespace(remote=address), handler)
    if allowed:
        assert await work == 'answer'
    else:
        with pytest.raises(web.HTTPForbidden):
            await work


async def test_the_script_for_the_other_computer_has_no_secret(inbox):
    async with inbox.session.get('/helper.ps1') as answer:
        text = await answer.text()
    assert 'Send-Replay' in text and token() not in text
    # Windows' own PowerShell reads a file without a mark as another alphabet.
    assert text.isascii()


def test_what_to_paste_there(tmp_path):
    env = {**os.environ, 'DATA_DIR': str(tmp_path), 'REPLAY_INBOX_PORT': '8790'}
    said = subprocess.run([sys.executable, replay_inbox.__file__], env=env, capture_output=True, text=True)
    secret = (tmp_path / 'replay_inbox.token').read_text()
    assert stat.S_IMODE(os.stat(tmp_path / 'replay_inbox.token').st_mode) == 0o600
    assert said.returncode == 0 and re.search(r'http://\S+\.local:8790', said.stdout) and secret in said.stdout
    off = subprocess.run([sys.executable, replay_inbox.__file__], env={**env, 'REPLAY_INBOX_PORT': '0'},
                         capture_output=True, text=True)
    assert off.returncode and 'REPLAY_INBOX_PORT' in off.stderr


async def test_files_are_read_one_after_the_other(inbox, monkeypatch):
    running = most = 0

    async def read(file):
        nonlocal running, most
        running += 1
        most = max(most, running)
        await asyncio.sleep(.05)
        running -= 1
        return MATCH
    monkeypatch.setattr(replay_inbox, 'read', read)

    async def one():
        async with inbox.send() as answer:
            return answer.status
    assert await asyncio.gather(*(one() for _ in range(3))) == [200] * 3 and most == 1

"""Takes in the replay files that Valorant saves, from the computer somebody plays on.

A file has where everybody was all the time (``stage_recording``), and only the game
itself can download it. So a small script on that computer (``helper/send-replays.ps1``)
watches the game's folder and sends each new file here, over the home network. Nothing
of this is reachable from outside: only addresses of the own network get an answer, and
a file is only taken with the secret in ``DATA_DIR/replay_inbox.token``.

    python3 replay_inbox.py

says what to paste on the other computer.
"""

import asyncio
import hmac
import ipaddress
import logging
import os
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Awaitable, Callable, Optional

from aiohttp import web

import config
import stage_recording

HELPER = Path(__file__).resolve().parent / "helper" / "send-replays.ps1"
MOST_BYTES = 600_000_000        # of one file; a long match is about 100 MB
FREE_BYTES = 5 * 1024 ** 3      # left alone on the disk
READ_SECONDS = stage_recording.TIMEOUT * 2 + 30     # for both things vrfkit is asked


def token() -> str:
    """The secret that a file has to come with, made the first time."""
    path = Path(config.DATA_DIR) / "replay_inbox.token"
    try:
        return path.read_text().strip()
    except FileNotFoundError:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as file:
            file.write(secrets.token_hex(24))      # nothing a command line could misread
        return path.read_text().strip()


async def read(file: str) -> str:
    """Keep what matters of a replay file, in a process of its own. Gives the id of the
    match, or raises ValueError with the reason."""
    process = await asyncio.create_subprocess_exec(
        sys.executable, stage_recording.__file__, file, str(stage_recording.recordings.folder),
        env={**os.environ, "DATA_DIR": os.path.abspath(config.DATA_DIR), "BOT_TOKEN": "", "HENRIK_API_KEY": ""},
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True)
    try:
        said, errors = await asyncio.wait_for(process.communicate(), READ_SECONDS)
    except BaseException:
        os.killpg(process.pid, signal.SIGKILL)
        await process.wait()
        raise
    if process.returncode:
        raise ValueError(errors.decode(errors="replace").strip().split("\n")[-1][-300:])
    return said.decode().strip()


class Inbox:
    """A web server for the home network. ``received`` is told the id of every match that
    a file came for."""

    def __init__(self, received: Callable[[str], Awaitable[None]]) -> None:
        self._received = received
        self._runner: Optional[web.AppRunner] = None
        self._one = asyncio.Lock()              # at a time, each is large

    async def start(self, port: int, host: Optional[str] = None) -> None:
        app = web.Application(middlewares=[self._at_home], client_max_size=MOST_BYTES)
        app.add_routes([web.get("/helper.ps1", self._helper), web.get("/hello", self._hello),
                        web.put("/replay", self._replay)])
        self._runner = web.AppRunner(app, access_log=None)
        await self._runner.setup()
        await web.TCPSite(self._runner, host, port).start()

    async def stop(self) -> None:
        if self._runner:
            await self._runner.cleanup()
            self._runner = None

    @web.middleware
    async def _at_home(self, request: web.Request, handler):
        try:
            here = ipaddress.ip_address((request.remote or "").split("%")[0])
        except ValueError:
            raise web.HTTPForbidden() from None
        here = getattr(here, "ipv4_mapped", None) or here
        if not (here.is_private or here.is_link_local or here.is_loopback):
            raise web.HTTPForbidden()
        return await handler(request)

    async def _helper(self, request: web.Request) -> web.Response:
        return web.Response(body=await asyncio.to_thread(HELPER.read_bytes),
                            content_type="text/plain", charset="utf-8")

    def _known(self, request: web.Request) -> None:
        sent = request.headers.get("Authorization", "")
        if not hmac.compare_digest(sent.encode(), f"Bearer {token()}".encode()):
            raise web.HTTPUnauthorized()

    async def _hello(self, request: web.Request) -> web.Response:
        """Whether address and secret are right, before the script starts to rely on them."""
        self._known(request)
        return web.Response(text="hello")

    async def _replay(self, request: web.Request) -> web.Response:
        """200 with the match's id, 422 for a file that can't be read, so that sending it
        again is no use for now, or something else when it is worth another try."""
        self._known(request)
        if not stage_recording.tool():
            logging.warning("A replay file can't be read without vrfkit (deploy/build_vrfkit.sh)")
            raise web.HTTPServiceUnavailable(text="there is no vrfkit here")
        size = request.content_length
        if size is None or size > MOST_BYTES:
            raise web.HTTPRequestEntityTooLarge(MOST_BYTES, size or 0)
        async with self._one:
            folder = await asyncio.to_thread(tempfile.mkdtemp, prefix="shooty-inbox-")
            try:
                if shutil.disk_usage(folder).free < size + FREE_BYTES:
                    raise web.HTTPInsufficientStorage(text="the disk is too full")
                path = os.path.join(folder, "match.vrf")
                with open(path, "wb") as file:
                    async for piece in request.content.iter_chunked(1 << 20):
                        await asyncio.to_thread(file.write, piece)
                try:
                    match_id = await read(path)
                except ValueError as e:
                    logging.warning("A replay file can't be read: %s", e)
                    raise web.HTTPUnprocessableEntity(text=str(e)) from None
            finally:
                await asyncio.to_thread(shutil.rmtree, folder, ignore_errors=True)
        logging.info("Got the replay file of match %s", match_id)
        await self._received(match_id)
        return web.Response(text=match_id)


def address() -> str:
    """What this computer is called in the home network."""
    name = socket.gethostname().split(".")[0]
    if sys.platform == "darwin":
        told = subprocess.run(["scutil", "--get", "LocalHostName"], capture_output=True, text=True)
        name = told.stdout.strip() or name
    return f"http://{name}.local:{config.REPLAY_INBOX_PORT}"


def main() -> None:
    if not config.REPLAY_INBOX_PORT:
        sys.exit("Set REPLAY_INBOX_PORT in .env first, for example to 8790, and restart the bot.")
    to = address()
    print("On the computer you play on, open PowerShell and paste this. It contains a secret:\n\n"
          "$s = Join-Path $env:LOCALAPPDATA 'ShootyBot\\send-replays.ps1'; "
          "md -Force (Split-Path $s) | Out-Null; "
          f"iwr -UseBasicParsing {to}/helper.ps1 -OutFile $s; "
          f"powershell -ExecutionPolicy Bypass -File $s -To {to} -Token {token()} -Install")


if __name__ == "__main__":
    main()

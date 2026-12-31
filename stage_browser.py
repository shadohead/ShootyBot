"""A Chrome without a window that draws replays in 3D, for ``stage_video``.

The page in ``stage/`` does the drawing on the graphics card. It talks to nobody but
a web server in here, which only listens on this computer and only answers under an
address nobody else knows: the page asks for a job, fetches the map and the models it
needs, and sends back the video while it is being encoded.

Chrome is the installed one, with a profile of its own that goes when it does.
"""

import errno
import json
import logging
import os
import queue
import secrets
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BufferedIOBase
from pathlib import Path
from typing import Dict, List, NamedTuple, Optional
from urllib.parse import parse_qs, unquote, urlparse

STAGE = Path(__file__).resolve().parent / "stage"
PLACES = ("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
          "google-chrome", "google-chrome-stable", "chromium", "chromium-browser")
FLAGS = ("--headless=new", "--no-first-run", "--no-default-browser-check", "--mute-audio",
         "--disable-extensions", "--disable-sync", "--disable-background-networking",
         "--disable-component-update", "--disable-background-timer-throttling",
         "--disable-renderer-backgrounding", "--disable-backgrounding-occluded-windows",
         # A copy of the whole app for every start, which a killed Chrome leaves behind.
         "--disable-features=MacAppCodeSignClone,Translate,OptimizationHints",
         "--password-store=basic", "--use-mock-keychain")
KINDS = {".html": "text/html", ".js": "text/javascript", ".json": "application/json",
         ".wasm": "application/wasm", ".png": "image/png", ".jpg": "image/jpeg",
         ".avif": "image/avif",
         ".glb": "model/gltf-binary", ".bin": "application/octet-stream"}
PIECE = 1 << 18
POLL_SECONDS = 20               # how long the page's question for a job stays open
QUIET_SECONDS = 30              # without anything from the page, before it counts as stuck
WAITS = (.01, .02, .05, .1, .2, .5, 1, 2)       # for the system to have room for more


class Pipe(BufferedIOBase):
    """What the web server writes to. A map is a hundred megabytes, and several workers
    fetching one at once can use up what the system has for connections."""

    def __init__(self, connection) -> None:
        self._connection = connection

    def writable(self) -> bool:
        return True

    def write(self, data) -> int:
        left = memoryview(data).cast("B")
        size = len(left)
        while left:
            left = left[self._some(left):]
        return size

    def _some(self, piece) -> int:
        for wait in WAITS:
            try:
                return self._connection.send(piece)
            except OSError as error:
                if error.errno != errno.ENOBUFS:
                    raise
                time.sleep(wait)
        return self._connection.send(piece)


def chrome() -> Optional[str]:
    """Where Chrome is, or None on a computer that has none."""
    chosen = os.getenv("CHROME")
    return next((found for found in map(shutil.which, (chosen,) if chosen else PLACES) if found), None)


class Answer(NamedTuple):
    parts: List[bytes]          # what the page sent, in order
    facts: dict                 # and what it says about it


class Browser:
    def __init__(self, assets: Path) -> None:
        self._assets = Path(assets).resolve()
        self._secret = secrets.token_urlsafe(24)
        self._jobs: "queue.Queue[bytes]" = queue.Queue()
        self._done: "queue.Queue[Optional[dict]]" = queue.Queue()
        self._parts: Dict[int, bytes] = {}
        self._job = 0                                   # the number of the one being done
        self._heard, self._last = time.monotonic(), "it started"        # from the page
        self._profile = tempfile.mkdtemp(prefix="shooty-chrome-")
        self._server = ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        self._server.daemon_threads = True
        threading.Thread(target=self._server.serve_forever, daemon=True).start()
        address = f"http://127.0.0.1:{self._server.server_port}/{self._secret}/stage/page.html"
        graphics = ("--use-angle=metal",) if sys.platform == "darwin" else ()
        self._process = subprocess.Popen(
            [chrome(), *FLAGS, *graphics, f"--user-data-dir={self._profile}", address],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        threading.Thread(target=self._watch, daemon=True).start()

    def _watch(self) -> None:
        self._process.wait()
        self._done.put(None)

    @property
    def alive(self) -> bool:
        return self._process.poll() is None

    def ask(self, job: dict, seconds: float) -> Answer:
        """Have the page do a job. Raises when it can't, or gets stuck, or not in time."""
        self._job += 1
        self._parts = {}
        self._heard, end = time.monotonic(), time.monotonic() + seconds
        self._jobs.put(json.dumps({**job, "id": self._job}, separators=(",", ":")).encode())
        while True:
            now = time.monotonic()
            left = min(end, self._heard + QUIET_SECONDS) - now
            if left <= 0:
                why = f"not done after {seconds:.0f} s" if now >= end else f"quiet for {QUIET_SECONDS} s"
                raise TimeoutError(f"the stage was {why}, and the last of it was: {self._last}")
            try:
                facts = self._done.get(timeout=left)
            except queue.Empty:
                continue
            if facts is None:
                raise RuntimeError("Chrome stopped")
            if facts.get("id") != self._job:            # it came twice
                continue
            if not facts.get("ok"):
                raise RuntimeError(f"the stage failed: {facts.get('error')}")
            return Answer([self._parts[n] for n in sorted(self._parts)], facts)

    def _hear(self, what: str) -> None:
        self._heard, self._last = time.monotonic(), what

    def close(self) -> None:
        if self.alive:
            self._process.send_signal(signal.SIGTERM)       # it cleans up after itself
            try:
                self._process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self._process.kill()
                self._process.wait()
        self._server.shutdown()
        self._server.server_close()
        shutil.rmtree(self._profile, ignore_errors=True)

    def _file(self, path: str) -> Optional[Path]:
        """The file an address stands for, if it is one of ours."""
        top, _, rest = path.partition("/")
        root = {"stage": STAGE, "assets": self._assets}.get(top)
        if root is None:
            return None
        file = (root / unquote(rest)).resolve()
        return file if root in file.parents and file.is_file() else None

    def _handler(self):
        browser = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def setup(self):
                super().setup()
                self.wfile = Pipe(self.connection)

            def log_message(self, *_):
                pass

            def _path(self) -> Optional[str]:
                lead, path = f"/{browser._secret}/", urlparse(self.path).path
                return path[len(lead):] if path.startswith(lead) else None

            def _send(self, status: int, body: bytes = b"", kind: str = "text/plain") -> None:
                self.send_response(status)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                path = self._path()
                if path == "next":
                    try:
                        job = browser._jobs.get(timeout=POLL_SECONDS)
                    except queue.Empty:
                        self._send(204)
                        return
                    try:
                        self._send(200, job, "application/json")
                    except OSError:                     # it didn't get it, and asks again
                        browser._jobs.put(job)
                        raise
                    browser._hear("it took the job")
                    return
                file = path and browser._file(path)
                if not file:
                    self._send(404)
                    return
                self.send_response(200)
                self.send_header("Content-Type", KINDS.get(file.suffix, "application/octet-stream"))
                self.send_header("Content-Length", str(file.stat().st_size))
                self.end_headers()
                with open(file, "rb") as source:
                    shutil.copyfileobj(source, self.wfile, PIECE)
                browser._hear(f"it fetched {path}")

            def do_POST(self):
                path = self._path()
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                asked = {name: int(value[0]) for name, value in parse_qs(urlparse(self.path).query).items()}
                if path == "part":
                    if asked["job"] == browser._job:
                        browser._parts[asked["n"]] = body
                        browser._hear(f"piece {asked['n']}")
                elif path == "alive":
                    browser._hear(body.decode(errors="replace")[:200])
                elif path == "done":
                    browser._done.put(json.loads(body))
                elif path == "log":
                    logging.warning("The stage says: %s", body.decode(errors="replace")[:2000])
                else:
                    self._send(404)
                    return
                self._send(204)
        return Handler

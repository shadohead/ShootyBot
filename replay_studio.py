"""Who makes which round video when: the queue in front of ``replay_worker``.

A few low-priority processes draw side by side. Somebody waiting goes first,
then a match that has just ended, then the reel of a night, then filling the library
in idle time, and a round that is asked for twice is made once. Finished rounds go to
``replay_library``, or for a while to memory when there is no room on the disk. A reel
is posted once and not kept.

Belongs to the event loop: only the waiting for processes and files happens
elsewhere.
"""

import asyncio
import itertools
import logging
import os
import pickle
import shutil
import signal
import subprocess
import sys
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Awaitable, Callable, Dict, Hashable, List, NamedTuple, Optional, Set, Tuple

import config
import replay_video
import stage_reel
import stage_video
from reel_video import Clips
from replay_library import Library, library, title
from round_replay import Cast, Story

ASKED, RECAP, MATCH, REEL, IDLE = range(5)      # who goes first
SECONDS = 600                   # for one video, before its worker is stopped: some for a try
                                # in 3D, and MAX_SECONDS for one on the map after that
REST_SECONDS = 30               # a worker with nothing to do gives its memory back
MEMORY_BYTES = 16 * 1024 * 1024

Key = Tuple[str, str]           # match id and library title


def worker_count() -> int:
    """A third of the cores, as drawing and encoding a video take more than one each:
    four on the Mac, one on a Raspberry Pi. In 3D two get as much done as four, and each
    takes over 2 GB."""
    return max(1, min(2 if stage_video.possible() else 4, (os.cpu_count() or 1) // 3))


class Video(NamedTuple):
    path: str
    rough: bool                 # lacks a sound or picture that couldn't be fetched


class Worker:
    """One ``replay_worker`` process, and the folder it works in."""

    def __init__(self, process, folder: str) -> None:
        self._process = process
        self._folder = folder

    @classmethod
    async def start(cls, folder: str) -> 'Worker':
        script = str(Path(__file__).resolve().parent / "replay_worker.py")
        env = {**os.environ, "DATA_DIR": os.path.abspath(config.DATA_DIR),
               "BOT_TOKEN": "", "HENRIK_API_KEY": ""}       # none of its business
        # In a session of its own, so it can be stopped together with its ffmpeg.
        try:
            process = await asyncio.create_subprocess_exec(
                sys.executable, script, folder, env=env, start_new_session=True,
                stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        except BaseException:       # also when the bot stops just now
            shutil.rmtree(folder, ignore_errors=True)
            raise
        return cls(process, folder)

    @property
    def alive(self) -> bool:
        return self._process.returncode is None

    async def make(self, draw: Callable, *of) -> Optional[Video]:
        """Have it call ``draw(*of, assets)``, which gives a video or None."""
        path = os.path.join(self._folder, "finished.mp4")
        self._process.stdin.write(pickle.dumps((path, draw, of)))
        await self._process.stdin.drain()
        answer = (await self._process.stdout.readline()).decode().strip()
        if answer not in ("full", "rough", "failed"):
            raise RuntimeError("the replay worker stopped")
        return None if answer == "failed" else Video(path, answer == "rough")

    async def stop(self) -> None:
        try:
            os.killpg(self._process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        await self._process.wait()
        await asyncio.to_thread(shutil.rmtree, self._folder, ignore_errors=True)


class Job:
    def __init__(self, key: Hashable, order: int, draw: Callable, *of) -> None:
        self.key, self.order = key, order
        self.draw, self.of = draw, of
        self.kept = True                        # in the library, under its key
        self.priority = IDLE
        self.used: Optional[float] = None       # None is now
        self.waiters = 0
        self.done = asyncio.get_running_loop().create_future()


class Studio:
    def __init__(self, shelves: Library, workers: Optional[int] = None,
                 start: Callable = Worker.start) -> None:
        self.library = shelves
        self.workers = workers or worker_count()
        self._start = start
        self._order = itertools.count()
        self._jobs: Dict[Hashable, Job] = {}    # waiting or being made
        self._waiting: List[Job] = []
        self._running: Set[asyncio.Task] = set()
        self._free: List[Tuple[Worker, asyncio.TimerHandle]] = []
        self._leaving: Set[asyncio.Task] = set()
        self._memory: "OrderedDict[Key, bytes]" = OrderedDict()
        # One thread for the disk, so a match's rounds queue up in the order they
        # were asked for.
        self._disk = ThreadPoolExecutor(max_workers=1, thread_name_prefix='replay-library')

    def _on_disk(self, work: Callable, *args) -> Awaitable:
        return asyncio.get_running_loop().run_in_executor(self._disk, work, *args)

    @property
    def idle_workers(self) -> int:
        """Filling the library leaves half of them for whatever comes up."""
        return max(1, self.workers // 2)

    def _room_for(self, priority: int) -> bool:
        # One more than usual for somebody waiting, unless the machine is small.
        most = {ASKED: self.workers + (self.workers > 1), IDLE: self.idle_workers}
        return len(self._running) < most.get(priority, self.workers)

    # --- asking -----------------------------------------------------------

    async def video(self, match_id: str, replay: dict, story: Story, cast: Cast,
                    priority: int = ASKED, used: Optional[float] = None) -> Optional[bytes]:
        """The round as an MP4, from the library or made now, or None when it
        can't be made. ``used`` says how recent the match counts as in the
        library: as if watched now, unless given."""
        if not story.beats:
            return None
        key = (match_id, title(match_id, story.number, cast))
        if key in self._memory:
            self._memory.move_to_end(key)
            return self._memory[key]
        if key not in self._jobs:
            data = await self._on_disk(self.library.get, *key)
            if data:
                return data
        if not replay_video.available():
            return None

        job = self._jobs.get(key)
        if job is None:
            job = Job(key, next(self._order), stage_video.render, match_id, replay, story, cast)
            job.used = used
        elif job.used is not None:
            job.used = None if used is None else max(used, job.used)
        return await self._wanted(job, priority)

    async def reel(self, clips: Clips) -> Optional[bytes]:
        """The moments of a night as one MP4, or None when it can't be made."""
        if not replay_video.available():
            return None
        job = Job(object(), next(self._order), stage_reel.render_reel, clips)
        job.kept = False
        return await self._wanted(job, REEL)

    async def _wanted(self, job: Job, priority: int) -> Optional[bytes]:
        """Wait for a job, which joins the queue if it isn't in it yet."""
        if job.key not in self._jobs:
            self._jobs[job.key] = job
            self._waiting.append(job)
        job.priority = min(job.priority, priority)
        job.waiters += 1
        self._dispatch()
        try:
            return await asyncio.shield(job.done)
        finally:
            job.waiters -= 1
            if not job.waiters and job in self._waiting:    # nobody wants it any more
                self._waiting.remove(job)
                del self._jobs[job.key]

    # --- making -----------------------------------------------------------

    def _dispatch(self) -> None:
        while self._waiting:
            job = min(self._waiting, key=lambda j: (j.priority, j.order))
            if not self._room_for(job.priority):
                return
            self._waiting.remove(job)
            task = asyncio.create_task(self._make(job))
            self._running.add(task)
            task.add_done_callback(self._finished)

    def _finished(self, task: asyncio.Task) -> None:
        self._running.discard(task)
        self._dispatch()

    async def _make(self, job: Job) -> None:
        worker = data = None
        try:
            worker = self._rested() or await self._start(
                await self._on_disk(self.library.workspace))
            video = await asyncio.wait_for(worker.make(job.draw, *job.of), SECONDS)
            if video:
                data, kept = await self._on_disk(self._keep, job, video)
                if not kept:
                    self._remember(job.key, data)
            self._rest(worker)
            worker = None
        except asyncio.TimeoutError:
            logging.error("A video took longer than %d s and was stopped", SECONDS)
        except Exception:
            logging.exception("Making a video failed")
        finally:
            if self._jobs.get(job.key) is job:
                del self._jobs[job.key]
            if not job.done.done():
                job.done.set_result(data)
            if worker:
                self._send_away(worker)

    def _keep(self, job: Job, video: Video) -> Tuple[bytes, bool]:
        """Runs in a thread. Says whether that is all there is to do."""
        return (Path(video.path).read_bytes(), not job.kept
                or self.library.add(*job.key, video.path, job.used, video.rough))

    def _remember(self, key: Key, data: bytes) -> None:
        self._memory[key] = data
        while sum(map(len, self._memory.values())) > MEMORY_BYTES:
            self._memory.popitem(last=False)

    # --- workers ----------------------------------------------------------

    def _rested(self) -> Optional[Worker]:
        while self._free:
            worker, rest = self._free.pop()
            rest.cancel()
            if worker.alive:
                return worker
            self._send_away(worker)
        return None

    def _rest(self, worker: Worker) -> None:
        def leave():
            self._free = [entry for entry in self._free if entry[0] is not worker]
            self._send_away(worker)
        self._free.append((worker, asyncio.get_running_loop().call_later(REST_SECONDS, leave)))

    def _send_away(self, worker: Worker) -> asyncio.Task:
        task = asyncio.create_task(worker.stop())
        self._leaving.add(task)
        task.add_done_callback(self._leaving.discard)
        return task

    async def close(self) -> None:
        """Stop everything, for when the bot does. Whoever waits is cancelled."""
        for job in self._jobs.values():
            job.done.cancel()
        self._jobs.clear()
        self._waiting.clear()
        for task in list(self._running):
            task.cancel()
        await asyncio.gather(*self._running, return_exceptions=True)
        for worker, rest in self._free:
            rest.cancel()
            self._send_away(worker)
        self._free = []
        await asyncio.gather(*self._leaving, return_exceptions=True)


studio = Studio(library)

"""Who gets their video first, and what happens when making one goes wrong."""

import asyncio
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import textwrap
import time

import pytest

import config
import replay_studio
import replay_video
from replay_library import Library, title
from replay_studio import ASKED, IDLE, MATCH, RECAP, Studio, Worker
from round_replay import Cast, build, stories
from tests.replays import FakeWorker, raw_match, save_art, tiny_video

ROUNDS = [('red', (5, 'red0', 'blue0'))] * 12
REPLAY = build(raw_match(*ROUNDS))
CAST = Cast(REPLAY, {'red0': 'Ming'})
TOLD = stories(REPLAY, CAST)


class Set:
    """A studio whose videos are finished by hand, one ``finish`` each."""

    def __init__(self, folder, workers=1, **options):
        self.started, self.workers = [], []
        self.gates = {}
        self.result = tiny_video()
        self.studio = Studio(Library(folder / 'videos', **{'cap': 10 ** 9, 'free': 0, **options}),
                             workers, self._start)

    async def _start(self, folder):
        self.workers.append(FakeWorker(folder, self._render))
        return self.workers[-1]

    async def _render(self, replay, story, cast):
        self.started.append(story.number)
        self.gates[story.number] = asyncio.Event()
        await self.gates[story.number].wait()
        if isinstance(self.result, Exception):
            raise self.result
        return self.result

    def ask(self, number, priority=ASKED, **options):
        return asyncio.create_task(self.studio.video(
            'm1', REPLAY, TOLD[number - 1], CAST, priority, **options))

    async def until(self, condition):
        for _ in range(500):
            if condition():
                return
            await asyncio.sleep(.01)
        raise AssertionError(f"never happened; started {self.started}")

    async def finish(self, number):
        await self.until(lambda: number in self.gates)
        self.gates[number].set()


@pytest.fixture
async def make(tmp_path, monkeypatch):
    monkeypatch.setattr(replay_video, 'available', lambda: True)
    sets = []

    def one(workers=1, **options):
        sets.append(Set(tmp_path, workers, **options))
        return sets[-1]
    yield one
    for s in sets:
        await s.studio.close()


async def test_whoever_waits_goes_before_background_work(make):
    s = make()
    first = s.ask(1, IDLE)
    await s.until(lambda: s.started == [1])
    tasks = {n: s.ask(n, p) for n, p in ((2, IDLE), (3, MATCH), (4, MATCH), (5, RECAP), (6, ASKED))}
    for n in (1, 6, 5, 3, 4, 2):
        await s.finish(n)
        await (first if n == 1 else tasks[n])
    assert s.started == [1, 6, 5, 3, 4, 2]


async def test_a_reel_waits_for_rounds_and_is_not_kept(make):
    s = make()
    rounds, video = s._render, tiny_video(fill=b'r')

    async def render(*of):
        if len(of) > 1:
            return await rounds(*of)
        s.started.append(of[0])
        return video
    s._render = render
    tasks = [s.ask(1)]
    await s.until(lambda: s.started == [1])
    reel = asyncio.create_task(s.studio.reel('clips'))
    tasks += [s.ask(2, IDLE), s.ask(3, MATCH), s.ask(4, RECAP)]
    for n in (1, 4, 3, 2):
        await s.finish(n)
    await asyncio.gather(*tasks)
    assert s.started == [1, 4, 3, 'clips', 2] and await reel == video
    kept = [path for path in s.studio.library.root.rglob('*.mp4') if '.work' not in path.parts]
    assert len(kept) == 4 and not any(path.read_bytes() == video for path in kept)


async def test_a_match_is_made_in_the_order_it_was_asked_for(make):
    s = make(workers=4)
    tasks = [s.ask(n, MATCH) for n in (7, 9, 1, 2, 3, 4, 5, 6)]
    await s.until(lambda: len(s.started) == 4)
    assert s.started == [7, 9, 1, 2]
    for n in (7, 9, 1, 2, 3, 4, 5, 6):
        await s.finish(n)
    await asyncio.gather(*tasks)
    assert s.started == [7, 9, 1, 2, 3, 4, 5, 6]


async def test_how_many_are_made_at_once(make):
    s = make(workers=4)
    idle = [s.ask(n, IDLE) for n in (1, 2, 3)]
    await asyncio.sleep(.1)
    assert s.started == [1, 2]                      # half are left free
    match = [s.ask(n, MATCH) for n in (4, 5, 6)]
    await s.until(lambda: len(s.started) == 4)
    asked = [s.ask(n) for n in (7, 8)]              # there is always one for somebody waiting
    await asyncio.sleep(.1)
    assert s.started == [1, 2, 4, 5, 7]
    for n in (7, 8, 1, 2, 4, 5, 6, 3):
        await s.finish(n)
    assert all(await asyncio.gather(*idle, *match, *asked))
    assert len(s.workers) == 5                      # which are used again and again


async def test_a_round_wanted_twice_is_made_once_at_the_higher_priority(make):
    s = make()
    blocker = s.ask(1, MATCH)
    await s.until(lambda: s.started == [1])
    later, other, now = s.ask(2, IDLE, used=1000), s.ask(3, MATCH), s.ask(2, ASKED)
    await asyncio.sleep(.05)
    for n in (1, 2, 3):
        await s.finish(n)
    assert await now == await later == tiny_video() and await blocker and await other
    assert s.started == [1, 2, 3]
    # Somebody watched it, so it counts as used now, not when it was played.
    folder, = (p for p in s.studio.library.root.glob('*/m1'))
    assert folder.stat().st_mtime > 1000


async def test_the_second_time_it_comes_from_the_library(make):
    s = make()
    task = s.ask(1)
    await s.finish(1)
    assert await task == await s.ask(1) == tiny_video()
    assert s.started == [1]


async def test_a_round_that_does_not_fit_is_still_shown_and_remembered(make):
    s = make(cap=0)
    task = s.ask(1)
    await s.finish(1)
    assert await task == await s.ask(1) == tiny_video()
    assert s.started == [1] and not s.studio.library.has('m1', title('m1', 1, CAST))


@pytest.mark.parametrize('trouble', [None, RuntimeError('broke')], ids=['no video', 'an error'])
async def test_a_round_that_fails_costs_nobody_else_theirs(make, trouble):
    s = make()
    s.result = trouble
    one, same, two = s.ask(1), s.ask(1), s.ask(2)
    await s.finish(1)
    assert await one is None and await same is None
    s.result = tiny_video()
    await s.finish(2)
    assert await two
    again = s.ask(1)                                # and it can be tried again
    await s.finish(1)
    await s.until(lambda: s.started == [1, 2, 1])
    s.gates[1].set()
    assert await again


async def test_a_worker_that_takes_too_long_is_stopped(make, monkeypatch, caplog):
    monkeypatch.setattr(replay_studio, 'SECONDS', .05)
    s = make()
    assert await s.ask(1) is None and 'was stopped' in caplog.text
    await s.until(lambda: not s.workers[0].alive)
    assert not os.path.exists(s.workers[0].folder)
    monkeypatch.setattr(replay_studio, 'SECONDS', 10)
    task = s.ask(2)
    await s.finish(2)
    assert await task and len(s.workers) == 2


async def test_a_round_nobody_wants_any_more_is_not_started(make):
    s = make()
    first, gone, stays = s.ask(1), s.ask(2), s.ask(3)
    also = s.ask(3)
    await s.until(lambda: s.started == [1])
    await asyncio.sleep(.05)
    gone.cancel()
    also.cancel()                                   # somebody else still waits for this one
    first.cancel()                                  # one being made is finished and kept
    await s.finish(1)
    await s.finish(3)
    assert await stays and s.started == [1, 3]
    assert s.studio.library.has('m1', title('m1', 1, CAST))


async def test_workers_rest_and_then_leave(make, monkeypatch):
    monkeypatch.setattr(replay_studio, 'REST_SECONDS', .1)
    s = make()
    task = s.ask(1)
    await s.finish(1)
    await task
    assert s.workers[0].alive
    await s.until(lambda: not s.workers[0].alive)
    task = s.ask(2)
    await s.finish(2)
    assert await task and len(s.workers) == 2


async def test_closing_stops_everything(make):
    s = make(workers=2)
    tasks = [s.ask(n, MATCH) for n in (1, 2, 3)]
    await s.until(lambda: len(s.started) == 2)
    await s.studio.close()
    assert all(isinstance(r, asyncio.CancelledError)
               for r in await asyncio.gather(*tasks, return_exceptions=True))
    assert not any(w.alive for w in s.workers) and s.started == [1, 2]
    assert not s.studio._jobs and not list((s.studio.library.root / '.work').iterdir())


async def test_rounds_without_events_and_machines_without_ffmpeg_make_nothing(make, monkeypatch):
    s = make()
    replay = build(raw_match(('red',)))
    cast = Cast(replay, {})
    assert await s.studio.video('m1', replay, stories(replay, cast)[0], cast) is None
    monkeypatch.setattr(replay_video, 'available', lambda: False)
    assert await s.ask(1) is None and not s.started


@pytest.mark.parametrize('cores, workers', [(1, 1), (4, 1), (8, 2), (12, 4), (64, 4), (None, 1)])
def test_how_many_workers_a_machine_gets(monkeypatch, cores, workers):
    monkeypatch.setattr(os, 'cpu_count', lambda: cores)
    assert replay_studio.worker_count() == workers
    monkeypatch.setattr(replay_studio.stage_video, 'possible', lambda: True)
    assert replay_studio.worker_count() == min(workers, 2)


# --- the real worker process ------------------------------------------------

needs_ffmpeg = pytest.mark.skipif(not shutil.which('ffmpeg'), reason='ffmpeg is not installed')


@pytest.fixture
def art(tmp_path, monkeypatch):
    monkeypatch.setattr(config, 'DATA_DIR', str(tmp_path))
    save_art(tmp_path / 'replay_assets')
    return tmp_path


def gone(pid):
    """Whether a process has ended, and been collected."""
    try:
        os.kill(pid, 0)
        return False
    except ProcessLookupError:
        return True


@needs_ffmpeg
async def test_a_worker_makes_videos_and_leaves_nothing(art):
    studio = Studio(Library(cap=10 ** 9, free=0), 2)
    try:
        videos = await asyncio.gather(*(studio.video('m1', REPLAY, s, CAST) for s in TOLD[:3]))
        assert all(b'avc1' in v and b'mp4a' in v for v in videos)
        # Everything it needed was there, so these are kept for good.
        assert studio.library._find('m1', title('m1', 1, CAST)).name.count('.') == 1
        workers = [w for w, _ in studio._free]
        assert workers and all(os.getpriority(os.PRIO_PROCESS, w._process.pid) >= 10
                               for w in workers)
    finally:
        await studio.close()
    assert all(gone(w._process.pid) for w in workers)
    assert not list((art / 'replay_videos' / '.work').iterdir())


@needs_ffmpeg
async def test_a_worker_that_dies_costs_one_round(art, caplog):
    studio = Studio(Library(cap=10 ** 9, free=0), 1)
    try:
        assert await studio.video('m1', REPLAY, TOLD[0], CAST)
        os.killpg(studio._free[0][0]._process.pid, signal.SIGKILL)
        await asyncio.sleep(.2)
        assert await studio.video('m1', REPLAY, TOLD[1], CAST)      # it had died while resting
        task = asyncio.create_task(studio.video('m1', REPLAY, TOLD[2], CAST))
        while not studio._running:
            await asyncio.sleep(.01)
        os.killpg(next(int(p) for p in children()), signal.SIGKILL)
        assert await task is None and 'worker stopped' in caplog.text
        assert await studio.video('m1', REPLAY, TOLD[2], CAST)
    finally:
        await studio.close()


def children():
    """This process's own replay workers."""
    import psutil
    return [p.pid for p in psutil.Process().children() if 'replay_worker.py' in ' '.join(p.cmdline())]


def always_busy(assets):
    """A drawing that never ends and puts new files into its folder all the time."""
    while True:
        folder = tempfile.mkdtemp()
        for name in map(str, range(20)):
            with open(os.path.join(folder, name), 'wb') as file:
                file.write(bytes(1000))


async def test_a_worker_that_is_still_drawing_leaves_nothing(tmp_path):
    for k in range(3):
        folder = tmp_path / str(k)
        folder.mkdir()
        worker = await Worker.start(str(folder))
        making = asyncio.create_task(worker.make(always_busy))
        while not list(folder.iterdir()):
            await asyncio.sleep(.01)
        worker._process.stdin.close()           # as when the bot is gone
        with pytest.raises(RuntimeError):
            await asyncio.wait_for(making, 20)
        assert not folder.exists()


@needs_ffmpeg
def test_workers_end_with_a_bot_that_is_killed(art):
    """However the bot goes, nothing keeps drawing and nothing is left behind."""
    script = textwrap.dedent("""
        import asyncio, sys
        import config
        config.DATA_DIR = sys.argv[1]
        from replay_library import Library
        from replay_studio import Studio
        from tests.unit.test_replay_studio import CAST, REPLAY, TOLD
        async def main():
            studio = Studio(Library(cap=10 ** 9, free=0), 2)
            jobs = [asyncio.create_task(studio.video('m1', REPLAY, s, CAST)) for s in TOLD]
            await jobs[0]
            import psutil
            print(*(p.pid for p in psutil.Process().children(recursive=True)), flush=True)
            await asyncio.gather(*jobs)
        asyncio.run(main())
    """)
    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    bot = subprocess.Popen([sys.executable, '-c', script, str(art)], cwd=root,
                           stdout=subprocess.PIPE, env={**os.environ, 'PYTHONPATH': root})
    try:
        pids = [int(pid) for pid in bot.stdout.readline().split()]
        assert len(pids) >= 2 and not any(map(gone, pids))
    finally:
        bot.kill()
        bot.wait()
        bot.stdout.close()
    for _ in range(100):
        if all(map(gone, pids)) and not list((art / 'replay_videos' / '.work').iterdir()):
            return
        time.sleep(.05)
    raise AssertionError(f"left running: {[p for p in pids if not gone(p)]}")

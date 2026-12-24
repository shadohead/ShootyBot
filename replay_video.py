"""A round replay as a real video, to pause and scrub.

It runs at the speeds ``replay_pace`` gives: a pause on every kill, faster in
between. It starts when the barriers drop, or while people still buy if they
would not have been in place in time otherwise.

Frames go straight to ``ffmpeg`` one at a time, so memory stays flat however
long the round is. The sound ``replay_sound`` mixes goes in as a file beside them.
``ffmpeg`` is a system package (``setup_pi_env.sh`` installs it); without it
``available`` is False and nobody is offered any.
Blocking and busy: ``replay_worker`` runs it in a process of its own.
"""

import logging
import os
import shutil
import subprocess
import tempfile
import time
from io import BytesIO
from typing import Callable, Iterable, List, Optional

import replay_sound
from replay_chart import HEIGHT, WIDTH, painter_for
from round_replay import Cast, Story

FPS = 24                        # sped-up players should glide, not jump
KEYFRAME_SECONDS = 5            # most of the file is keyframes; players still seek exactly
MAX_BYTES = 9_500_000           # Discord takes 10 MB from a bot
MAX_SECONDS = 240               # give up rather than hold the worker for ever


def available() -> bool:
    return shutil.which("ffmpeg") is not None


def command(path: str, sound: Optional[str] = None) -> List[str]:
    """H.264 and AAC in an MP4, which every Discord client plays inline."""
    return [
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
        "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{WIDTH}x{HEIGHT}", "-r", str(FPS),
        "-i", "pipe:0", *(["-i", sound, "-c:a", "aac", "-b:a", "96k"] if sound else ["-an"]),
        "-vf", "scale=out_color_matrix=bt709:out_range=tv", "-pix_fmt", "yuv420p",
        "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
        # Two threads and no look-ahead keep the Pi responsive and save a
        # third of the memory; the picture is mostly still, so little is lost.
        "-threads", "2", "-x264-params", "rc-lookahead=0:mbtree=0:bframes=0:ref=1",
        "-g", str(FPS * KEYFRAME_SECONDS), "-movflags", "+faststart", path]


def _soundtrack(path: str, sound: Callable[[str, float], None], seconds: float,
                assets) -> Optional[str]:
    """What is heard as a file, or None: a silent video beats no video."""
    try:
        sound(path, seconds)
        return path
    except Exception:
        logging.exception("Making a video's sound failed")
        assets.missed = True
        return None


def encode(frames: Iterable, count: int, sound: Callable[[str, float], None], assets
           ) -> Optional[BytesIO]:
    """``count`` pictures as an MP4, or None when it can't be made. ``sound`` saves what
    is heard to a path, given how many seconds that is."""
    folder = process = None
    try:
        folder = tempfile.mkdtemp(prefix="shooty-replay-")
        path, errors = os.path.join(folder, "video.mp4"), os.path.join(folder, "errors.txt")
        heard = _soundtrack(os.path.join(folder, "sound.wav"), sound, count / FPS, assets)
        started = time.monotonic()
        with open(errors, "wb") as log:
            process = subprocess.Popen(command(path, heard), stdin=subprocess.PIPE,
                                       stdout=subprocess.DEVNULL, stderr=log)
        try:
            for frame in frames:
                process.stdin.write(frame.tobytes())
                if time.monotonic() - started > MAX_SECONDS:
                    raise TimeoutError(f"still drawing after {MAX_SECONDS} s")
            process.stdin.close()
        except BrokenPipeError:         # ffmpeg stopped; its own words say why
            pass
        if process.wait(timeout=60) != 0:
            with open(errors, "rb") as log:
                raise RuntimeError(log.read(2000).decode(errors="replace").strip())
        if os.path.getsize(path) > MAX_BYTES:
            raise ValueError(f"{os.path.getsize(path)} bytes is too large to post")
        with open(path, "rb") as video:
            return BytesIO(video.read())
    except Exception:
        logging.exception("Making a replay video failed")
        return None
    finally:
        if process and process.poll() is None:
            process.kill()
            process.wait()
        if folder:
            shutil.rmtree(folder, ignore_errors=True)


def render_round(replay, story: Story, cast: Cast, assets) -> Optional[BytesIO]:
    """The whole round as an MP4, or None when it can't be made."""
    try:
        painter = available() and painter_for(replay, story, cast, assets)
    except Exception:
        logging.exception("Drawing a round replay failed")
        return None
    if not painter:
        return None
    count = int(painter.pace.length * FPS / 1000) + 1

    def sound(path: str, seconds: float) -> None:
        replay_sound.save(path, replay_sound.cues(story, cast, painter.pace), seconds, assets.sound)
    return encode((painter.frame(k * 1000 / FPS) for k in range(count)), count, sound, assets)

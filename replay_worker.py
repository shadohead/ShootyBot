"""Makes round videos in a process of its own, for ``replay_studio``.

Drawing keeps one core busy and holds the interpreter's lock, so in the bot it
would slow everything else down and only ever use that one core. This script
knows nothing of Discord or the database: it is started with a folder to work
in, reads jobs from its input and answers each with one line, ``full``,
``rough`` (a sound or picture could not be fetched) or ``failed``.

When its input closes, the bot is done with it or gone, however it went. Then
it clears its folder and stops at once, ``ffmpeg`` included.
"""

import logging
import os
import pickle
import queue
import shutil
import signal
import sys
import tempfile
import threading

NICE = 10                       # the computer has other things to do


def _listen(jobs, inbox: queue.SimpleQueue, folder: str) -> None:
    try:
        while True:
            inbox.put(pickle.load(jobs))
    except Exception:           # normally EOFError
        pass
    shutil.rmtree(folder, ignore_errors=True)
    if os.getpgrp() == os.getpid():     # as the studio starts it
        os.killpg(os.getpgrp(), signal.SIGKILL)
    os._exit(0)


def main(folder: str) -> None:
    os.nice(NICE)
    tempfile.tempdir = folder
    jobs, answers = sys.stdin.buffer, os.fdopen(os.dup(sys.stdout.fileno()), "w")
    os.dup2(sys.stderr.fileno(), sys.stdout.fileno())       # so a stray print is no answer
    logging.basicConfig(format="%(asctime)s - replay worker - %(levelname)s - %(message)s")
    inbox: queue.SimpleQueue = queue.SimpleQueue()
    threading.Thread(target=_listen, args=(jobs, inbox, folder), daemon=True).start()

    import replay_video
    from replay_assets import assets
    while True:
        path, replay, story, cast = inbox.get()
        assets.missed = False
        video = replay_video.render_round(replay, story, cast, assets)
        if video:
            with open(path, "wb") as file:
                file.write(video.getbuffer())
        print("failed" if not video else "rough" if assets.missed else "full",
              file=answers, flush=True)


if __name__ == "__main__":
    try:
        main(sys.argv[1])
    except Exception:
        logging.exception("The replay worker broke")
        os._exit(1)             # an ordinary exit trips over the thread still reading

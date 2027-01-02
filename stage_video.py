"""A round as a real video in 3D, through the eyes of whoever of us mattered.

The map, the agents and the guns are the game's own (``stage_assets``). A Chrome without a
window draws them (``stage_browser``), the page in ``stage/`` doing the work. Everybody's
way through the round comes from ``stage_motion`` or, when somebody sent in the match's
replay file, from ``stage_recording``. ``stage_script`` cuts it.

Needs Chrome, a map there is a 3D version of, and the files. Without any of them
``render`` shows the round on the map instead (``replay_video``).
Blocking and busy: ``replay_worker`` runs it.
"""

import atexit
import logging
import os
import shutil
import subprocess
import tempfile
import time
from io import BytesIO
from typing import Collection, List, NamedTuple, Optional

import config
import replay_sound
import replay_video
import stage_browser
import stage_sound
from config import VALORANT_WEAPONS
from palette import THEM, css
from replay_chart import painter_for
from round_replay import Cast, Story
from stage_assets import assets as files
from stage_floor import floors_for
from stage_hud import HEIGHT, WIDTH, Pieces
from stage_maps import MAPS
from stage_motion import RATES, Guessed
from stage_recording import Recorded, recordings
from stage_script import RESULT_MS, Script

FPS = 60                        # a view that turns stutters at 30
STEP_MS = 20                    # how often everybody's place is sent; the page fills in between
RAW_BITS = 40_000_000           # a second, between the page and ffmpeg
SOUND_BITS = 96_000
ROOM = .96                      # of the size allowed, as an encoder can miss its aim a little
TRIES = 3                       # at that
MOST_BITS = 5_000_000           # a second; more can't be seen
STAND_IN = {"warden": "guardian", "melee": "knife"}     # what there is no model of, and the likest one
GUNS = set(RATES) - set(STAND_IN)
SECONDS = 150                   # give up rather than hold the worker for ever
CORES = 6                       # a computer with fewer has other things to do
FAILURES = 2                    # in a row, before a worker leaves it at the map
MAX_BYTES = 4_700_000           # so that two fit in a message, as under a recap

_browser: Optional[stage_browser.Browser] = None
_failed = 0                     # how often in a row


def possible() -> bool:
    """Whether this computer can show anything in 3D."""
    return bool(config.REPLAY_3D and (os.cpu_count() or 1) >= CORES
                and shutil.which("ffmpeg") and stage_browser.chrome())


def available(map_name: str) -> bool:
    return map_name in MAPS and possible()


def _open() -> stage_browser.Browser:
    """One Chrome for as long as the worker lives: it keeps the last map loaded."""
    global _browser
    if _browser is None or not _browser.alive:
        _shut()
        _browser = stage_browser.Browser(files.folder)
        atexit.register(_shut)
    return _browser


def _shut() -> None:
    global _browser
    if _browser is not None:
        _browser.close()
        _browser = None


# ---------------------------------------------------------------------------
# What the page is told
# ---------------------------------------------------------------------------

def _model(gun: Optional[str]) -> str:
    """What to show for something held. A gun newer than the models looks like a rifle.
    "" is for an ability or the spike: empty hands."""
    name = (gun or "").lower()
    name = STAND_IN.get(name, name)
    known = name in GUNS or name == "knife"
    return name if known else "vandal" if gun in VALORANT_WEAPONS else ""


def _take(motion, script: Script, n: int) -> dict:
    """One take: where everybody is every STEP_MS of it, and what they hold."""
    take = script.takes[n]
    end = take.end + (script.length - script.result if n == len(script.takes) - 1 else 0)
    runs, latest, guns = [], {}, {}
    count = int((end - take.start) // STEP_MS) + 2
    for k in range(count):
        t = take.start + k * STEP_MS
        here = motion.at(t)
        for i, state in here.items():
            if i not in latest:
                latest[i] = {"i": i, "from": k, "s": []}
                runs.append(latest[i])
            x, y, z = state.at
            latest[i]["s"] += [round(x, 2), round(y, 2), round(z, 2), round(state.yaw, 5), round(state.pitch, 5),
                               round(state.crouch, 2)]
            gun, known = _model(motion.gun(i, t)), guns.setdefault(str(i), [])
            if not known or known[-1][1] != gun:
                known.append([round(t), gun])
        for gone in set(latest) - set(here):
            del latest[gone]
    health, seen = [], None
    for k in range(count):
        now = motion.health(take.who, take.start + k * STEP_MS)
        if now and now != seen:
            health.append([round(take.start + k * STEP_MS), *now])
            seen = now
    return {"who": take.who, "at": round(script.begins[n], 1), "start": take.start, "end": take.end, "runs": runs, "guns": guns,
            "health": health or None}


def _motion(replay, story: Story, cast: Cast, painter, floors, recording: Optional[dict]):
    """How everybody moved: as recorded, or else as guessed."""
    if recording:
        try:
            return Recorded(recording, story, cast, floors)
        except ValueError as e:
            logging.warning("Round %d is shown without its recording: %s", story.number, e)
    hurt = {(who, foe): much for who, foe, much in replay["rounds"][story.number - 1].get("dmg") or ()}
    return Guessed(story, cast, painter.ground, painter.tracks, floors, hurt)


def _job(replay, story: Story, cast: Cast, painter, motion, script: Script) -> dict:
    takes = [_take(motion, script, n) for n in range(len(script.takes))]
    held = [sorted({gun for take in takes for _, gun in take["guns"].get(str(i), ()) if gun})
            for i in range(len(cast.team))]
    plant = next((e for e in replay["rounds"][story.number - 1]["e"] if e["k"] == "plant" and "at" in e), None)
    spike = None
    if plant:
        x, y = plant["at"]
        floor = motion.floors.near(x, y)
        spike = {"t": plant["t"], "at": [x, y, floor[0] if floor else 0]}
    return {
        "kind": "film", "map": MAPS[replay["map"]].file, "width": WIDTH, "height": HEIGHT, "fps": FPS,
        "bitrate": RAW_BITS, "step": STEP_MS, "edge": css(THEM), "takes": takes,
        "result": script.result, "length": script.length,
        "players": [{"agent": cast.agent[i], "ours": cast.ours(i), "guns": held[i]} for i in range(len(cast.team))],
        "deaths": [{"t": d.t, "who": d.who, "x": d.state.at[0], "y": d.state.at[1], "z": d.state.at[2],
                    "yaw": d.state.yaw, "pitch": d.state.pitch, "by": d.by} for d in motion.deaths],
        "fires": [{"t": f.t, "who": f.who, "gun": _model(f.gun), "to": f.to,
                   "yaw": f.way and f.way[0], "pitch": f.way and f.way[1]} for f in motion.fires],
        "reloads": [{"t": t, "who": who} for t, who in motion.reloads],
        "spike": spike,
        "hud": Pieces(painter).all([take.who for take in script.takes], motion.exact),
    }


# ---------------------------------------------------------------------------
# The file
# ---------------------------------------------------------------------------

def _command(raw: str, sound: Optional[str], out: str, bits: int, run: int, log: str) -> List[str]:
    """H.264 and AAC in an MP4, in two runs so that it comes out as large as it may be."""
    return ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-r", str(FPS), "-f", "h264", "-i", raw,
            *(["-i", sound, "-c:a", "aac", "-b:a", str(SOUND_BITS)] if sound and run == 2 else ["-an"]),
            "-c:v", "libx264", "-preset", "medium", "-b:v", str(bits), "-maxrate", str(bits * 2),
            "-bufsize", str(bits * 3), "-pix_fmt", "yuv420p", "-g", str(FPS * 5),
            "-pass", str(run), "-passlogfile", log,
            *(["-f", "null", os.devnull] if run == 1 else ["-movflags", "+faststart", out])]


def finish(raw: List[bytes], heard: List[replay_sound.Cue], seconds: float, assets, cap: int) -> BytesIO:
    """The pictures as Chrome sent them, with their sound, in at most ``cap`` bytes."""
    folder = tempfile.mkdtemp(prefix="shooty-stage-")
    try:
        path, sound, out = (os.path.join(folder, name) for name in ("raw.h264", "sound.wav", "video.mp4"))
        with open(path, "wb") as file:
            file.writelines(raw)
        try:
            replay_sound.save(sound, heard, seconds, assets.sound)
        except Exception:                       # a silent video beats no video
            logging.exception("Making a video's sound failed")
            assets.missed, sound = True, None
        bits = min(MOST_BITS, int(cap * 8 * ROOM / seconds) - SOUND_BITS)
        for _ in range(TRIES):
            for run in (1, 2):
                subprocess.run(_command(path, sound, out, bits, run, os.path.join(folder, "log")),
                               check=True, stdin=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=SECONDS)
            size = os.path.getsize(out)
            if size <= cap:
                break
            bits = int(bits * cap / size * ROOM)    # it missed its aim, as it can when much moves
        else:
            raise ValueError(f"{size} bytes is too large to post")
        with open(out, "rb") as video:
            return BytesIO(video.read())
    finally:
        shutil.rmtree(folder, ignore_errors=True)


class Shot(NamedTuple):
    """A film without its sound."""
    raw: List[bytes]
    heard: List[replay_sound.Cue]
    length: float               # ms, to the frame


def shoot(replay, story: Story, cast: Cast, assets, recording: Optional[dict] = None,
          only: Optional[Collection[int]] = None, star: Optional[int] = None,
          result_ms: float = RESULT_MS, card: Optional[dict] = None) -> Optional[Shot]:
    """Film a round, or some of its moments (see ``Script``), or None when there is nothing
    to see. ``card`` is a picture to start with: its ``image`` and for how many ``ms``."""
    stage = MAPS[replay["map"]]
    painter = files.ready(stage.file) and painter_for(replay, story, cast, assets)
    floors = painter and floors_for(str(files.folder / f"maps/{stage.file}.collision.json"), stage.starts, stage.ground)
    if not floors:
        return None
    motion = _motion(replay, story, cast, painter, floors, recording)
    script = Script(story, cast, motion.start, only, star, result_ms)
    if not script.takes:
        return None
    job, before = {**_job(replay, story, cast, painter, motion, script), "card": card}, card["ms"] if card else 0
    heard = [cue._replace(at=cue.at + before) for cue in stage_sound.heard(story, cast, motion, script)]
    for again in (True, False):
        try:
            answer = _open().ask(job, SECONDS)
            break
        except Exception as error:
            _shut()                             # whatever it is stuck on, the next one starts afresh
            if not again:
                raise
            logging.warning("Trying a 3D replay again: %s", error)
    return Shot(answer.parts, heard, answer.facts["frames"] * 1000 / FPS)


def render_round(replay, story: Story, cast: Cast, assets, recording: Optional[dict] = None
                 ) -> Optional[BytesIO]:
    """The round in 3D as an MP4, or None when that can't be made."""
    try:
        began = time.monotonic()
        shot = shoot(replay, story, cast, assets, recording)
        drawn = time.monotonic()
        video = shot and finish(shot.raw, shot.heard, shot.length / 1000, assets, MAX_BYTES)
        if video:
            logging.info("Round %d in 3D: %.0f s of video in %.1f s, and %.1f s to encode it",
                         story.number, shot.length / 1000, drawn - began, time.monotonic() - drawn)
        return video
    except Exception:
        logging.exception("Making a 3D replay failed")
        return None


def render(match_id: str, replay, story: Story, cast: Cast, assets) -> Optional[BytesIO]:
    """The round as an MP4, in 3D where that is possible and else on the map."""
    global _failed
    stage, video = available(replay["map"]), None
    if stage and _failed < FAILURES:
        video = render_round(replay, story, cast, assets, recordings.load(match_id))
        _failed = 0 if video else _failed + 1
    if not video:
        video = replay_video.render_round(replay, story, cast, assets)
        if stage:
            assets.missed = True                # so it is tried again some day
    return video

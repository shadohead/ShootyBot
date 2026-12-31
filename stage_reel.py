"""The reel of a night in 3D: its best moments through the eyes of whoever had them.

The title cards and which moments there are is ``reel_video``'s, which also shows the
reel on the map when it can't be made in 3D. ``replay_worker`` runs it.
"""

import logging
from io import BytesIO
from typing import List, Optional

import reel_video
import replay_video
from reel_moments import TITLE_MS, shows_end
from reel_video import END_MS, Clips
from replay_sound import Cue
from stage_hud import uri
from stage_recording import recordings
from stage_sound import in_turn
from stage_video import available, finish, shoot

OVER_MS = 2_000                 # how long the result of a round is seen


def _film(clips: Clips, assets) -> Optional[BytesIO]:
    raw: List[bytes] = []
    heard: List[Cue] = []
    start = 0.0
    for n, (replay, moment) in enumerate(clips):
        story = moment.story
        over = OVER_MS if shows_end(moment, story.end - story.beats[moment.beats[-1]].t) else 0
        if over and n == len(clips) - 1:
            over += END_MS
        card = uri(reel_video.whole(reel_video.title_card(moment, replay["map"], assets)))
        shot = shoot(replay, story, moment.cast, assets, recordings.load(moment.match), only=moment.beats,
                     star=moment.player if moment.named else None, result_ms=over,
                     card={"image": card, "ms": TITLE_MS})
        if not shot:
            return None
        raw += shot.raw
        heard += [cue._replace(at=start + cue.at) for cue in shot.heard if cue.at < shot.length]
        start += shot.length
    return finish(raw, in_turn(heard), start / 1000, assets, replay_video.MAX_BYTES)


def render_reel(clips: Clips, assets) -> Optional[BytesIO]:
    """The reel as an MP4, or None when it can't be made at all."""
    if all(available(replay["map"]) for replay, _ in clips):
        try:
            video = _film(clips, assets)
            if video:
                return video
        except Exception:
            logging.exception("Making a reel in 3D failed")
    return reel_video.render_reel(clips, assets)

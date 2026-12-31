"""What a round replay sounds like: guns, kill chimes, the spike, the announcer.

``cues`` decides what is heard when, in video time, and ``save`` mixes it into
one mono track for ``ffmpeg``. The recordings are the game's own. They belong
to Riot, so they are never committed: ``replay_assets`` fetches each one the
first time it is needed. Whatever has no recording, or can't be fetched, is
made here instead.
"""

import wave
from typing import Callable, Dict, List, NamedTuple, Optional

from replay_pace import Pace
from round_replay import ENDINGS, SPIKE, Cast, Story

RATE = 48_000
_WIKI = "https://static.wikia.nocookie.net/valorant/images/"
_INSTANTS = "https://www.myinstants.com/media/sounds/"


class Recording(NamedTuple):
    """Where a sound comes from and which part of it to keep, in seconds."""
    source: str                 # a file, or the skin level whose preview video has it
    start: float
    length: float
    lead: float = 0             # how far into it the thing itself happens


# Skins without sounds of their own fire the standard gun in Riot's preview.
# Each cut is one shot with nothing over it, or the end of a burst.
GUNS: Dict[str, Recording] = {
    "ares": Recording("31a074a4-4b4f-3042-1054-c7ad29d1234f", 3.867, 1.1),
    "bandit": Recording("38821bf5-4ff1-2263-b2c9-55bf78e3f411", 2.101, .68),
    "bucky": Recording("1f962646-47ba-cce6-f138-e1a11c200b86", 8.132, 1.0),
    "bulldog": Recording("af913ea1-476e-467a-86e5-f797b1c323a5", 2.766, .7),
    "classic": Recording("42633eb5-4347-8562-11f2-38adb4373748", 3.718, .7),
    "frenzy": Recording("47ee5cb6-4059-df8b-6d40-5daaa01ff49f", 2.509, .33),
    "ghost": Recording("51ba009e-4af0-8255-5ada-8a89d244f24c", 2.899, .42),
    "guardian": Recording("261ca576-45b6-c16a-762e-ca86c89d10e0", 1.979, 1.1),
    "judge": Recording("70538fc5-4f2f-8603-3175-37a45cf90a28", 3.046, .5),
    "marshal": Recording("7054753b-4b03-cd9e-b233-f185a0af569c", 2.875, 1.0),
    "odin": Recording("e96f3e84-471a-b20f-a3c8-39b3a607c9c8", 6.329, .5),
    "operator": Recording("d0cc50b1-4704-676d-6525-889b6f7b9089", 3.364, .95),
    "outlaw": Recording("c992d39c-4c1a-dcd4-1892-f397e63c420e", 2.387, 1.1),
    "phantom": Recording("60fc4e39-4af2-328b-2a1f-59834681dd57", 1.622, .55),
    "sheriff": Recording("b435ec46-484f-8b71-b02f-bb8aa62acafe", 4.298, .65),
    "shorty": Recording("52539664-4c23-9a90-17d4-6aba28ee6463", 1.196, .44),
    "spectre": Recording("1fcfdca5-4998-85d9-eede-f9a8b21349be", 4.826, .6),
    "stinger": Recording("50e340e6-4f71-a026-901e-b98d0490d768", 5.93, .45),
    "vandal": Recording("b0fc7437-4b63-e1a5-164a-cea47af7a32e", 4.393, .6),
    "warden": Recording("2625c46f-49e7-c8fc-842c-e98968cb0308", 4.118, 1.0),
}
CHIMES: Dict[str, Recording] = {        # one step up for each kill in the round
    "kill 1": Recording(_WIKI + "5/54/Base_Kill_1.mp3", 0, 1.3),
    "kill 2": Recording(_WIKI + "1/15/Base_Kill_2.mp3", 0, 1.3),
    "kill 3": Recording(_WIKI + "4/41/Base_Kill_3.mp3", 0, 1.3),
    "kill 4": Recording(_WIKI + "a/af/Base_Kill_4.mp3", 0, 1.35),
    "kill 5": Recording(_WIKI + "2/27/Base_Kill_5.mp3", 0, 4.4),
    "kill 6": Recording(_WIKI + "3/39/Base_Kill_6.mp3", 0, 4.2),
}
LINES: Dict[str, Recording] = {         # the announcer
    "spike planted": Recording(_WIKI + "6/60/AnnouncerSpikePlanted1.mp3", 0, 1.0),
    "last player standing": Recording(_WIKI + "1/1f/AnnouncerLastPlayerLeft1.mp3", 0, 1.5),
    "one enemy remaining": Recording(_WIKI + "1/1a/AnnouncerOneEnemyLeft1.mp3", 0, 1.3),
    "ace": Recording(_WIKI + "1/16/AnnouncerAce1.mp3", 0, .85),
    "clutch": Recording(_WIKI + "f/f2/AnnouncerClutch1.mp3", 0, .85),
    "team ace": Recording(_WIKI + "d/dd/AnnouncerTeamAce1.mp3", 0, 1.45),
    "flawless": Recording(_WIKI + "4/40/AnnouncerFlawless1.mp3", 0, .95),
    "attackers win": Recording(_WIKI + "7/7a/AnnouncerAttackerWin1.mp3", 0, 1.4),
    "defenders win": Recording(_WIKI + "8/8b/AnnouncerDefenderWin1.mp3", 0, 1.25),
}
RECORDINGS: Dict[str, Recording] = {
    **GUNS, **CHIMES, **LINES,
    "plant": Recording(_INSTANTS + "valorant-spike-plant.mp3", .1, 1.6, lead=1.0),
    "defuse": Recording(_INSTANTS + "valorant-defuse.mp3", .1, .82, lead=.6),
}

# How loud each kind is next to a gun, in dB (see ``_loudness``). They are close
# together on purpose, and ``_squeeze`` brings them closer. The spike's beeps
# repeat, so they stay behind the rest.
GUN, CHIME, THEIR_CHIME, HEADSHOT = 0, 1, -6, -6
VOICE, DEVICE, BEEP, BLAST = 0, -3, -12, 0
VOLUME = -29                    # dB: how loud a gun is. Turn everything up or down here
PUNCH = 3                       # dB an attack may stand above the sound it belongs to,
CREST = 8                       # and a single sample above that
LIFT = 6                        # dB: how far quiet moments are brought up
ASIDE = -5                      # dB: what a chime or the announcer goes over steps back
BASS = -10                      # dB: for what is below 200 Hz, which a phone can't play
BLOCK = RATE // 200             # samples; loudness is watched 5 ms at a time
RELEASE_MS = 60                 # how fast what was held down comes back up
CHIME_MS = 90                   # after the shot, which would otherwise bury it
LINE_MS = 500                   # after what it is about
PATIENCE_MS = 1_200             # a line that would come later than this is dropped
# The spike beeps faster as it runs down: (ms since the plant, ms between beeps).
BEEPS = ((40_000, 125), (35_000, 250), (20_000, 500), (0, 1_000))


class Cue(NamedTuple):
    at: float                   # video ms at which the thing itself happens
    sound: str
    level: float                # dB


def _verdict(story: Story, cast: Cast) -> Optional[str]:
    """What the announcer calls the round, always for the team that won it."""
    if story.won is None:
        return None
    winners = cast.us if story.won else next((t for t in cast.team if t != cast.us), None)
    size, kills, alone, fallen = cast.team.count(winners), {}, False, frozenset()
    for beat in story.beats:
        if beat.t > story.end:
            break
        fallen = beat.fallen
        ours, theirs = (beat.us, beat.them) if story.won else (beat.them, beat.us)
        alone = ours == 1 and (alone or theirs > 0)     # until someone is revived
        if beat.kind == "kill" and _by_enemy(beat, cast) and cast.team[beat.actor] == winners:
            kills[beat.actor] = kills.get(beat.actor, 0) + 1
    if max(kills.values(), default=0) >= 5:
        return "ace"
    if alone:
        return "clutch"
    if size > 1 and len(kills) == size:
        return "team ace"
    if story.beats and not any(cast.team[i] == winners for i in fallen):
        return "flawless"
    if story.side is None:
        return None
    return "attackers win" if (story.side == "attack") == story.won else "defenders win"


def _by_enemy(beat, cast: Cast) -> bool:
    return beat.actor is not None and cast.team[beat.actor] != cast.team[beat.victim]


def gun_sound(weapon: str) -> str:
    name = weapon.strip().lower()
    return name if name in GUNS else "knife" if name in ("melee", "knife") else "shot"


def cues(story: Story, cast: Cast, pace: Pace) -> List[Cue]:
    """Everything heard in the video, in no particular order."""
    found: List[Cue] = []
    lines = []                  # (video ms, line)
    kills: Dict[int, int] = {}
    over = pace.when(story.end)
    us, them = cast.team.count(cast.us), len(cast.team) - cast.team.count(cast.us)
    for n, beat in enumerate(story.beats):
        at = pace.beats[n]
        if beat.kind == "plant":
            found.append(Cue(at, "plant", DEVICE))
            lines.append((at + LINE_MS, "spike planted"))
            beep = pace.ends[n]
            while beep < over:
                found.append(Cue(beep, "beep", BEEP))
                since = pace.at(beep)[0] - beat.t
                beep += next(gap for start, gap in BEEPS if since >= start)
        elif beat.kind == "defuse":
            found.append(Cue(at, "defuse", DEVICE))
        else:
            if beat.weapon and beat.weapon != SPIKE:
                found.append(Cue(at, gun_sound(beat.weapon), GUN))
            if _by_enemy(beat, cast):
                kills[beat.actor] = kills.get(beat.actor, 0) + 1
                found.append(Cue(at + CHIME_MS, f"kill {min(kills[beat.actor], 6)}",
                                 CHIME if cast.ours(beat.actor) else THEIR_CHIME))
                if beat.headshot:
                    found.append(Cue(at, "headshot", HEADSHOT))
            if beat.t <= story.end:
                if beat.us == 1 < us and beat.them:
                    lines.append((at + LINE_MS, "last player standing"))
                if beat.them == 1 < them and beat.us:
                    lines.append((at + LINE_MS, "one enemy remaining"))
        us, them = beat.us, beat.them
    if story.ending == ENDINGS["bomb detonated"]:
        found.append(Cue(over, "explosion", BLAST))

    # One voice at a time, and nothing talks over the verdict.
    verdict = _verdict(story, cast)
    last = pace.result + (LINE_MS if verdict else 0)
    free = 0.0
    for at, line in lines:
        start = max(at, free)
        end = start + LINES[line].length * 1000
        if start - at <= PATIENCE_MS and end <= last:
            found.append(Cue(start, line, VOICE))
            free = end
    if verdict:
        found.append(Cue(last, verdict, VOICE))
    return found


# ---------------------------------------------------------------------------
# Sounds made here
# ---------------------------------------------------------------------------

def _ring(seconds: float, *partials):
    """Struck tones: (Hz, strength, seconds to fade to a third)."""
    import numpy as np
    t = np.arange(int(seconds * RATE)) / RATE
    return sum(strength * np.sin(2 * np.pi * hz * t) * np.exp(-t / fade)
               for hz, strength, fade in partials)


def _noise(seconds: float, low: float, high: float):
    """Noise between two pitches, the same every time."""
    import numpy as np
    count = int(seconds * RATE)
    waves = np.fft.rfft(np.random.RandomState(7).standard_normal(count))
    hz = np.fft.rfftfreq(count, 1 / RATE)
    noise = np.fft.irfft(waves / (1 + (low / np.maximum(hz, 1)) ** 4) / (1 + (hz / high) ** 4),
                         count)
    return noise / np.abs(noise).max()


def made(name: str):
    """A sound with no recording to play, or None if silence is better."""
    import numpy as np
    if name == "beep":
        return _ring(.12, (1567, 1, .03), (3134, .4, .02))
    if name == "headshot":
        return _ring(.22, (2150, 1, .05), (3380, .7, .035), (5200, .5, .02))
    if name == "knife":
        noise = _noise(.18, 2_000, 7_000)
        return noise * np.hanning(len(noise))
    if name == "explosion":
        t = np.arange(int(2.6 * RATE)) / RATE
        return (_noise(2.6, 20, 260) * np.exp(-t / .6) + .8 * _noise(2.6, 300, 4_000)
                * np.exp(-t / .3) + .5 * np.sin(2 * np.pi * 42 * t) * np.exp(-t / .5))
    if name == "shot" or name in GUNS:
        t = np.arange(int(.4 * RATE)) / RATE
        return (_noise(.4, 60, 3_500) * np.exp(-t / .05)
                + .6 * np.sin(2 * np.pi * 95 * t) * np.exp(-t / .06))
    if name in CHIMES:
        hz = 330 * 2 ** ((0, 2, 4, 7, 12, 12)[int(name[-1]) - 1] / 12)
        return _ring(1.2, (hz, 1, .35), (hz * 2, .5, .2), (hz * 3, .2, .1))
    return None


# ---------------------------------------------------------------------------
# The track
# ---------------------------------------------------------------------------

def _gain(db: float) -> float:
    return 10 ** (db / 20)


def _filter(samples, curve):
    """``samples`` with every pitch ``curve(hz)`` times as strong."""
    import numpy as np
    done, room = np.empty(len(samples), np.float32), RATE // 10
    for at in range(0, len(samples), 5 * RATE):             # to stay small
        first = max(0, at - room)
        part = samples[first:at + 5 * RATE + room]
        count = 1 << (len(part) + room).bit_length()
        changed = np.fft.irfft(np.fft.rfft(part, count) * curve(np.fft.rfftfreq(count, 1 / RATE)))
        done[at:at + 5 * RATE] = changed[at - first:][:min(5 * RATE, len(samples) - at)]
    return done


def _power(samples):
    """How much of a sound gets through in every BLOCK, on a phone, which is
    much what an ear makes of it at a sensible volume: little of the bass and a
    bit more of the treble."""
    import numpy as np
    heard = _filter(samples, lambda hz: (
        hz ** 2 / (hz ** 2 + 150 ** 2)
        * np.sqrt((1 + 2.5 * (hz / 1_500) ** 4) / (1 + (hz / 1_500) ** 4))))
    return np.add.reduceat(heard ** 2, np.arange(0, len(samples), BLOCK)) / BLOCK


def _moments(samples):
    """The same over the quarter of a second around each BLOCK."""
    import numpy as np
    return np.convolve(_power(samples), np.ones(50) / 50, "same")


def _loudness(samples) -> float:
    """How loud a sound seems, in dB: its loudest quarter of a second."""
    import numpy as np
    return float(10 * np.log10(_moments(samples).max() + 1e-12))


def _ride(track, gains) -> None:
    """Turn ``track`` up and down, in place, by a gain for every BLOCK."""
    import numpy as np
    middles = (np.arange(len(gains)) + .5) * BLOCK
    for at in range(0, len(track), RATE):                   # to stay small
        part = track[at:at + RATE]
        part *= np.interp(np.arange(at, at + len(part)), middles, gains).astype(np.float32)


def _hold(track, limit: float) -> None:
    """Turn ``track`` down, in place, wherever it would hit harder than ``limit``
    dB: just before it does, and back up slowly, so nothing clips or clicks."""
    import numpy as np
    peaks = np.maximum.reduceat(np.abs(track), np.arange(0, len(track), BLOCK))
    hits = np.maximum(np.sqrt(_power(track)), peaks * _gain(-CREST))
    gains = np.pad(_gain(limit) / np.maximum(hits, _gain(limit)), 1, mode="edge")
    gains = np.minimum(np.minimum(gains[:-2], gains[1:-1]), gains[2:])
    back, gain = 1 - np.exp(-1000 * BLOCK / RATE / RELEASE_MS), 1.0
    for i, wanted in enumerate(gains):
        gain = gains[i] = min(wanted, gain + (1 - gain) * back)
    _ride(track, gains)


def _squeeze(track) -> None:
    """Halve, in place, how many dB each quarter of a second is away from a gun:
    less where sounds pile up, more where little is heard."""
    import numpy as np
    _ride(track, np.minimum(np.maximum(_moments(track), 1e-9) ** -.25, _gain(LIFT)))


def _even(samples):
    """A sound as loud as every other, at 0 dB, whose attack doesn't stand out."""
    samples = _filter(samples, lambda hz: (
        (_gain(BASS / 2) + 1j * hz / 200) / (1 + 1j * hz / 200)) ** 2)
    for _ in range(3):                          # a softer attack makes it quieter
        _hold(samples, _loudness(samples) + PUNCH)
    return samples * _gain(-_loudness(samples))


def _step_aside(track, start: int, count: int) -> None:
    """Turn down what is in ``track`` while something that matters more plays."""
    import numpy as np
    ramp = RATE // 20
    first = max(0, start - ramp)
    part = track[first:max(first, start + count + 4 * ramp)]
    part *= np.interp(np.arange(first, first + len(part)),
                      (start - ramp, start, start + count, start + count + 4 * ramp),
                      (1, _gain(ASIDE), _gain(ASIDE), 1)).astype(np.float32)


def save(path: str, heard: List[Cue], seconds: float,
         recording: Callable[[str], Optional[bytes]]) -> None:
    """Mix ``heard`` into a WAV exactly ``seconds`` long. ``recording`` gives a
    sound as 16-bit mono at ``RATE``, or None when it has none."""
    import numpy as np
    track = np.zeros(round(seconds * RATE), np.float32)
    ready = {}
    # The announcer goes over chimes, and chimes over everything else.
    for cue in sorted(heard, key=lambda c: (c.sound in LINES, c.sound in CHIMES, c.at)):
        if cue.sound not in ready:
            data = recording(cue.sound) if cue.sound in RECORDINGS else None
            samples = (np.frombuffer(data, np.int16).astype(np.float32) / 32768 if data
                       else made(cue.sound))
            if samples is not None:
                samples = np.array(samples, np.float32)
                # No clicks where it was cut.
                fade = min(len(samples), RATE // (4 if cue.sound in GUNS else 12))
                samples[-fade:] *= np.linspace(1, 0, fade, dtype=np.float32)
                samples = _even(samples)
            ready[cue.sound] = samples, (RECORDINGS[cue.sound].lead if data else 0)
        samples, lead = ready[cue.sound]
        if samples is None:
            continue
        start = round((cue.at / 1000 - lead) * RATE)
        if cue.sound in LINES:
            _step_aside(track, start, len(samples))
        elif cue.sound in CHIMES:               # only until the next kill can come
            _step_aside(track, start, RATE // 2)
        part = samples[max(0, -start):max(0, len(track) - start)]
        start = max(0, start)
        track[start:start + len(part)] += part * _gain(cue.level)
    fade = min(len(track), RATE // 3)
    track[len(track) - fade:] *= np.linspace(1, 0, fade, dtype=np.float32)
    _squeeze(track)
    _hold(track, PUNCH)                         # together they hit no harder than one
    with wave.open(path, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(RATE)
        for at in range(0, len(track), RATE):
            part = track[at:at + RATE] * (32767 * _gain(VOLUME))
            out.writeframes(part.astype("<i2").tobytes())

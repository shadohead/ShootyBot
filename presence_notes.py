"""What Discord shows of a running Valorant, noted once per kind.

Riot documents little of it, so the bot writes down what it really gets to
see: whether the map is there, how early, and for how many of us. Two activities
can stand for the same game. ``LINKED`` is Riot's own, of players who linked
their Riot account to Discord, and ``DETECTED`` is Discord noticing the program.

Nobody is named, and what other programs write is cut down to words of the game.
"""

import re
import time
import unicodedata
from datetime import datetime, timezone
from typing import Dict, List, NamedTuple, Optional

import discord

LINKED, DETECTED = 1443350165678198935, 700136079562375258
MAX_NOTES = 400         # kinds; after that nothing is written any more
_TEXT, _PICTURE = 80, 160
_GAME_WORDS = re.compile(
    r"\b(?:valorant|abyss|ascent|bind|breeze|corrode|fracture|haven|icebox|lotus|pearl|split|summit|sunset"
    r"|competitive|unrated|swiftplay|spike rush|(?:team )?deathmatch|escalation|premier|custom"
    r"|agent select|pregame|menus?|lobby|queue|party|match|range|in.?game|\d+ ?[-:/] ?\d+)\b", re.I)


class Note(NamedTuple):
    kind: str               # the same for every score, time and size of party
    example: str            # what it looked like when it was first seen


def init_schema(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS presence_notes (
        kind TEXT PRIMARY KEY, example TEXT NOT NULL, first_seen TEXT NOT NULL,
        people INTEGER NOT NULL)""")


def activities(member) -> list:
    """What a member's Discord shows of Valorant, usually nothing or one thing."""
    return [a for a in getattr(member, 'activities', None) or ()
            if isinstance(a, (discord.Activity, discord.Game))
            and a.type is discord.ActivityType.playing and 'valorant' in (a.name or '').lower()]


def _clean(text, limit: int) -> str:
    """One line without control characters. Anybody can put anything here."""
    text = ''.join(' ' if unicodedata.category(c)[0] in 'CZ' else c for c in str(text))
    return ' '.join(text.split())[:limit]


def _text(text, riots: bool, member) -> str:
    if not riots:
        return ' '.join(_GAME_WORDS.findall(_clean(text, _TEXT))) or 'other words'
    names = {n for n in (member.name, member.global_name, member.nick) if n and len(n) > 2}
    text = str(text)
    for name in sorted(names, key=len, reverse=True):
        text = re.sub(re.escape(name), '(name)', text, flags=re.I)
    return _clean(text, _TEXT)


def _picture(key, riots: bool) -> str:
    """An uploaded picture has a key, any other an address, which can name
    somebody unless it is Riot's."""
    address = re.search(r'/https?/([^/?]+)([^?]*)', str(key))
    if address:
        return _clean(address[1] + (address[2] if riots else ''), _PICTURE)
    return _clean(key, _PICTURE) if riots else 'own picture'


def _ago(stamp, now: float) -> str:
    return f"{(now - stamp / 1000) / 60:.0f} min ago" if isinstance(stamp, (int, float)) else 'odd'


def _note(member, activity, now: float) -> Note:
    data = activity.to_dict()
    app, assets, party = (data.get(k) or {} for k in ('application_id', 'assets', 'party'))
    riots = app in (LINKED, DETECTED)
    texts = {**data, **assets}
    changing = {f: _text(texts[f], riots, member)
                for f in ('name', 'details', 'state', 'large_text', 'small_text') if texts.get(f)}
    if party:
        changing['party'] = ' of '.join(str(n)[:4] for n in (party.get('size') or ())[:2]) or 'present'
    changing.update({f: _ago(stamp, now) for f, stamp in (data.get('timestamps') or {}).items()
                     if f in ('start', 'end')})
    fixed = {'app': {LINKED: 'linked', DETECTED: 'detected'}.get(app or None, 'other' if app else 'none')}
    fixed.update({f: _picture(assets[f], riots) for f in ('large_image', 'small_image') if assets.get(f)})
    if data.get('platform'):
        fixed['platform'] = _clean(data['platform'], 20)
    kinds = {**fixed, **{f: re.sub('[0-9]+', '#', value) for f, value in changing.items()}}
    return Note(*(' | '.join(f"{f}: {value}" for f, value in shown.items())
                  for shown in (kinds, {**fixed, **changing})))


def describe(member, now: Optional[float] = None) -> List[Note]:
    """A note of everything a member's Discord shows of Valorant."""
    return [_note(member, activity, now or time.time()) for activity in activities(member)]


def load(db) -> Dict[str, int]:
    """Every kind noted so far, and by how many people it was shown at least."""
    with db._lock:
        conn = db._get_connection()
        try:
            return {row['kind']: row['people'] for row in conn.execute("SELECT * FROM presence_notes")}
        finally:
            conn.close()


def save(db, note: Note, people: int) -> None:
    with db._lock:
        conn = db._get_connection()
        try:
            with conn:
                conn.execute("INSERT INTO presence_notes VALUES (?, ?, ?, ?) "
                             "ON CONFLICT(kind) DO UPDATE SET people = MAX(people, excluded.people)",
                             (*note, datetime.now(timezone.utc).isoformat(timespec='seconds'), people))
        finally:
            conn.close()

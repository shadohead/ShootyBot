"""What a player's Discord tells about the match they are in, and who is in it with them.

Riot's own presence says "Competitive (Sunset) 10 - 9" next to the size of the
party, and nothing but the party in the menu. It is only there for players who
linked their Riot account to Discord (see ``presence_notes``), so one player of a
squad may have to speak for all of them. Its timer is the party's age, which says
nothing about the match, so whether one just started is seen by its score.

Nothing here looks at who else is in the match.
"""

import re
from typing import Iterable, List, NamedTuple, Optional

from presence_notes import LINKED, activities

# The others are over before anybody has read about the map, or aren't about rounds.
MODES = ('competitive', 'premier', 'unrated')
_ON = re.compile(r'\b(?:agent select|pre-?game|loading|in.?(?:an? )?(?:game|match))\b')
_SCORE = re.compile(r'\b(\d{1,2}) ?[-:] ?(\d{1,2})\b')
_BRACKETS = re.compile(r'\(([\w\' -]{2,30})\)')


class Shown(NamedTuple):
    """The match somebody is in."""
    map_name: Optional[str]     # None when Discord doesn't say
    rounds: Optional[int]       # played so far, None when Discord doesn't say
    party: int                  # how many queued together, 0 when Discord doesn't say


def read(member, maps: Iterable[str]) -> Optional[Shown]:
    """The match a member's Discord shows. None in the menu, in any other mode and
    when it shows nothing at all. ``maps`` are those there are. A newer one is
    understood where Riot writes it, in brackets."""
    for activity in activities(member):
        shown = activity.to_dict()
        text = ' / '.join(str(t) for t in (shown.get('details'), shown.get('state'),
                                           (shown.get('assets') or {}).get('large_text')) if t)
        words = text.lower()
        if not any(mode in words for mode in MODES):
            continue
        score = _SCORE.search(words)
        map_name = next((name for name in maps
                         if re.search(rf'\b{re.escape(name.lower())}\b', words)), None)
        if map_name is None and shown.get('application_id') == LINKED:
            brackets = _BRACKETS.search(text)
            if brackets and not _ON.search(brackets[1].lower()):
                map_name = brackets[1]
        if map_name or score or _ON.search(words):
            size = (shown.get('party') or {}).get('size') or [0]
            return Shown(map_name, score and int(score[1]) + int(score[2]), size[0])
    return None


def _only_open(member) -> bool:
    """Whether Discord shows somebody with Valorant open, and nothing more about it."""
    shown = [activity.to_dict() for activity in activities(member)]
    return bool(shown) and not any(a.get('application_id') == LINKED or a.get('details')
                                   or a.get('state') for a in shown)


def just_started(before, after, maps: Iterable[str]) -> bool:
    """Whether a change of presence is a match beginning, or one that just began.
    Without a score that takes somebody who was seen outside of it before: when a
    presence comes back after a lost connection, the match may be half over."""
    now = read(after, maps)
    if now is None or now.rounds is not None:
        return now is not None and now.rounds == 0
    then = read(before, maps)
    if then is not None:
        return then.map_name is None and now.map_name is not None
    return bool(activities(before)) and not _only_open(before)


def squad(member, around: Iterable, maps: Iterable[str]) -> List:
    """The member and who of the people around them is in the same match: whoever
    shows the same one, and, unless the member queued alone, whoever has the game
    open and shows nothing about it."""
    match, found = read(member, maps), [member]
    for other in around:
        theirs = read(other, maps)
        if (theirs.map_name == match.map_name if theirs
                else match.party != 1 and _only_open(other)):
            found.append(other)
    return found

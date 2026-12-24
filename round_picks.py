"""Which rounds of a match to watch, and what to say about each.

``retold`` gives the stories of ``round_replay`` the words and the order of the match
page: what a player did and against which odds, and what turned the match most first. So
the videos under a recap, their thread and the page behind the recap's button never tell
a round in two ways.

It isn't in ``round_replay`` because that takes part in making the videos, and a change
to anything that does makes all of them again (``replay_library.fingerprint``).

Blocking, some 30 ms for a match. No Discord, network, database or drawing here.
"""

from typing import Any, Dict, List, Optional, Tuple

from match_facts import Facts
from round_replay import Cast, Story, stories
from win_chance import TURNED, Course, Play, courses, deeds, percent, play_of_the_match

CLOSE = .9                      # of a round's weight, for another to be as good to show
_FIRST = 200                    # on top of a weight, more than any round has without it


def _headlines(story: Story, cast: Cast, told: Course, play: Optional[Play], chance: float
               ) -> Tuple[str, ...]:
    """``chance`` is what the page says we won or lost the round from."""
    news = abs(told.won - chance) >= TURNED
    end = f"{'won' if told.won else 'lost'} from {percent(chance)}"
    if play is None:
        # "Lost from 5v3" says it already.
        said = not news or story.headlines[0].startswith(("Won from ", "Lost from "))
        return story.headlines if said else (end.capitalize(), *story.headlines)
    who, by = f"{cast.who(play.player, True)} ", f" by {cast.who(play.player)}"
    if not news:
        words = play.deed
    elif play.alone and told.won and percent(play.chance) == percent(chance):
        words = f"{play.deed} from {percent(chance)}"       # the clutch itself began there
    else:
        words = f"{play.deed}, {end}"
    # What else there is to say about the round, but not about the same player.
    return (who + words, *(h for h in story.headlines if not (h.startswith(who) or h.endswith(by))))


def retold(replay: Dict[str, Any], cast: Cast) -> List[Story]:
    """Every round, with what the match page says about it as the first headline and how
    much it turned the match as its weight. The play of the match weighs the most."""
    facts, result = Facts(replay), []
    best = play_of_the_match(facts, cast.us)
    known, plays = courses(facts, cast.us), deeds(facts, cast.us)
    for story in stories(replay, cast):
        told, play = known.get(story.number), plays.get(story.number)
        first = play is not None and play == best
        result.append(story._replace(weight=0) if told is None else story._replace(
            headlines=_headlines(story, cast, told, play, play.chance if first else told.turned),
            weight=round(100 * told.weight) + _FIRST * first))
    return result


def _kind(play: Play) -> str:
    return "clutch" if play.alone else "defuse" if play.defused else "kills"


def to_watch(replay: Dict[str, Any], cast: Cast, told: List[Story]) -> List[Story]:
    """The two of the ``retold`` rounds to show under a recap: the play of the match, or
    without one the round we won that turned the most, and the one we lost that did. If
    both are about the same kind of play, another that turned about as much and isn't has
    the second place. Fewer than two only if no more can be shown."""
    ranked = sorted((s for s in told if s.beats), key=lambda s: (-s.weight, -s.number))
    if len(ranked) < 2:
        return ranked
    first = next((s for s in ranked if s.won), ranked[0])
    others = [s for s in ranked if s.won is not first.won] or ranked[1:]
    kinds = {number: _kind(play) for number, play in deeds(Facts(replay), cast.us).items()}
    taken = kinds.get(first.number)
    if taken and kinds.get(others[0].number) == taken:
        others = [s for s in others if s.weight >= CLOSE * others[0].weight
                  and kinds.get(s.number, taken) != taken] or others
    return [first, others[0]]

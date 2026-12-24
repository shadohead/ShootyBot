"""Who gets which accolade: two for everyone in a squad and two for the squad together
(``accolades``), always true, and flattering or funny.

Every rule counts one thing (``award_rules``). Only whoever in the squad did it
most may get the accolade, so "Door kicker" is always the one with the most first
kills. Rules are compared by how unusual the number is for a squad's best,
measured over real matches, and the set of accolades that stands out most as a
whole wins. That way they change from match to match, and a quiet game still ends
in something that player really did.

The first one is never about something bad. The second may tease (``Rule.tease``).
A record the match broke (``records``) comes before all of that: a best takes the
first place and a worst the second.

No Discord, network or database here, and of the drawing only how wide a text is.
"""

from datetime import datetime
from types import MappingProxyType
from typing import (Any, Callable, Dict, Iterable, Iterator, List, Mapping, NamedTuple, Optional,
                    Tuple)

from award_player import Found, Player, Words
from award_rules import ANY_SQUAD, ANYBODY, KIND, PERSONAL, RULES, SQUAD_RULES, Rule
from award_squad import Squad
from match_facts import Facts
from records import Broken
from replay_chart import _font

LEAD_BONUS = 0.25               # for being the only one with the best number
EACH = 2                        # accolades for a player, and for the whole squad
# What the card has for an accolade: how wide a title and a line may be in pixels,
# and the size of each and whether it is bold.
ROOM = 282
TITLE, LINE = (25, True), (27, False)


class Award(NamedTuple):
    key: str
    title: str
    text: str
    mark: str = "🏅"            # for a recap without a picture


def _fitting(words: Words) -> str:
    """The first wording of a line there is room for, or else the last."""
    options = (words,) if isinstance(words, str) else words
    return next((text for text in options if _font(*LINE).getlength(text) <= ROOM), options[-1])


def _award(rule: Rule, words: Words, agent: str = "") -> Award:
    return Award(rule.key, rule.title.format(agent=agent), _fitting(words), rule.mark)


def _of_record(broken: Broken) -> Award:
    return Award(broken.key, broken.title, _fitting(broken.words), broken.mark)


def _different(one: Award, other: Award) -> bool:
    """Whether two for the same player are about different things."""
    return (one.text != other.text
            and KIND.get(one.key, one.key) != KIND.get(other.key, other.key))


def _counted(facts: Facts, rules: Iterable[Rule], who: Dict[Any, Any]
             ) -> Iterator[Tuple[Rule, Dict[Any, Found]]]:
    """Each rule with everyone whose number is worth a mention: ``who`` has a
    ``Player`` for each index, or the ``Squad``. When not every kill is known, only
    the rules that read the scoreboard."""
    for rule in rules:
        if facts.complete or rule.totals:
            found = {i: rule.find(one) for i, one in who.items()}
            yield rule, {i: f for i, f in found.items() if f and f[0] >= rule.least and f[0] > 0}


class Offer(NamedTuple):
    """One accolade, and what giving it to each of these players is worth."""
    tease: bool
    to: List[Tuple[float, int, Award]]


def _offers(facts: Facts, players: Dict[int, Player]) -> List[Offer]:
    """Everything that somebody in the squad did most."""
    offers = []
    for rule, found in _counted(facts, RULES, players):
        best = max((value for value, _ in found.values()), default=0)
        leaders = [i for i, (value, _) in found.items() if value == best]
        to = []
        for i in found if rule.rare else leaders:
            value, words = found[i]
            strength = rule.strength(value, facts.rounds)
            if strength >= 0 or not rule.tease:
                # Within reach of a squad's usual best is worth something, more is worth more.
                to.append((1.5 + max(strength, -1) + LEAD_BONUS * (leaders == [i]), i,
                           _award(rule, words, facts.agent[i])))
        offers.append(Offer(rule.tease, to))
    return offers


def _personal(players: Dict[int, Player]) -> List[Offer]:
    """What is true of a player by themselves. These only win against each other, and
    for whoever led nothing."""
    offers = []
    for rank, (key, title, find, least) in enumerate(PERSONAL):
        found = {i: find(p) for i, p in players.items()}
        offers.append(Offer(False, [(.4 - .05 * rank, i, Award(key, title, _fitting(words)))
                                    for i, (value, words) in found.items() if value >= least]))
    return offers


def _hand_out(offers: Iterable[List[Tuple[float, int, Award]]]) -> Dict[int, Award]:
    """At most one of them for each player: for as many players as can be, and then
    the ones that are worth most together."""
    # After each offer, the best total for every set of players who have one.
    best: Dict[frozenset, Tuple[float, Dict[int, Award]]] = {frozenset(): (0, {})}
    for offer in offers:
        for have, (total, given) in list(best.items()):
            for score, i, award in offer:
                now = have | {i}
                if i not in have and total + score > best.get(now, (-1, None))[0]:
                    best[now] = total + score, {**given, i: award}
    return max(best.items(), key=lambda one: (len(one[0]), one[1][0]))[1][1]


Accolades = Dict[Optional[int], Tuple[Award, ...]]


def accolades(facts: Facts, team: str, squad: List[int], who: Callable[[int], str],
              started: Optional[datetime] = None,
              records: Mapping[Optional[int], Broken] = MappingProxyType({})) -> Accolades:
    """Up to ``EACH`` for each of ``squad``, by index in the replay, and under None for
    the whole ``team``. No two are the same while there is anything else to say, and
    one player's are about different things. ``who`` names a player, ``started`` is
    when the match began, on the clock the bot goes by, and ``records`` are those it
    broke. Everybody gets something, unless there were no rounds. When not every kill
    is known, only the scoreboard has something to say.
    """
    if not facts.rounds:
        return {}
    players = {i: Player(facts, i, who) for i in squad[:8]}
    offers = _offers(facts, players) + (_personal(players) if facts.complete else [])
    best = {i: _of_record(records[i]) for i in players if i in records and not records[i].tease}
    worst = {i: _of_record(records[i]) for i in players if i in records and records[i].tease}
    first = {**best, **_hand_out([one for one in offer.to if one[1] not in best]
                                 for offer in offers if not offer.tease)}
    # Nobody goes home with less, even if it is with the same as somebody else.
    anybody = {i: [_award(rule, found[1]) for rule in ANYBODY for found in [rule.find(p)] if found]
               for i, p in players.items()}
    for i in players:
        first.setdefault(i, anybody[i][0])
    gone = {award.key for award in first.values()}
    second = {**worst, **_hand_out(
        [(worth, i, award) for worth, i, award in offer.to
         if award.key not in gone and i not in worst and _different(first[i], award)]
        for offer in offers)}
    for i in players:
        spare = next((award for award in anybody[i] if _different(first[i], award)), None)
        if i not in second and spare:
            second[i] = spare
    return {None: _of_the_squad(Squad(facts, team, who, started), records.get(None)),
            **{i: (first[i], second[i]) if i in second else (first[i],) for i in players}}


def _of_the_squad(squad: Squad, record: Optional[Broken] = None) -> Tuple[Award, ...]:
    """A record, and what stands out most about the whole squad. Like a player's, the
    first one is never about something bad, so only one can be."""
    found = [(rule.strength(told[None][0], squad.facts.rounds), rule, told[None][1])
             for rule, told in _counted(squad.facts, SQUAD_RULES, {None: squad}) if told]
    # The best first, and before it whatever is best without teasing.
    ranked = [(record.tease, _of_record(record))] if record else []
    ranked += [(rule.tease, _award(rule, words))
               for strength, rule, words in sorted(found, key=lambda one: -one[0])
               if strength >= 0 or not rule.tease]
    ranked.append((False, _award(ANY_SQUAD, ANY_SQUAD.find(squad)[1])))
    first = next(award for tease, award in ranked if not tease)
    others = [award for _, award in ranked if _different(first, award)]
    return (first, *others)[:EACH]

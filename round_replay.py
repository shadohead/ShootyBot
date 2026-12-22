"""Pure round replays: what happened, where, and which moments mattered.

``build`` reduces a full Henrik match to a small document that outlives the
raw payload: who died when, everyone's position at each kill, plant and
defuse, and nothing about players' names. ``tell`` reads one round of it from
one team's side and marks the moments worth looking at: trades, deaths nobody
traded, 1v1s and clutches, multi-kills, and leads that got away.

Positions exist only at those events. Nothing here says how anyone moved
between them, and distances are straight lines that ignore walls and height,
so wording stays with what was recorded.

No Discord, network, database or drawing here.
"""

import math
from typing import Any, Dict, List, NamedTuple, Optional, Tuple

from positions import _time, apply_side_resolver, normalize

REPLAY_VERSION = 1
# The trade window KAST uses (ValorantClient.TRADE_WINDOW_MS).
TRADE_WINDOW_MS = 3_000
SPIKE_MS = 45_000               # plant to detonation
UNITS_PER_METRE = 100
SWING_LEAD = 2                  # players up before losing counts as a lead lost
KEY_WEIGHT = 50                 # tags at or above this are key moments
ROUND_MODES = ("competitive", "unrated", "premier", "swiftplay", "spikerush")


# ---------------------------------------------------------------------------
# The stored document
# ---------------------------------------------------------------------------

def build(raw: Dict[str, Any], side_resolver=None) -> Optional[Dict[str, Any]]:
    """The compact replay of a full match, or None when it has no rounds.

    Players are referred to by index. A round whose kills are not all timed
    keeps its result but no events, because the order and the head count
    would be guesses.
    """
    try:
        n = normalize(raw)
    except (ValueError, TypeError, AttributeError):
        return None
    data = raw.get("data", raw)
    if isinstance(data, list):
        data = data[0]
    if n["mode"] not in ROUND_MODES or not data.get("rounds"):
        return None
    apply_side_resolver(n, data, side_resolver)

    index = {puuid: i for i, puuid in enumerate(n["roster"])}
    players = []
    for puuid, p in n["roster"].items():
        agent = p["agent"]
        players.append([puuid, agent.get("name") if isinstance(agent, dict) else agent,
                        p["team"]])

    def spots(positions):
        return [[index[q], round(p["x"]), round(p["y"]),
                 round(p["view_radians"], 2) if _time(p.get("view_radians")) else None]
                for q, p in positions.items() if q in index]

    rounds, score = [], {"red": 0, "blue": 0}
    for r in n["rounds"]:
        if r["winner"] in score:
            score[r["winner"]] += 1
        events, seen = [], set()
        timed = all(_time(e["t"]) for e in r["events"])
        for e in sorted(r["events"], key=lambda e: e["t"]) if timed else ():
            killed = e["kind"] == "kill"
            # A revived player can die twice, so the time is part of it.
            identity = (e["kind"], e["t"], e.get("victim"))
            if identity in seen or (killed and e["victim"] not in index):
                continue
            seen.add(identity)
            at = e["death_location"] if killed else e["location"]
            event = {"k": e["kind"], "t": round(e["t"]),
                     "a": index.get(e["killer"] if killed else e["actor"]),
                     "p": spots(e["positions"])}
            if at:
                event["at"] = [round(at["x"]), round(at["y"])]
            if killed:
                event["v"] = index[e["victim"]]
                if e.get("weapon"):
                    event["w"] = e["weapon"]
            events.append(event)
        rounds.append({"win": r["winner"], "atk": r["attacker"], "e": events})

    metadata = n["metadata"]
    map_ref = metadata.get("map")
    return {
        "v": REPLAY_VERSION,
        "map": map_ref.get("name") if isinstance(map_ref, dict) else map_ref,
        "players": players,
        "score": score,
        "rounds": rounds,
    }


# ---------------------------------------------------------------------------
# Telling a round
# ---------------------------------------------------------------------------

class Tag(NamedTuple):
    """One thing worth noticing about a moment. ``tone`` is good, bad or note."""
    key: str
    text: str
    tone: str
    weight: int


class Beat(NamedTuple):
    """One kill, plant or defuse, with the head count once it has happened."""
    t: int
    kind: str
    actor: Optional[int]
    victim: Optional[int]
    text: str                   # "Seleção (Hush) killed enemy Chamber with Vandal"
    good: Optional[bool]        # for the team the story is told from
    us: int
    them: int
    tags: Tuple[Tag, ...]
    helper: Optional[Tuple[int, int]]   # nearest living teammate of our victim, metres
    avenged: Optional[int]      # the teammate this kill traded
    fallen: frozenset           # everyone who is down, revives allowed for

    @property
    def key(self) -> bool:
        return any(tag.weight >= KEY_WEIGHT for tag in self.tags)


class Story(NamedTuple):
    number: int
    won: Optional[bool]
    side: Optional[str]         # attack, defense or None when unknown
    beats: Tuple[Beat, ...]
    headlines: Tuple[str, ...]  # most telling first, never empty
    weight: int                 # how much this round stands out in the match
    best: int                   # the beat to open on


def our_team(replay: Dict[str, Any], linked) -> str:
    """The team with the most linked players, else the winners."""
    teams = [team for puuid, _, team in replay["players"] if puuid in linked]
    if teams:
        return max(sorted(set(teams)), key=teams.count)
    score = replay["score"]
    return max(sorted(score), key=score.get)


class Cast:
    """Names for one match as the squad sees it.

    Linked players go by name. Anyone else is only ever an agent, so
    strangers' names stay out of pictures people may share.
    """

    def __init__(self, replay: Dict[str, Any], names: Dict[str, str], linked=None) -> None:
        """``names`` are the players to name; ``linked`` everyone whose team is
        ours, when that is more people than can be named here."""
        self.linked = {i: names[p[0]] for i, p in enumerate(replay["players"]) if p[0] in names}
        self.team = [p[2] for p in replay["players"]]
        self.agent = [p[1] or "Unknown" for p in replay["players"]]
        self.us = our_team(replay, names or linked or ())

    def ours(self, i: Optional[int]) -> bool:
        return i is not None and self.team[i] == self.us

    def short(self, i: int) -> str:
        """For under a portrait, where the side is already clear."""
        return self.linked.get(i) or self.agent[i]

    def who(self, i: int, start: bool = False) -> str:
        """In a phrase. Both teams can have the same agent, so say whose."""
        if i in self.linked:
            return self.linked[i]
        side = 'our' if self.ours(i) else 'enemy'
        return f"{side.title() if start else side} {self.agent[i]}"

    def full(self, i: int) -> str:
        if i in self.linked:
            return f"{self.linked[i]} ({self.agent[i]})"
        return f"{'teammate' if self.ours(i) else 'enemy'} {self.agent[i]}"


def nearest_teammate(event: Dict[str, Any], victim: int, team: List[str]
                     ) -> Optional[Tuple[int, int]]:
    """The victim's closest living teammate at their death, in whole metres."""
    if "at" not in event:
        return None
    x, y = event["at"]
    gaps = [(math.hypot(px - x, py - y), i) for i, px, py, _ in event["p"]
            if i != victim and team[i] == team[victim]]
    if not gaps:
        return None
    gap, i = min(gaps)
    return i, round(gap / UNITS_PER_METRE)


def _trade_of(events, i: int, team: List[str]) -> Optional[int]:
    """Index of the death that kill ``i`` traded: its victim had just killed
    a teammate of the killer. The latest one, when there are several."""
    kill = events[i]
    for j in range(i - 1, -1, -1):
        death = events[j]
        if kill["t"] - death["t"] > TRADE_WINDOW_MS:
            return None
        if (death["k"] == "kill" and death["a"] == kill["v"] and kill["t"] > death["t"]
                and team[death["v"]] == team[kill["a"]] != team[kill["v"]]):
            return j
    return None


def tell(replay: Dict[str, Any], number: int, cast: Cast) -> Story:
    """Round ``number`` (from 1) as ``cast.us`` lived it."""
    rnd = replay["rounds"][number - 1]
    events, team = rnd["e"], cast.team
    won = None if rnd["win"] not in ("red", "blue") else rnd["win"] == cast.us
    side = None if rnd["atk"] not in ("red", "blue") else (
        "attack" if rnd["atk"] == cast.us else "defense")

    # Kills after the round is decided still happened, but trade nothing and
    # swing nothing.
    planted = next((e["t"] for e in events if e["k"] == "plant"), None)
    defused = next((e["t"] for e in events if e["k"] == "defuse"), None)
    end = defused if defused is not None else (
        planted + SPIKE_MS if planted is not None else math.inf)

    enemy_kill = [e["k"] == "kill" and e["a"] is not None and team[e["a"]] != team[e["v"]]
                  for e in events]
    trade = [_trade_of(events, i, team) if enemy_kill[i] and e["t"] <= end else None
             for i, e in enumerate(events)]
    traded = {j for j in trade if j is not None}
    kills: Dict[int, List[int]] = {}
    for i, e in enumerate(events):
        if enemy_kill[i]:
            kills.setdefault(e["a"], []).append(i)
    first = next((i for i, yes in enumerate(enemy_kill) if yes), None)

    standing = _alive_after_each(events, len(team))
    counts, helpers = [], []
    tags: List[List[Tag]] = [[] for _ in events]
    last_stand = None           # (beat, player, enemies) when we are down to one
    their_stand = None
    duel = None                 # beat at which it became a 1v1
    untraded = 0
    for i, e in enumerate(events):
        live = e["t"] <= end
        helper = None
        us = [p for p in standing[i] if cast.ours(p)]
        them = [p for p in standing[i] if not cast.ours(p)]
        counts.append((len(us), len(them)))
        if e["k"] == "kill" and live:
            mine = cast.ours(e["v"])
            if i == first:
                tags[i].append(Tag("first", "First death" if mine else "First blood",
                                   "bad" if mine else "good", 50 if mine else 45))
            if trade[i] is not None:
                death = events[trade[i]]
                gap = (e["t"] - death["t"]) / 1000
                tags[i].append(
                    Tag("trade", f"They traded in {gap:.1f}s", "bad", 40) if mine else
                    Tag("trade", f"Traded {cast.who(death['v'])} in {gap:.1f}s", "good", 60))
            if mine and enemy_kill[i]:
                helper = nearest_teammate(e, e["v"], team)
                if us and i not in traded:
                    untraded += 1
                    tags[i].append(Tag("untraded", "Not traded", "bad", 58))
                    if helper:
                        tags[i].append(Tag(
                            "help", f"Nearest teammate {helper[1]} m", "note", 30))
            if last_stand is None and len(us) == 1 and them:
                last_stand = (i, us[0], len(them))
            if their_stand is None and len(them) == 1 and us:
                their_stand = (i, them[0], len(us))
            if duel is None and len(us) == 1 and len(them) == 1:
                duel = i
        elif e["k"] == "plant":
            tags[i].append(Tag("plant", "Spike down", "note", 20))
        elif e["k"] == "defuse":
            mine = cast.ours(e["a"])
            tags[i].append(Tag("defuse", "Defused" if mine else "They defused",
                               "good" if mine else "bad", 48))
        helpers.append(helper)

    headlines: List[Tuple[int, str]] = []
    decided = [i for i, e in enumerate(events) if e["t"] <= end]

    for player, own in kills.items():
        if len(own) >= 3:
            mine = cast.ours(player)
            aced = len(own) >= 5
            words = "Ace" if aced else f"{len(own)} kills"
            weight = {3: 64, 4: 74}.get(len(own), 100)
            who = cast.who(player)
            tags[own[-1]].append(Tag("multi", f"{words}: {who}",
                                     "good" if mine else "bad", weight if mine else weight - 12))
            headlines.append((weight if mine else weight - 12,
                              f"{'Ace' if aced else words} by {who}"))

    if decided:
        last = decided[-1]
        if duel is not None:
            i = duel
            a = next(p for p in standing[i] if cast.ours(p))
            b = next(p for p in standing[i] if not cast.ours(p))
            tags[i].append(Tag("duel", f"1v1: {cast.who(a)} v {cast.who(b)}", "note", 70))
        if last_stand and won is not None:
            i, player, size = last_stand
            if size > 1:
                tags[i].append(Tag("clutch", f"1v{size}: {cast.who(player)}", "note", 62))
            tone = "good" if won else "bad"
            if won:
                text = (f"{cast.who(player, True)} won the 1v1" if size == 1
                        else f"{cast.who(player, True)} clutched the 1v{size}")
                weight = 80 + 4 * min(size, 5)
            else:
                text = f"{cast.who(player, True)} lost the 1v{size}"
                weight = 78 if size == 1 else 56 - size
            # A lost stand ends with that player's death, not a later defuse.
            fell = next((j for j in decided if j > i and player not in standing[j]), last)
            tags[last if won else fell].append(Tag("result", text, tone, weight))
            headlines.append((weight, text))
        if won is not None:
            sign = -1 if won else 1
            leads = [sign * (counts[i][0] - counts[i][1]) for i in decided]
            peak = max(leads)
            if peak >= SWING_LEAD:
                i = decided[leads.index(peak)]
                state = f"{counts[i][0]}v{counts[i][1]}"
                tags[i].append(Tag("swing", f"{'Down' if won else 'Up'} {state}, "
                                            f"{'won' if won else 'lost'} the round",
                                   "good" if won else "bad", 84 if won else 88))
                headlines.append((84 if won else 88,
                                  f"{'Won' if won else 'Lost'} from {state}"))
    if untraded >= 2:
        headlines.append((42 + untraded, f"{untraded} deaths not traded"))
    if won and counts and counts[-1][0] == team.count(cast.us):
        headlines.append((52, "Nobody died"))
    if first is not None and won is not None:
        ours = not cast.ours(events[first]["v"])
        headlines.append((10, f"{'Won' if won else 'Lost'} after "
                              f"{'first blood' if ours else 'first death'}"))
    if not headlines:
        headlines.append((0, "Won" if won else "Drawn" if won is None else "Lost"))
    headlines.sort(key=lambda h: -h[0])

    beats = []
    for i, e in enumerate(events):
        ordered = tuple(sorted(tags[i], key=lambda t: -t.weight))
        beats.append(Beat(
            t=e["t"], kind=e["k"], actor=e["a"], victim=e.get("v"),
            text=_sentence(e, enemy_kill[i], cast),
            good=((not cast.ours(e["v"])) if e["k"] == "kill"
                  else cast.ours(e["a"]) if e["a"] is not None else None),
            us=counts[i][0], them=counts[i][1], tags=ordered, helper=helpers[i],
            avenged=events[trade[i]]["v"] if trade[i] is not None else None,
            fallen=frozenset(range(len(team))) - frozenset(standing[i])))
    best = max(range(len(beats)), default=0,
               key=lambda i: (beats[i].tags[0].weight if beats[i].tags else 0, -i))
    return Story(number, won, side, tuple(beats),
                 tuple(text for _, text in headlines), headlines[0][0], best)


def _alive_after_each(events, players: int) -> List[List[int]]:
    """Who is standing once each event has happened.

    Someone recorded on the map after their death was revived.
    """
    died: Dict[int, int] = {}
    result = []
    for e in events:
        for i, *_ in e["p"]:
            if died.get(i, e["t"]) < e["t"]:
                del died[i]
        if e["k"] == "kill":
            died[e["v"]] = e["t"]
        result.append([p for p in range(players) if p not in died])
    return result


def _sentence(e: Dict[str, Any], enemy_kill: bool, cast: Cast) -> str:
    def subject(i):             # never capitalise a player's own name
        name = cast.full(i)
        return name if i in cast.linked else name[0].upper() + name[1:]
    if e["k"] != "kill":
        who = subject(e["a"]) if e["a"] is not None else "Someone"
        return f"{who} {'planted' if e['k'] == 'plant' else 'defused'} the spike"
    if enemy_kill:
        weapon = f" with {e['w']}" if e.get("w") else ""
        return f"{subject(e['a'])} killed {cast.full(e['v'])}{weapon}"
    if e["a"] is None or e["a"] == e["v"]:
        return f"{subject(e['v'])} died"
    return f"{subject(e['v'])} was killed by {cast.full(e['a'])}, on their own team"


def stories(replay: Dict[str, Any], cast: Cast) -> List[Story]:
    return [tell(replay, n, cast) for n in range(1, len(replay["rounds"]) + 1)]


def key_rounds(told: List[Story], limit: int = 3) -> List[Story]:
    """The rounds that stand out most, later ones first among equals, in
    playing order."""
    ranked = sorted((s for s in told if s.beats), key=lambda s: (-s.weight, -s.number))
    return sorted(ranked[:limit], key=lambda s: s.number)


def clock(ms: float) -> str:
    return "%d:%02d" % divmod(int(ms // 1000), 60)

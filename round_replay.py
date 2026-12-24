"""Pure round replays: what happened, where, and which moments mattered.

``build`` reduces a full Henrik match to a small document that outlives the raw
payload: who died when and to what, everyone's position at each kill, plant and
defuse, what each player bought and whom they hurt. ``tell`` reads one round of
it from one team's side and marks the moments worth looking at: trades, deaths
nobody traded, 1v1s and clutches, multi-kills, and leads that got away.

Positions exist only at those events. Nothing here says how anyone moved
between them, and distances are straight lines that ignore walls and height,
so wording stays with what was recorded.

No Discord, network, database or drawing here.
"""

import math
from collections import Counter
from typing import Any, Dict, List, NamedTuple, Optional, Tuple

from positions import _time, apply_side_resolver, normalize

REPLAY_VERSION = 4
# The trade window KAST uses (ValorantClient.TRADE_WINDOW_MS).
TRADE_WINDOW_MS = 3_000
SPIKE_MS = 45_000               # plant to detonation
SPIKE = "Spike"                 # the "weapon" of a death in the explosion
ROUND_MS = 100_000              # barriers down to time up; 0 is barriers down
UNITS_PER_METRE = 100
OFF_MAP = 30_000                # farther out than any map goes, where Iso's arena is
SWING_LEAD = 2                  # players up before losing counts as a lead lost
KEY_WEIGHT = 50                 # tags at or above this are key moments
RECAP_WEIGHT = 60               # rounds at or above this stand out in a recap
ROUND_MODES = ("competitive", "unrated", "premier", "swiftplay", "spikerush")
# Second pistol round, counted from 0. Spike rush has no economy.
HALF = {"competitive": 12, "unrated": 12, "premier": 12, "swiftplay": 4}
# A team's total loadout value at the start of a round, as VCT coverage names it.
BUYS = ((20_000, "Full buy"), (10_000, "Semi-buy"), (5_000, "Semi-eco"), (0, "Eco"))
ENDINGS = {"eliminated": "Elimination", "bomb defused": "Spike defused",
           "bomb detonated": "Spike detonated", "round timer expired": "Time ran out"}
SURRENDERED = "surrendered"     # how a round nobody played any more "ended"


# ---------------------------------------------------------------------------
# The stored document
# ---------------------------------------------------------------------------

def _buy(stats: Dict[str, Any]) -> Optional[List[Any]]:
    """[loadout value, credits left, weapon, armour] at the start of a round."""
    economy = stats.get("economy") or {}
    value, left = economy.get("loadout_value"), economy.get("remaining")
    if not _time(value) or not _time(left):
        return None
    return [value, left, (economy.get("weapon") or {}).get("name"),
            (economy.get("armor") or {}).get("name")]


def _damage(stats: List[Dict[str, Any]], index: Dict[str, int], team: Dict[str, str]
            ) -> Optional[List[List[int]]]:
    """[who, which enemy, how much] over a round, or None unless all of it is known."""
    result = []
    for p in stats:
        dealt, me = p.get("damage_events"), p["player_puuid"]
        if dealt is None or not all(_time(d.get("damage")) for d in dealt):
            return None
        hurt = Counter()
        for d in dealt:
            foe = d.get("receiver_puuid")
            if foe in index and team[foe] != team[me]:
                hurt[index[foe]] += round(d["damage"])
        result += [[index[me], foe, much] for foe, much in hurt.items() if much]
    return result if len(stats) == len(index) else None


def _details(raw_round: Dict[str, Any], index: Dict[str, int], team: Dict[str, str]):
    """What a v2/v3 round says beyond its events: every player's buy, the hits
    behind each kill, who assisted it, and the damage everyone did to each enemy.

    Hits are a pair's total for the round, so when one player killed the same
    victim twice (a revive) they can't be split and are left out.
    """
    stats = [p for p in raw_round.get("player_stats") or [] if p.get("player_puuid") in index]
    buys = [None] * len(index)
    hits, assists, seen = {}, {}, set()
    for p in stats:
        me = p["player_puuid"]
        buys[index[me]] = _buy(p)
        for k in p.get("kill_events") or []:
            victim = k.get("victim_puuid")
            assists[victim, k.get("kill_time_in_round")] = sorted(
                {index[a["assistant_puuid"]] for a in k.get("assistants") or []
                 if a.get("assistant_puuid") in index})
            if (me, victim) in seen:
                hits.pop((me, victim), None)
                continue
            seen.add((me, victim))
            dealt = [d for d in p.get("damage_events") or [] if d.get("receiver_puuid") == victim]
            total = [sum(d.get(part) or 0 for d in dealt)
                     for part in ("headshots", "bodyshots", "legshots")]
            if any(total):
                hits[me, victim] = total
    return (buys if any(buys) else None), hits, assists, _damage(stats, index, team)


def _count(value) -> Optional[int]:
    return round(value) if _time(value) else None


def _totals(p: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """A player's final scoreboard line, which their kills in the rounds can't
    give: score, damage and every hit. A number Henrik left out is None."""
    stats = p.get("stats")
    if not isinstance(stats, dict) or not stats:
        return None
    spent = ((p.get("economy") or {}).get("spent") or {}).get("overall")
    casts = [(p.get("ability_casts") or {}).get(k) for k in ("c_cast", "q_cast", "e_cast", "x_cast")]
    return {**{k: _count(stats.get(k)) for k in (
                "kills", "deaths", "assists", "score", "headshots", "bodyshots", "legshots")},
            "damage": _count(p.get("damage_made")), "taken": _count(p.get("damage_received")),
            "spent": _count(spent), "rank": p.get("currenttier_patched"),
            "casts": sum(casts) if all(_time(c) for c in casts) else None}


def played_rounds(match: Any) -> Any:
    """A full match without the rounds nobody played after a surrender.

    Henrik lists those too, gives them all to the winner and counts them in
    ``rounds_played``, which would water down every per-round stat. Who gave up
    can only be told from them, so ``metadata`` keeps it as ``surrendered``.
    """
    rounds = (match.get("rounds") if isinstance(match, dict) else None) or []
    kept = [r for r in rounds if str(r.get("end_type") or "").lower() != SURRENDERED]
    if len(kept) == len(rounds):
        return match
    winner = next(r.get("winning_team") for r in rounds if r not in kept)
    return {**match, "rounds": kept, "metadata": {
        **(match.get("metadata") or {}), "rounds_played": len(kept),
        "surrendered": {"red": "blue", "blue": "red"}.get(str(winner or "").lower())}}


def build(raw: Dict[str, Any], side_resolver=None) -> Optional[Dict[str, Any]]:
    """The compact replay of a full match, or None when it has no rounds.

    Players are referred to by index. A round whose kills are not all timed
    keeps its result but no events, because the order and the head count
    would be guesses.
    """
    try:
        whole = raw.get("data", raw)
        if isinstance(whole, list):
            whole, = whole          # exactly one match
        data = played_rounds(whole)
        n = normalize(data)
    except (ValueError, TypeError, AttributeError):
        return None
    if n["mode"] not in ROUND_MODES or not data.get("rounds"):
        return None
    apply_side_resolver(n, data, side_resolver)

    index = {puuid: i for i, puuid in enumerate(n["roster"])}
    team = {puuid: p["team"] for puuid, p in n["roster"].items()}
    players = []
    for puuid, p in n["roster"].items():
        agent = p["agent"]
        name = p["name"] if p["name"] != puuid else None
        players.append([puuid, agent.get("name") if isinstance(agent, dict) else agent,
                        p["team"], name])

    def spots(positions):
        return [[index[q], round(p["x"]), round(p["y"]),
                 round(p["view_radians"], 2) if _time(p.get("view_radians")) else None]
                for q, p in positions.items() if q in index]

    rounds, score = [], {"red": 0, "blue": 0}
    for r, raw_round in zip(n["rounds"], data["rounds"]):
        buys, hits, assists, damage = _details(raw_round, index, team)
        if r["winner"] in score:
            score[r["winner"]] += 1
        events, seen, planted = [], set(), None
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
            if e["kind"] == "plant":
                planted = e["t"]
            if killed:
                event["v"] = index[e["victim"]]
                # Henrik blames the victim for a death in the explosion.
                if (e["killer"] == e["victim"] and planted is not None
                        and e["t"] >= planted + SPIKE_MS):
                    event["w"] = SPIKE
                elif e.get("weapon"):
                    event["w"] = e["weapon"]
                if (e["killer"], e["victim"]) in hits:
                    event["h"] = hits[e["killer"], e["victim"]]
                if assists.get((e["victim"], e["t"])):
                    event["as"] = assists[e["victim"], e["t"]]
            events.append(event)
        rounds.append({"win": r["winner"], "atk": r["attacker"], "e": events,
                       "end": str(raw_round.get("end_type") or "").lower(), "buy": buys,
                       "timed": timed, "dmg": damage})

    metadata = n["metadata"]
    map_ref = metadata.get("map")
    everyone = data.get("players") or {}
    if isinstance(everyone, dict):
        everyone = everyone.get("all_players") or []
    totals = {p.get("puuid"): _totals(p) for p in everyone}
    return {
        "v": REPLAY_VERSION,
        "map": map_ref.get("name") if isinstance(map_ref, dict) else map_ref,
        "players": players,
        "totals": [totals.get(p[0]) for p in players],
        "score": score,
        "surrendered": metadata.get("surrendered"),
        "half": HALF.get(n["mode"]),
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
    good: Optional[bool]        # for the team the story is told from
    us: int
    them: int
    tags: Tuple[Tag, ...]
    helper: Optional[Tuple[int, int]]   # nearest living teammate of our victim, metres
    avenged: Optional[int]      # the teammate this kill traded
    fallen: frozenset           # everyone who is down, revives allowed for
    weapon: Optional[str] = None        # None for an ability, the spike or a fall
    headshot: bool = False      # the killer hit the victim's head at least once
    assists: Tuple[int, ...] = ()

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
    end: int                    # ms at which the round was decided
    ending: str                 # "Spike defused", or "" when unknown
    score: Tuple[int, int]      # us and them, going into the round
    buys: Optional[Tuple]       # [loadout value, credits left, weapon, armour] per player
    tally: Optional[Tuple]      # (kills, deaths, assists) per player before the round
    pistol: bool


def our_team(replay: Dict[str, Any], linked) -> str:
    """The team with the most linked players, else the winners."""
    teams = [team for puuid, _, team, _ in replay["players"] if puuid in linked]
    if teams:
        return max(sorted(set(teams)), key=teams.count)
    score = replay["score"]
    return max(sorted(score), key=score.get)


class Cast:
    """Names for one match as the squad sees it.

    Linked players go by the name the server knows them by, everyone else by
    their in-game name, or by their agent when that can't be shown.
    """

    def __init__(self, replay: Dict[str, Any], names: Dict[str, str], linked=None,
                 others: Optional[Dict[str, str]] = None) -> None:
        """``names`` are the linked players here; ``linked`` everyone whose team
        is ours, when that is more people than are here; ``others`` in-game
        names for the rest."""
        self.linked = {i: names[p[0]] for i, p in enumerate(replay["players"]) if p[0] in names}
        self.names = {**{i: others[p[0]] for i, p in enumerate(replay["players"])
                         if p[0] in (others or {})}, **self.linked}
        self.team = [p[2] for p in replay["players"]]
        self.agent = [p[1] or "Unknown" for p in replay["players"]]
        self.us = our_team(replay, names or linked or ())

    def ours(self, i: Optional[int]) -> bool:
        return i is not None and self.team[i] == self.us

    def short(self, i: int) -> str:
        """For under a portrait, where the side is already clear."""
        return self.names.get(i) or self.agent[i]

    def who(self, i: int, start: bool = False) -> str:
        """In a phrase, saying whose player it is. A teammate's own name needs
        nothing, but both teams can have the same agent. ``start`` when it opens
        a sentence."""
        side = "" if i in self.linked or (self.ours(i) and i in self.names) else (
            "our " if self.ours(i) else "enemy ")
        return (side.capitalize() if start else side) + self.short(i)


def on_map(x: float, y: float) -> bool:
    """Iso takes people to an arena far away from the map."""
    return max(abs(x), abs(y)) < OFF_MAP


def nearest_teammate(event: Dict[str, Any], victim: int, team: List[str]
                     ) -> Optional[Tuple[int, int]]:
    """The victim's closest living teammate at their death, in whole metres."""
    if "at" not in event or not on_map(*event["at"]):
        return None
    x, y = event["at"]
    gaps = [(math.hypot(px - x, py - y), i) for i, px, py, _ in event["p"]
            if i != victim and team[i] == team[victim] and on_map(px, py)]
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


def buy_type(story: Story, players) -> Tuple[int, str]:
    """A team's loadout value and what coverage would call it."""
    total = sum(story.buys[i][0] for i in players if story.buys[i])
    return total, "Pistol" if story.pistol else next(
        name for least, name in BUYS if total >= least)


def _tally(replay: Dict[str, Any], number: int) -> Optional[Tuple]:
    """Everyone's kills, deaths and assists before round ``number``, or None
    when an earlier round's kills are not all known."""
    team = [p[2] for p in replay["players"]]
    result = [[0, 0, 0] for _ in team]
    for rnd in replay["rounds"][:number - 1]:
        if not rnd["timed"]:
            return None
        for e in rnd["e"]:
            if e["k"] == "kill":
                add_kill(result, e["a"], e["v"], e.get("w"), e.get("as", ()), team)
    return tuple(map(tuple, result))


def add_kill(tally, killer, victim, weapon, assists, team) -> None:
    """Count one death as Riot's scoreboard does: the spike's explosion is not
    a death there, a fall is, and assists count even when the kill does not."""
    if weapon != SPIKE:
        tally[victim][1] += 1
    if killer is not None and team[killer] != team[victim]:
        tally[killer][0] += 1
    for i in assists:
        tally[i][2] += 1


def _decided_at(rnd: Dict[str, Any], planted, defused) -> int:
    """When the round was over: at the defuse, the detonation, time up, or
    with the last thing recorded."""
    last = rnd["e"][-1]["t"] if rnd["e"] else 0
    if defused is not None:
        return defused
    if rnd["end"] == "bomb detonated" and planted is not None:
        return planted + SPIKE_MS
    if rnd["end"] == "round timer expired":
        return ROUND_MS
    return last


def attackers(replay: Dict[str, Any], number: int) -> Optional[str]:
    """The team that attacked in round ``number``, or None when unknown.

    Only a plant proves it in overtime, which is why the document leaves the
    other rounds open. But overtime swaps sides every round, starting as the
    match did: all 114 overtime rounds with a plant in 405 saved matches agree,
    and so do the spawns people came from in the 70 without one.
    """
    attack = replay["rounds"][number - 1]["atk"]
    if attack not in ("red", "blue") and replay["half"] == 12 and number > 24:
        attack = replay["rounds"][0]["atk"]
        if number % 2 == 0:
            attack = {"red": "blue", "blue": "red"}.get(attack)
    return attack if attack in ("red", "blue") else None


def tell(replay: Dict[str, Any], number: int, cast: Cast) -> Story:
    """Round ``number`` (from 1) as ``cast.us`` lived it."""
    rnd = replay["rounds"][number - 1]
    events, team = rnd["e"], cast.team
    won = None if rnd["win"] not in ("red", "blue") else rnd["win"] == cast.us
    attack = attackers(replay, number)
    side = None if attack is None else "attack" if attack == cast.us else "defense"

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
    duel = None                 # beat at which it became a 1v1
    untraded = 0
    for i, e in enumerate(events):
        live = e["t"] <= end
        helper = None
        us = [p for p in standing[i] if cast.ours(p)]
        them = [p for p in standing[i] if not cast.ours(p)]
        counts.append((len(us), len(them)))
        if live and len(us) > 1:
            last_stand = None   # someone was revived, so it is no longer one player's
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
            if len(us) == 1 and them and (last_stand is None or last_stand[1] != us[0]):
                last_stand = (i, us[0], len(them))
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
            weight = {3: 64, 4: 74}.get(len(own), 98)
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
                weight = (84 if won else 88) + 2 * (peak - SWING_LEAD)
                tags[i].append(Tag("swing", f"{'Down' if won else 'Up'} {state}, "
                                            f"{'won' if won else 'lost'} the round",
                                   "good" if won else "bad", weight))
                if not won or counts[i][0] > 1:     # else the clutch already says so
                    headlines.append((weight, f"{'Won' if won else 'Lost'} from {state}"))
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
            good=((not cast.ours(e["v"])) if e["k"] == "kill"
                  else cast.ours(e["a"]) if e["a"] is not None else None),
            us=counts[i][0], them=counts[i][1], tags=ordered, helper=helpers[i],
            avenged=events[trade[i]]["v"] if trade[i] is not None else None,
            fallen=frozenset(range(len(team))) - frozenset(standing[i]),
            weapon=e.get("w"), headshot=bool(e.get("h") and e["h"][0]),
            assists=tuple(e.get("as", ()))))
    before = [r["win"] for r in replay["rounds"][:number - 1]]
    return Story(
        number, won, side, tuple(beats), tuple(text for _, text in headlines),
        headlines[0][0], _decided_at(rnd, planted, defused),
        ENDINGS.get(rnd["end"], ""),
        (before.count(cast.us), sum(w in ("red", "blue") and w != cast.us for w in before)),
        tuple(rnd["buy"]) if rnd["buy"] else None, _tally(replay, number),
        replay["half"] is not None and number - 1 in (0, replay["half"]))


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


def stories(replay: Dict[str, Any], cast: Cast) -> List[Story]:
    return [tell(replay, n, cast) for n in range(1, len(replay["rounds"]) + 1)]


def key_rounds(told: List[Story], limit: int = 3) -> List[Story]:
    """The rounds that stand out most, later ones first among equals, in
    playing order."""
    ranked = sorted((s for s in told if s.beats), key=lambda s: (-s.weight, -s.number))
    return sorted(ranked[:limit], key=lambda s: s.number)


def recap_rounds(told: List[Story]) -> List[Story]:
    """What to show with a match recap: the best round we won, then the most
    telling one we lost. Either is left out when nothing much happened in it,
    but a match always gets one if any of its rounds can be shown."""
    picked = []
    for won in (True, False):
        rounds = [s for s in told if s.won is won and s.beats and s.weight >= RECAP_WEIGHT]
        if rounds:
            picked.append(max(rounds, key=lambda s: (s.weight, s.number)))
    return picked or key_rounds(told, 1)


def clock(ms: float) -> str:
    """Minutes and seconds into the round, or "-0:03" while people still buy."""
    seconds = int(ms // 1000)
    return "-" * (seconds < 0) + "%d:%02d" % divmod(abs(seconds), 60)

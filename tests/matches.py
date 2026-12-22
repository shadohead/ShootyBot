"""Made-up matches with a scoreboard, for the match card and page tests."""

from collections import Counter

from PIL import Image

from tests.replays import PLAYERS, FakeAssets, raw_match


class FakeArt(FakeAssets):
    """The plain icons, plus one colour for every map and agent."""

    def map_splash(self, name):
        return Image.new("RGBA", (1080, 608), (40, 90, 60, 255))

    def agent_portrait(self, name):
        portrait = Image.new("RGBA", (400, 900), (0, 0, 0, 0))
        portrait.paste((200, 60, 200, 255), (100, 50, 300, 900))
        return portrait


def scored(raw):
    """Give a made-up match the final scoreboard Henrik would have sent with it."""
    kills, deaths, assists = Counter(), Counter(), Counter()
    for rnd in raw["rounds"]:
        for stats in rnd["player_stats"]:
            for k in stats["kill_events"]:
                deaths[k["victim_puuid"]] += 1
                kills[k["killer_puuid"]] += k["killer_puuid"] != k["victim_puuid"]
                assists.update(a["assistant_puuid"] for a in k["assistants"])
    for p in raw["players"]["all_players"]:
        who, n = p["puuid"], kills[p["puuid"]]
        p.update(stats={"kills": n, "deaths": deaths[who], "assists": assists[who],
                        "score": 250 * n, "headshots": n, "bodyshots": 2 * n, "legshots": 0},
                 damage_made=200 * n, damage_received=200 * deaths[who],
                 currenttier_patched="Gold 1",
                 economy={"spent": {"overall": 3000 * len(raw["rounds"])}},
                 ability_casts={"c_cast": 5, "q_cast": 5, "e_cast": 5, "x_cast": 1})
    teams = Counter(r["winning_team"].lower() for r in raw["rounds"]
                    if r["end_type"] != "Surrendered")
    raw["teams"] = {team: {"rounds_won": teams[team], "rounds_lost": teams[other],
                           "has_won": teams[team] > teams[other]}
                    for team, other in (("red", "blue"), ("blue", "red"))}
    raw["metadata"]["game_length"] = 100 * len(raw["rounds"])
    return raw


def wipe(team, first=0, start=10):
    """The events of a round in which ``team`` loses everyone. Enemy number
    ``first`` gets the first kill, then they take turns."""
    foe, n = "red" if team == "blue" else "blue", first
    return [(start + 5 * k, f"{foe}{(n + k) % 5}", f"{team}{k}") for k in range(5)]


def game(results, **options):
    """A match by who wins each round, "r" or "b", always by killing everyone."""
    return scored(raw_match(*(
        ("red", *wipe("blue", n % 5)) if won == "r" else
        ("blue", *wipe("red", n % 5)) for n, won in enumerate(results)), **options))


def surrendered(raw, rounds, winner):
    """``raw`` with ``rounds`` more nobody played, as Henrik fills them up."""
    raw["rounds"] += [{"winning_team": winner.title(), "end_type": "Surrendered",
                       "bomb_planted": False, "bomb_defused": False, "plant_events": {},
                       "defuse_events": {}, "player_stats": [
                           {"player_puuid": p, "player_team": p[:-1].title(), "kill_events": [],
                            "damage_events": [], "economy": {}} for p in PLAYERS]}
                      for _ in range(rounds)]
    raw["metadata"]["rounds_played"] = len(raw["rounds"])
    raw["teams"][winner]["has_won"] = True
    raw["teams"]["blue" if winner == "red" else "red"]["has_won"] = False
    return raw

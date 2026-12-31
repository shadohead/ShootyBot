"""Every accolade there is: what it counts, what it is called, and when it is worth telling.

``award_player`` and ``award_squad`` do the counting, and ``match_awards`` chooses.
To add one, add a ``Rule`` here and measure its ``usual`` and ``great`` over real
matches, so that it doesn't turn up every time. Its key is also its icon's, so a
key stays when a title changes.
"""

from typing import Any, Callable, FrozenSet, NamedTuple, Optional, Tuple

import award_player as player
import award_squad as squad
from award_player import Found
from records import RECORD_KEYS

PER = 20                        # counts are compared as if every match had this many rounds


class Rule(NamedTuple):
    """``find`` gives the number of a player or a squad and the words for it, or None.

    ``usual`` and ``great`` are what the best of a squad typically has: the middle
    and the top tenth of 240 real squads, per ``PER`` rounds if ``rate``. Under
    ``least`` a number isn't worth a mention however short the match, and beyond
    ``most`` times as far above usual as great is, it stops counting for more, so
    that one odd number can't push out everything else.

    ``totals`` rules read the final scoreboard, so they work without the times of
    the kills. A ``rare`` one is worth telling of whoever did it, not only of who
    did it most. One to ``tease`` with takes at least a usual number, which is the
    top quarter there, and never comes first. ``{agent}`` in a title is theirs.
    """
    key: str
    mark: str                   # an emoji for a recap without a picture
    title: str
    find: Callable[[Any], Optional[Found]]
    usual: float
    great: float
    least: float
    rate: bool = True
    totals: bool = False
    most: float = 2
    rare: bool = False
    tease: bool = False

    def strength(self, value: float, rounds: int) -> float:
        """0 for a usual number, 1 for a great one."""
        x = value * PER / rounds if self.rate else value
        return min((x - self.usual) / (self.great - self.usual), self.most)


def _event(key: str, mark: str, title: str, find, worth: float, least: float = 1, **more) -> Rule:
    """Something that few squads have at all. Having it once is ``worth`` as much as
    any other number that is as rare: 1 for one squad in ten, .7 for one in five,
    1.3 for one in twenty and 1.8 for one in a hundred."""
    return Rule(key, mark, title, find, 1 - worth, 2 - worth, least, rate=False,
                **{"rare": True, **more})


def _tease(*rule, **more) -> Rule:
    return Rule(*rule, tease=True, **more)


def _gun(key: str, title: str, usual: float, great: float, *names: str) -> Rule:
    return Rule(f"gun:{key}", "🔫", title, player.with_gun(*names), usual, great, 3)


# Guns with a title of their own. Rifles are left out: everyone gets rifle kills.
GUN_RULES: Tuple[Rule, ...] = (
    _gun("Op diff", "Op diff", 0.8, 3.2, "Operator"),
    _gun("New sheriff in town", "New sheriff in town", 1.4, 3.3, "Sheriff"),
    _gun("Judge and jury", "Judge and jury", 0, 2, "Judge"),
    _gun("Bullet hose", "Bullet hose", 0, 1.7, "Odin", "Ares"),
    _gun("Marshal law", "Marshal law", 0, 1.2, "Marshal"),
    _gun("Wanted outlaw", "Wanted outlaw", 0, 2.2, "Outlaw"),
    _gun("One-tap club", "One-tap club", 0, 2.5, "Guardian"),
    _gun("Run and gun", "Run and gun", 1.7, 3.6, "Spectre"),
    _gun("Killer bee", "Killer bee", 2.7, 6, "Stinger"),
    _gun("Bulldog believer", "Bulldog believer", 1, 3, "Bulldog"),
    _gun("Buckeroo", "Buckeroo", 0, 1.3, "Bucky"),
    _gun("Prison warden", "Prison warden", 0, 4.2, "Warden"),
)

TAKEN = Rule("taken", "🛡️", "Human shield", player.taken, 3330, 3800, 1500, totals=True)

RULES: Tuple[Rule, ...] = (
    # Rare enough to be told whenever they happen
    Rule("ace", "💯", "Ace", player.best_round, 2, 3, 5, rate=False, most=3, rare=True),
    _event("knife", "🔪", "Up close & personal", player.knife, 1.7),
    _event("ninja", "🥷", "Ninja", player.ninja, .6),
    Rule("clutch", "🧊", "Clutch gene", player.clutch, 2, 3, 2, rate=False, rare=True),
    Rule("play", "🎬", "Play of the match", player.play, 80, 105, 50, rate=False),
    Rule("army", "⚡", "One-person army", player.best_round, 4, 5, 4, rate=False, rare=True),
    _event("one_bullet", "🎯", "Buy one, get one", player.one_bullet, 1.1),
    _event("denied", "🚫", "Denied", player.denied, .9),
    _event("arena", "🥊", "Step outside", player.arena, 1),
    _event("ace_thief", "🦝", "Ace thief", player.ace_thief, .9),
    _event("haunting", "👻", "Haunting", player.haunting, .9),
    _event("kneecaps", "🩹", "Kneecaps", player.kneecaps, 1),
    # Fights
    Rule("first_kills", "🚪", "Door kicker", player.first_kills, 3.6, 5.9, 3),
    Rule("trades", "🤝", "Bodyguard", player.trades, 3.8, 5.6, 3),
    Rule("last_alive", "🎮", "Final boss", player.last_alive, 4.3, 6.7, 4),
    Rule("multikills", "🍿", "Highlight reel", player.multikills, 2.4, 4, 2),
    Rule("streak", "🔥", "On fire", player.streak, 5, 8, 5, rate=False),
    Rule("victim", "🏠", "Rent free", player.victim, 6.7, 8.2, 5),
    Rule("giant", "🪓", "Giant slayer", player.giant, 5, 6.7, 4),
    Rule("damage", "💥", "Wrecking ball", player.damage, 188, 243, 150, rate=False, totals=True),
    Rule("robin_hood", "🏹", "Robin Hood", player.robin_hood, 4, 6.2, 3),
    Rule("far", "🦅", "Eagle eye", player.far, 45, 53.5, 40, rate=False),
    Rule("kobe", "🏀", "Kobe!", player.kobe, 17, 39, 30, rate=False),
    Rule("early", "⏰", "Early bird", player.early, 6.2, 7.8, 5, rate=False),
    Rule("blink", "👀", "Blink & you miss it", player.blink, 4.2, 8.2, 7, rate=False),
    Rule("real_agent", "✅", "The real {agent}", player.real_agent, 0, 12, 6,
         rate=False, totals=True),
    Rule("complicated", "🥨", "It's complicated", player.complicated, 4, 5.5, 5, rate=False),
    _event("evil_twin", "👯", "Evil twin", player.evil_twin, 1, totals=True),
    Rule("cheat_code", "🕹️", "Cheat code", player.cheat_code, 6, 15, 10, rate=False, totals=True),
    Rule("chaos", "🌀", "Agent of chaos", player.chaos, 34, 40, 36, totals=True),
    Rule("headhunter", "🤠", "Headhunter", player.headhunter, 29, 40, 34, rate=False, totals=True),
    Rule("tenderizer", "🔨", "Meat tenderizer", player.tenderizer, 222, 268, 245, rate=False,
         totals=True),
    # When it mattered
    Rule("one_v_one", "⚔️", "1v1 me, bro", player.one_v_one, 1, 2, 2, rate=False),
    Rule("overtime", "⏱️", "Overtime hero", player.overtime, 0, 3.5, 4, rate=False),
    Rule("second_wind", "🌬️", "Second wind", player.second_wind, 2, 7, 4, rate=False),
    Rule("pistols", "🔫", "Pistol pro", player.pistols, 3, 5, 3, rate=False),
    Rule("post_plant", "💣", "Post-plant pro", player.post_plant, 7.6, 12.2, 5),
    Rule("attack", "🏰", "Siege engine", lambda p: p.side(True), 11, 16, 8),
    Rule("defense", "🧱", "Brick wall", lambda p: p.side(False), 11.3, 16, 8),
    Rule("last_second", "🔌", "Red wire, blue wire", player.last_second, 0, 7, 5, rate=False),
    Rule("procrastinator", "🐌", "Procrastinator", player.procrastinator, 0, 5.8, 5, rate=False),
    # For the team
    Rule("wingman", "🪽", "Wingman", player.wingman, 4.6, 7, 3),
    Rule("clingy", "🐨", "Clingy", player.clingy, 19.4, 27.4, 25, rate=False),
    Rule("yoink", "🪝", "Yoink", player.yoink, 2, 3.3, 3),
    Rule("plants", "📦", "Delivery driver", player.plants, 3.7, 6.2, 3),
    Rule("defuses", "✂️", "Bomb squad", player.defuses, 1, 2, 2),
    Rule("casts", "🧰", "Utility belt", lambda p: p.total("casts", "used {} abilities"), 61, 79, 30,
         totals=True),
    TAKEN,
    Rule("reliable", "⚙️", "Old reliable", player.reliable, 80, 91, 86, rate=False),
    Rule("double_double", "⛹️", "Double-double", player.double_double, 9, 13, 10, rate=False,
         totals=True),
    Rule("point_guard", "🙌", "Point guard", player.point_guard, -2, 3, 2, rate=False, totals=True),
    Rule("full_service", "🛎️", "Full service", player.full_service, 1, 2, 2, rate=False),
    Rule("survived", "🐈", "Nine lives", player.survived, 7.1, 10.8, 4),
    # How they did it
    Rule("sidearm", "🧨", "Pocket rocket", player.sidearm, 4.3, 7.1, 3),
    Rule("ability", "🔮", "Power user", player.ability, 1.2, 3.8, 2),
    Rule("unarmoured", "🩲", "Naked and unafraid", player.unarmoured, 1, 3, 3),
    Rule("commitment", "💍", "Commitment issues", player.commitment, 6, 7.5, 7, rate=False),
    Rule("soulmates", "💞", "Soulmates", player.soulmates, 70.6, 86.4, 80, rate=False),
    Rule("lease", "🔑", "Signed a lease", player.lease, 2.9, 4, 4),
    Rule("retirement", "🐷", "Retirement fund", player.retirement, 6850, 8750, 8000, rate=False),
    Rule("bargain", "🎟️", "Coupon clipper", player.bargain, 2500, 3240, 2800, rate=False,
         totals=True),
    Rule("balanced", "⚖️", "Perfectly balanced", player.balanced, 0, 15, 13, rate=False,
         totals=True, rare=True),
    Rule("thrift", "🏷️", "Thrift shop", player.thrift, 2, 4.2, 3),
    *GUN_RULES,
    # All in good fun, so only when it is a lot
    _tease("first_deaths", "🪦", "Crash test dummy", player.first_deaths, 4.5, 5.4, 4),
    _tease("priciest", "💸", "Generous donation", player.priciest, 6650, 6900, 6500, rate=False),
    _tease("legs", "🦵", "Ankle biter", lambda p: p.total("legshots", "{} leg shots"), 13.3, 17, 10,
           totals=True),
    _tease("temu", "🛒", "Temu {agent}", player.temu, 5, 11, 10, rate=False, totals=True),
    _tease("trust_fund", "🤑", "Trust fund kid", player.trust_fund, 6700, 8735, 7000, rate=False,
           totals=True),
    _tease("chef", "👨‍🍳", "Personal chef", player.chef, 7.6, 8.8, 7),
    _tease("left_on_read", "💬", "Left on read", player.left_on_read, 5, 6.3, 5),
    _tease("bystander", "🧍", "Innocent bystander", player.bystander, 6.4, 7.8, 5),
    _event("beeping", "🎧", "Didn't hear it beep", player.beeping, .5, tease=True),
    _tease("left_chat", "📵", "Left the group chat", player.left_chat, 67, 78, 60, rate=False),
    _tease("passenger", "👸", "Passenger princess", player.passenger, 6.4, 9.2, 6, rate=False,
           totals=True),
    _tease("refund", "🧾", "I want a refund", player.refund, 8.7, 9.6, 8),
    _tease("allergic", "🤧", "Allergic to heads", player.allergic, 94, 96.6, 94, rate=False, totals=True),
    _tease("empty_calories", "🍩", "Empty calories", player.empty_calories, 62.5, 72.7, 60, rate=False),
    _tease("vegan", "🥦", "Went vegan", player.vegan, 7, 9, 7, rate=False),
    _tease("peaked", "🎓", "Peaked in college", player.peaked, 8, 11, 8, rate=False),
    _tease("groundhog", "🐹", "Groundhog day", player.groundhog, 3, 4, 4, rate=False),
    _tease("back_pain", "🎒", "Back pain", player.back_pain, 20, 24, 20, rate=False, totals=True),
    _tease("peek", "🔭", "Just one more peek", player.peek, 1.1, 1.9, 2),
    _event("hr", "📧", "HR wants a word", player.hr, 1.8, tease=True),
    _tease("one_shot", "🤥", "He's 1 shot, I swear", player.one_shot, 2.4, 2.7, 3),
    _tease("pacifist", "🕊️", "Pacifist", player.pacifist, 9.2, 10.5, 8),
)

# True of a player by themselves, for whoever led nothing worth telling. They only
# win against each other, in this order: key, title, what is counted, and the least.
PERSONAL: Tuple[Tuple[str, str, Callable[[player.Player], Found], float], ...] = (
    ("hat_trick", "Hat-trick", player.best_round, 3),
    ("helper", "Team player", player.assists, 1),
    ("steady", "Still standing", player.survived, 1),
)
# What there is to say of anybody at all, and of more than one if need be.
ANYBODY = Rule("support", "🏅", "Moral support", player.vibes, 0, 1, 0, totals=True), TAKEN

# Rules that say much the same thing about a player, who gets one of them.
ALIKE = (("ace", "army", "multikills", "hat_trick", "blink"),
         ("victim", "giant", "complicated", "chef"), ("attack", "defense"),
         ("clutch", "last_alive", "one_v_one"), ("survived", "steady"), ("far", "kobe"),
         ("kneecaps", "legs"),
         ("soulmates", *(rule.key for rule in GUN_RULES)),
         ("cheat_code", "chaos", "balanced"), ("double_double", "point_guard", "helper"),
         ("full_service", "plants", "defuses"), ("trust_fund", "refund", "priciest"),
         ("evil_twin", "real_agent", "temu"), ("record:heads", "headhunter"),
         ("record:deaths", "chaos"), ("record:assists", "double_double", "point_guard"),
         ("record:deaths", "first_deaths"), ("record:legs", "legs"), ("record:assists", "helper"),
         ("team:record_rounds", "team:run"), ("team:record_losses", "team:nap"),
         # What the play of the match was is often told by one of these as well.
         *(("play", key) for key in ("clutch", "ace", "army", "hat_trick", "ninja")))


def alike(one: str, other: str) -> bool:
    return one == other or any({one, other} <= {*keys} for keys in ALIKE)


# What a whole squad did together: one round, one run, or the match as a joke. How
# many trades and opening duels there were in all is on the match page.
SQUAD_RULES: Tuple[Rule, ...] = (
    Rule("team:heist", "💰", "Heist", squad.heist, 7750, 13500, 5000, rate=False, totals=True),
    Rule("team:run", "🎳", "On a roll", squad.run, 4, 7, 3, rate=False, totals=True),
    Rule("team:untouched", "✨", "Untouchable", squad.untouched, .7, 1.9, 2),
    Rule("team:first", "🩸", "First blood pays", squad.first_blood, 4, 8, 3, rate=False),
    Rule("team:odds", "🎲", "Against the odds", squad.odds, 2, 3.2, 2, rate=False),
    Rule("team:traded", "🤝", "Got your back", squad.traded, 2, 3.2, 2, rate=False),
    _event("team:sweep", "🔫", "Pistol sweep", squad.sweep, .6, totals=True),
    Rule("team:strike", "🌪️", "Strike!", squad.strike, 3.7, 11.7, 8, rate=False),
    Rule("team:project", "📚", "Group project", squad.project, 28.6, 35.6, 30, rate=False,
         totals=True),
    _event("team:doubt", "🧘", "Never in doubt", squad.doubt, 1.3, totals=True),
    _event("team:bedtime", "🌙", "Past our bedtime", squad.bedtime, 1.3, totals=True),
    _tease("team:robbed", "😱", "Robbed", squad.robbed, 11750, 14150, 9000, rate=False, totals=True),
    _event("team:no_pistols", "😬", "Pistol problems", squad.no_pistols, .6, totals=True, tease=True),
    _tease("team:reported", "🚨", "Reported", squad.reported, 26, 30, 25, rate=False, totals=True),
    _tease("team:polite", "🫖", "Too polite", squad.polite, 2, 3, 3, rate=False),
    _tease("team:dominoes", "🀄", "Dominoes", squad.dominoes, 10.1, 12.3, 10, rate=False),
    _tease("team:nap", "😴", "Group nap", squad.nap, 6, 8, 6, rate=False, totals=True),
)
# What there is to say of any squad at all.
ANY_SQUAD = Rule("team:effort", "💪", "Team effort", squad.effort, 0, 1, 0, totals=True)

# The key of everything that can ever be given out. Each needs a drawing in award_icons.
ALL_AWARD_KEYS: FrozenSet[str] = RECORD_KEYS.union(
    (rule.key for rule in (*RULES, *ANYBODY, *SQUAD_RULES, ANY_SQUAD)), (key for key, *_ in PERSONAL))

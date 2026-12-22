"""The private coaching cards: a review of one game, and the goal being worked on.

Both answer only to the player who asked, whoever's recap the button was under,
so their controls never name anyone: a press is always about whoever pressed.
The one thing that reaches the channel is a goal that was reached, when its
owner shares it.

They follow the other cards' rules: Components V2 layouts whose whole state
lives in the controls' custom ids. A goal's progress is worked out from the
match rows each time someone looks, so it doesn't matter how the games arrived.
The verdict is stored by whichever look comes first after the last game.
"""

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from typing import Awaitable, Callable, Dict, Iterable, List, NamedTuple, Optional, Tuple

import discord

import chart_runtime
import coach
import coach_chart
import coach_moments
import coach_store
import replay_video
import trends
from database import database_manager
from insight_view import _plural
from replay_assets import assets
from replay_view import ReplayState, _card, _plain, build_replay_message
from round_replay import clock
from trend_view import (PlayerData, TrendState, _real_puuids, _timezone, build_trend_message,
                        load_player_data, missing_history_text, show)
from utils import log_error
from valorant_client import valorant_client

logger = logging.getLogger(__name__)

PICTURE = "coach.png"
RECENT_FORMS = 8
PAST_GOALS = 4
VERDICT_GAMES = 5               # later reviews that still show an ended goal
AWAY = timedelta(days=14)

ROLES = {'duelist': 'duelists', 'initiator': 'initiators', 'controller': 'controllers',
         'sentinel': 'sentinels'}

# What to try next game. A first draft by someone who doesn't play with you:
# change a line here when it isn't how you would put it.
CUES = {
    'hs': "Crosshair at head height around every corner.",
    'fdr': "Let utility or a teammate go first.",
    'mk2': "Move after every kill.",
    'adr': "Be in the first or second fight of the round.",
    'apr': "Use your utility for someone else's fight.",
}

VERDICTS = {
    'improved': ("Improved", 'good', '✅'),
    'better': ("Looking better", 'good', '↗️'),
    'flat': ("No clear change", 'plain', '➖'),
    'slipped': ("Down for now", 'bad', '↘️'),
}

Built = Tuple[discord.ui.LayoutView, List[discord.File]]


# ---------------------------------------------------------------------------
# Words
# ---------------------------------------------------------------------------

def _lower(label: str) -> str:
    """A stat's name inside a sentence. ADR stays ADR."""
    return label if label[:2].isupper() else label[0].lower() + label[1:]


def _short(key: str, number: float) -> str:
    """A number for a range, where decimals would only be noise."""
    stat = coach.stat(key)
    return trends.format_value(stat._replace(decimals=0) if stat.unit == '%' else stat, number)


def praise(key: str, saved: float, games: int) -> str:
    """What a better stat came to over a block of games, in things that happened."""
    if key == 'adr':
        return f"about {round(saved / games):,} more damage a game"
    noun = {'hs': "headshot", 'fdr': "first death", 'mk2': "multikill round",
            'apr': "assist"}[key]
    word = 'fewer' if key == 'fdr' else 'more'
    return f"about {round(saved)} {word} {noun}{'' if round(saved) == 1 else 's'} in {games} games"


def _verdict_text(saved: coach_store.SavedGoal, shift: Optional[str]) -> str:
    key, games = saved.goal.stat, saved.goal.block_games
    before = coach.text(key, saved.goal.baseline.value)
    now, label = coach.text(key, saved.result), _lower(coach.stat(key).label)
    more = games < coach.EXTENDED_GAMES
    if saved.status == 'improved':
        words = (f"**You did it.** That's {praise(key, saved.saved, games)}, and luck alone "
                 f"rarely gets that far.")
    elif saved.status == 'better':
        words = (f"**Leaning the right way.** {now} against {before} before, but luck can "
                 "still do that." + (" Twenty more games would tell more." if more else ""))
    elif saved.status == 'slipped':
        words = (f"**It went the other way this time.** {now} against {before} before. "
                 "That happens while you change how you play"
                 + (", so give it longer or try something else." if more else "."))
    else:
        words = (f"**About the same {label} as before**: {now} against {before}. "
                 + ("Real change often takes more than twenty." if more else
                    "Forty games is real work, so try coming at it from another side."))
    if shift:
        words += f"\n-# Part of it goes with playing more {ROLES.get(shift, shift)} than before."
    return words


def _where(key: str, role: Optional[str]) -> str:
    """Which games a usual range is about."""
    return ((f" on {ROLES.get(role, role)}" if role else "")
            + (" at this score" if key in coach.SCORELINE else ""))


# ---------------------------------------------------------------------------
# Loading
# ---------------------------------------------------------------------------

class Player(NamedTuple):
    id: int
    data: PlayerData
    games: List[dict]           # full-length competitive, oldest first


async def _load(user_id: int, guild, client) -> Player:
    data = await load_player_data(user_id, guild, client)

    def rows():
        return coach_store.with_doubles(database_manager, data.rows)
    data = data._replace(rows=await asyncio.to_thread(rows))
    return Player(user_id, data, coach.ranked_games(data.rows))


def _standing_goal(player: Player, now: datetime
                   ) -> Optional[Tuple[coach_store.SavedGoal, coach.Progress]]:
    """The player's goal and its block, after storing a verdict that is due.

    Nothing is final while the match history couldn't be refreshed: an earlier
    game may still be missing. Blocking."""
    saved = coach_store.latest(database_manager, player.id)
    if saved is None:
        return None
    block = coach.progress(saved.goal, player.games, now)
    if saved.status == coach_store.ACTIVE and block.verdict and not player.data.sync_failed:
        coach_store.close(database_manager, saved, block.verdict, block.value, block.saved)
        saved = coach_store.latest(database_manager, player.id)
    return saved, block


def _fetch_analysis(rows: Iterable[dict]) -> None:
    """Ask for the round analysis of games the player is looking at."""
    waiting = [r for r in rows if trends.needs_analysis(r)]
    if waiting:
        valorant_client.schedule_rich_backfill(waiting)


def _to_come(player: Player) -> int:
    """Past games the background job will still analyse."""
    ask = getattr(database_manager, 'get_analysis_progress', None)
    return ask(player.data.puuids).waiting if ask else 0


def _notice(words: str, *controls) -> Built:
    items = [discord.ui.TextDisplay(words)]
    if controls:
        items.append(discord.ui.ActionRow(*controls))
    return _card(*items), []


async def _picture(items: list, alt: str, draw: Callable, *spec) -> List[discord.File]:
    """Put a picture on the card, or its words when it can't be drawn."""
    try:
        png = await chart_runtime.render_cached(('coach', draw.__name__, spec), draw, *spec)
    except Exception as e:
        log_error("drawing a coaching picture", e)
        png = None
    if png is None:
        items.append(discord.ui.TextDisplay(alt))
        return []
    items.append(discord.ui.MediaGallery(
        discord.MediaGalleryItem(f"attachment://{PICTURE}", description=alt[:1024])))
    return [discord.File(png, filename=PICTURE)]


# ---------------------------------------------------------------------------
# The review of one game
# ---------------------------------------------------------------------------

def _form(player: Player, game: dict, before: List[dict], score: Optional[int]
          ) -> coach_chart.Form:
    behind = len(coach.analysed(before)[-coach.BASELINE_GAMES:])
    recent = coach.recent_form(before + [game], RECENT_FORMS)
    marks = tuple((s, {1: 'W', 0: 'L'}.get(r.get('won'), 'D')) for r, s in recent)
    if score is not None:
        return coach_chart.Form(str(score), f"Better than {score}% of your last {behind} games",
                                marks, len(marks) - 1)
    if behind >= coach.MIN_FORM_GAMES:
        return coach_chart.Form("-", "This game's rounds aren't analysed yet", marks)
    to_go = coach.MIN_FORM_GAMES - behind
    caption = f"{_plural(to_go, 'more analysed game')} to your Form score"
    if _to_come(player) >= to_go:
        caption = "Your Form score starts once older games are analysed"
    return coach_chart.Form(None, caption, (), None, behind, coach.MIN_FORM_GAMES)


def _track(c: coach.Comparison, tag: str, tone: str) -> coach_chart.Track:
    return coach_chart.Track(
        tag, tone, coach.stat(c.stat).label, c.value, c.usual, c.low, c.high,
        coach.text(c.stat, c.value),
        f"Usually {_short(c.stat, c.low)} to {_short(c.stat, c.high)}"
        + _where(c.stat, c.role))


def _strip(player: Player, game: dict, saved: coach_store.SavedGoal,
           block: coach.Progress) -> Optional[coach_chart.GoalStrip]:
    """The goal as a row of boxes, for as long as it says something new."""
    key, base = saved.goal.stat, saved.goal.baseline.value
    values = [coach.value(key, [r]) for r in block.games]
    marks = tuple(v != base and (v > base) == coach.stat(key).higher_is_better for v in values)
    current = next((i for i, r in enumerate(block.games) if r is game), None)
    heading, tone = "YOUR GOAL", 'plain'
    target = f"goal {coach.text(key, coach.bars(saved.goal).improved)}"
    if saved.status != coach_store.ACTIVE:
        after = [r for r in player.games
                 if block.games and coach.started(r) > coach.started(block.games[-1])]
        if len(after) > VERDICT_GAMES:
            return None
        name, tone, _ = VERDICTS[saved.status]
        heading = name.upper()
        note = f"From {coach.text(key, base)} to {coach.text(key, saved.result)}, {target}"
    elif not block.games:
        note = f"Starts with your next ranked game, {target}"
    else:
        note = f"So far {coach.text(key, block.value)}, {target}"
        if current is not None:
            note = f"This game {coach.text(key, values[current])}, s{note[1:]}"
    if block.waiting:
        note += f", {len(block.waiting)} being analysed"
    return coach_chart.GoalStrip(coach.stat(key).label, heading, tone, marks, current,
                                 saved.goal.block_games, note)


def _headline(score: Optional[int], won, strength, focus, compared: bool) -> str:
    if score is not None and won is not None:
        if score >= 60 and not won:
            return "**You played well in a loss.**"
        if score >= 90:
            return "**One of your best games lately.**"
        if score <= 40 and won:
            return "**Not your best game, and you still won.**"
        if score <= 15:
            return "**A rough one. Everybody has them.**"
    if compared and not strength and not focus:
        return "**A normal game for you.** Nothing was far from your usual."
    return ""


def _score(game: dict, replay: Optional[dict]) -> str:
    """"lost 11-13", from the row alone when there is no replay."""
    word = {1: 'won', 0: 'lost'}.get(game.get('won'), 'drew')
    team = next((p[2] for p in (replay or {}).get('players', ()) if p[0] == game['puuid']), None)
    if team in (replay or {}).get('score', {}):
        ours = replay['score'][team]
        return f"{word} {ours}-{sum(replay['score'].values()) - ours}"
    if game.get('mode') == coach.MODE and (game.get('rounds_played') or 0) >= coach.MIN_ROUNDS:
        ours = round(coach.rounds_won(game) * game['rounds_played'])
        return f"{word} {ours}-{game['rounds_played'] - ours}"
    return word if game.get('won') is not None else ''


def _watch(match_id: str, moment: coach_moments.Moment) -> discord.ui.Section:
    result = {True: ', won', False: ', lost'}.get(moment.won, '')
    return discord.ui.Section(
        discord.ui.TextDisplay(
            f"{'🏅' if moment.good else '🔍'} **Round {moment.round}, {clock(moment.t)}**{result}\n"
            f"{moment.what}.\n-# {moment.ask}"),
        accessory=WatchButton(match_id, moment.round, moment.step))


class Judged(NamedTuple):
    """Everything the review says about a ranked game."""
    headline: str
    form: coach_chart.Form
    tracks: Tuple[coach_chart.Track, ...]
    strip: Optional[coach_chart.GoalStrip]
    has_goal: bool
    goal: Optional[str]         # the stat on the strip
    focus: Optional[str]
    startable: bool             # the focus could be the next goal


def _judge(player: Player, game: dict) -> Judged:
    """Blocking."""
    before = [r for r in player.games if coach.started(r) < coach.started(game)]
    strength, focus, every = coach.review(game, before, assets.agent_role)
    score = coach.form(game, before)
    headline = _headline(score, game.get('won'), strength, focus, bool(every))
    if not every:
        headline = (f"Comparisons start after {coach.MIN_USUAL_GAMES} ranked games. "
                    f"This was number {len(before) + 1}.")
    tracks = []
    if strength:
        tracks.append(_track(strength, "WENT WELL", 'good'))
    if focus:
        tracks.append(_track(focus, "WORK ON THIS", 'bad'))
    if not tracks:
        tracks = [_track(c, "", 'plain') for key in ('hs', 'adr', 'kd')
                  for c in every if c.stat == key]

    standing = _standing_goal(player, datetime.now(timezone.utc))
    strip = goal = None
    active = False
    if standing:
        saved, block = standing
        active = saved.status == coach_store.ACTIVE
        strip = _strip(player, game, saved, block)
        goal = saved.goal.stat if strip else None
        if saved.status == 'improved' and block.games and block.games[-1] is game:
            headline = ("🎉 **You reached your goal!** That's "
                        f"{praise(saved.goal.stat, saved.saved, saved.goal.block_games)}.")
    startable = bool(focus) and not active and focus.stat in {
        s.stat for s in coach.standings(player.games)}
    return Judged(headline, _form(player, game, before, score), tuple(tracks), strip,
                  bool(standing), goal, focus.stat if focus else None, startable)


def _review_alt(judged: Judged) -> str:
    form, strip = judged.form, judged.strip
    said = [f"Form {form.score}: {form.caption}" if form.score else form.caption]
    for track in judged.tracks:
        tag = f"{track.tag.capitalize()}: " if track.tag else ""
        said.append(f"{tag}{track.label} {track.shown}, {track.note[0].lower()}{track.note[1:]}")
    if strip:
        said.append(f"{strip.heading.capitalize()}, {strip.label}, "
                    f"{len(strip.marks)} of {strip.block} games: {strip.note}")
    return '. '.join(said) + '.'


async def build_review(match_id: str, user_id: int, guild: Optional[discord.Guild],
                       client: discord.Client) -> Built:
    """How ``match_id`` went for ``user_id``. The caller has already deferred."""
    player = await _load(user_id, guild, client)
    missing = missing_history_text(player.data)
    if missing:
        return _notice(missing)
    game = next((r for r in player.data.rows if r['match_id'] == match_id), None)
    if game is None:
        return _notice("**You weren't in this match**, so there's nothing to review.",
                       CoachButton('last'), CoachButton('open'))
    try:
        replay = await valorant_client.get_replay(match_id)
    except Exception as e:
        log_error("loading a replay to review", e)
        replay = None
    title = f"### {_plain(str(game.get('map') or 'Your game'))}"
    score = _score(game, replay)
    if score:
        title += f", {score}"

    items: list = []
    files: List[discord.File] = []
    controls = []
    ranked = any(r is game for r in player.games)
    if ranked:
        judged = await asyncio.to_thread(_judge, player, game)
        items.append(discord.ui.TextDisplay('\n'.join(filter(None, (title, judged.headline)))))
        files = await _picture(items, _review_alt(judged), coach_chart.render_review,
                               judged.form, judged.tracks, judged.strip)
        has_goal, goal, focus = judged.has_goal, judged.goal, judged.focus
        if judged.startable:
            controls.append(CoachButton(
                'work', focus, label=f"Work on {_lower(coach.stat(focus).label)}"))
        _fetch_analysis([game])
    else:
        mode = trends.normalize_mode(game.get('mode')) or 'other'
        items.append(discord.ui.TextDisplay(
            f"{title}\nReviews compare full-length competitive games, and this one was "
            + ("cut short." if mode == coach.MODE else f"{trends.mode_label(mode)}.")))
        saved = await asyncio.to_thread(coach_store.latest, database_manager, user_id)
        has_goal, goal, focus = bool(saved), saved.goal.stat if saved else None, None

    if replay:
        found = await asyncio.to_thread(coach_moments.moments, replay, player.data.puuids)
        chosen = coach_moments.choose(found, goal, focus)
        if chosen:
            items.append(discord.ui.Separator())
            items += [_watch(match_id, m) for m in chosen]
    if has_goal or not controls:
        controls.append(CoachButton('open', label="My goal" if has_goal else "Pick a goal"))
    if ranked:
        controls.append(CoachButton('trends', focus or goal or trends.DEFAULT_STAT))
    items.append(discord.ui.ActionRow(*controls))
    return _card(*items), files


# ---------------------------------------------------------------------------
# The goal
# ---------------------------------------------------------------------------

def _conditions(player: Player) -> Callable[[dict], Dict[str, Optional[str]]]:
    """What a game was played under, in words that follow a number."""
    company = coach_store.teammates(database_manager, player.id,
                                    player.games[-coach.CONDITION_GAMES * 2:])
    tz = _timezone()

    def of(row):
        role = assets.agent_role(row.get('agent'))
        friends = company.get(row['match_id'], 0)
        weekend = coach.started(row).astimezone(tz).weekday() >= 5
        return {'agent': row.get('agent') and f"on {row['agent']}",
                'role': role and f"on {ROLES.get(role, role)}",
                'map': row.get('map') and f"on {row['map']}",
                'squad': "with the squad" if friends else None,
                'stack': "in a full stack" if friends == 4 else None,
                'day': "at weekends" if weekend else None}
    return of


def _finding_text(player: Player, key: str) -> str:
    found = coach.finding(key, player.games, _conditions(player))
    if found is None:
        return ""
    return (f"🔎 **{coach.text(key, found.inside)} {_plain(found.name)}**, "
            f"{coach.text(key, found.outside)} otherwise "
            f"({found.inside_games} and {found.outside_games} games)")


def _practice_text(player: Player, goal: coach.Goal) -> str:
    """Team Deathmatch publishes hits too: practice, kept out of the verdict."""
    if goal.stat != 'hs':
        return ""
    rows = [r for r in player.data.rows if r.get('mode') == 'teamdeathmatch'
            and coach.started(r) and coach.started(r) > goal.started_at and coach.parts('hs', r)]
    if not rows:
        return ""
    return (f"🏋️ {coach.text('hs', coach.value('hs', rows))} in "
            f"{_plural(len(rows), 'Team Deathmatch', 'Team Deathmatches')} since you started")


def _goal_chart(saved: coach_store.SavedGoal, block: coach.Progress) -> coach_chart.GoalChart:
    goal, key = saved.goal, saved.goal.stat
    bar, base = coach.bars(goal), goal.baseline.value
    if saved.status == coach_store.ACTIVE:
        tag, tone = f"{len(block.games)} of {goal.block_games} games", 'plain'
        big, side = ((coach.text(key, block.value), "so far") if block.games else
                     (coach.text(key, base), "is where you start"))
    else:
        tag, tone, _ = VERDICTS[saved.status]
        big, side = f"{coach.text(key, base)} → {coach.text(key, saved.result)}", ""
    return coach_chart.GoalChart(
        coach.stat(key).label, tag, tone, big, side,
        tuple(coach.value(key, [r]) for r in block.games),
        tuple(coach.value(key, block.games[:i + 1]) for i in range(len(block.games))),
        base, bar.improved, bar.better, bar.slipped, f"usual {coach.text(key, base)}",
        coach.text(key, bar.improved), goal.block_games, coach.stat(key).higher_is_better)


def _goal_alt(chart: coach_chart.GoalChart) -> str:
    return (f"{chart.label}, {chart.tag}: {chart.big} {chart.side}".rstrip()
            + f". {chart.usual_text.capitalize()}, goal {chart.improved_text}.")


def _past_text(player: Player, shown: Optional[int]) -> str:
    past = [g for g in coach_store.finished(database_manager, player.id, PAST_GOALS + 1)
            if g.id != shown][:PAST_GOALS]
    if not past:
        return ""
    return "**Past goals**\n" + '\n'.join(
        f"{VERDICTS[g.status][2]} {coach.stat(g.goal.stat).label} "
        f"{coach.text(g.goal.stat, g.goal.baseline.value)} → {coach.text(g.goal.stat, g.result)}, "
        f"{_lower(VERDICTS[g.status][0])}" for g in past)


async def build_goal(user_id: int, guild: Optional[discord.Guild], client: discord.Client,
                     pick: bool = False, start: Optional[str] = None, ask: bool = False,
                     extend: Optional[int] = None, shared: bool = False) -> Built:
    """The player's goal, or the stats to pick one from when there is none or
    ``pick`` is set. ``start`` sets a new goal first, unless ``ask`` is set and
    that would end another one, and ``extend`` gives the goal with that id
    twenty more games."""
    player = await _load(user_id, guild, client)
    missing = missing_history_text(player.data)
    if missing:
        return _notice(missing)

    def settle():
        now = datetime.now(timezone.utc)
        standing = _standing_goal(player, now)
        current = (standing[0].goal.stat
                   if standing and standing[0].status == coach_store.ACTIVE else None)
        if start not in coach.GOALS or start == current:
            base = None             # setting the goal you have would throw its games away
        elif ask and current:
            return standing, True
        else:
            base = coach.baseline(start, player.games)
        if base and base.spread and base.games >= coach.MIN_GOAL_GAMES:
            coach_store.start(database_manager, user_id, coach.Goal(start, now, base))
            standing = _standing_goal(player, now)
        elif extend is not None and coach_store.extend(database_manager, user_id, extend):
            standing = _standing_goal(player, now)
        return standing, pick
    standing, pick = await asyncio.to_thread(settle)
    if pick or standing is None:
        return await _build_pick(player, standing)

    saved, block = standing
    active = saved.status == coach_store.ACTIVE
    key = saved.goal.stat
    chart = _goal_chart(saved, block)
    items: list = [discord.ui.TextDisplay("### 🎯 Your goal")]
    files = await _picture(items, _goal_alt(chart), coach_chart.render_goal, chart)

    def words():
        lines = []
        if active:
            lines.append(f"**Next game:** {CUES[key]}")
            lines.append(_practice_text(player, saved.goal))
        else:
            before = [r for r in player.games if coach.started(r) <= saved.goal.started_at]
            shift = (coach.role_shift(saved.goal, block.games, before, assets.agent_role)
                     if saved.status in ('improved', 'slipped') else None)
            lines.append(_verdict_text(saved, shift))
        lines.append(_finding_text(player, key))
        notes = []
        if active and block.waiting:
            notes.append(f"⏳ {_plural(len(block.waiting), 'more game')} being analysed")
        if active and block.verdict:
            notes.append("⚠️ The match history can't be reached, so the verdict waits until it can")
        last = coach.started(player.games[-1]) if player.games else None
        if active and last and datetime.now(timezone.utc) - last > AWAY:
            notes.append("No ranked games for a while. Your goal waits until you're back")
        lines += [f"-# {note}." for note in notes]
        return '\n'.join(filter(None, lines)), _past_text(player, saved.id)
    text, past = await asyncio.to_thread(words)
    items.append(discord.ui.TextDisplay(text))
    if past:
        items += [discord.ui.Separator(), discord.ui.TextDisplay(past)]
    if active:
        _fetch_analysis(block.waiting)
        controls = [CoachButton('pick', label="Change goal", emoji=None)]
    else:
        controls = []
        if saved.status == 'improved':
            controls.append(CoachButton('share', str(saved.id), disabled=shared,
                                        label="Shared" if shared else "Share it"))
        elif saved.goal.block_games < coach.EXTENDED_GAMES:
            controls.append(CoachButton('extend', str(saved.id)))
        controls.append(CoachButton('pick'))
    if player.games:
        controls.append(CoachButton('last'))
    controls.append(CoachButton('trends', key))
    items.append(discord.ui.ActionRow(*controls))
    return _card(*items), files


async def _build_pick(player: Player, standing) -> Built:
    """The stats a goal can be about, the ones below the player's usual first."""
    found = await asyncio.to_thread(coach.standings, player.games)
    active = standing[0] if standing and standing[0].status == coach_store.ACTIVE else None
    back = [CoachButton('home')] if standing else []
    if not found:
        have = len(player.games)
        return _notice(
            f"### 🎯 Pick a goal\nGoals start after {coach.MIN_GOAL_GAMES} ranked games, so "
            f"there's a usual to beat. You have {have}.", *back)
    rows = []
    for s in found:
        sway = s.usual.error(coach.BLOCK_GAMES * s.usual.bottom / s.usual.games)
        rows.append(coach_chart.StandingRow(
            coach.stat(s.stat).label, coach.text(s.stat, s.recent),
            'plain' if abs(s.spreads) < 1 else 'good' if s.spreads > 0 else 'bad',
            s.recent, s.usual.value, s.usual.value - sway, s.usual.value + sway,
            f"usual {coach.text(s.stat, s.usual.value)}"))
    ready = {s.stat for s in found}
    for key in (k for k in coach.GOALS if k not in ready):
        have = sum(1 for r in player.games if coach.parts(key, r))
        rows.append(coach_chart.StandingRow(
            coach.stat(key).label, '', 'plain', None, 0, 0, 0,
            f"Can be a goal after {_plural(coach.MIN_GOAL_GAMES - have, 'more analysed game')}"))
    title = f"Your last {coach.BLOCK_GAMES} games"
    alt = title + ': ' + ', '.join(
        f"{r.label} {r.shown} ({r.note})" if r.shown else f"{r.label}: {r.note.lower()}"
        for r in rows) + '.'
    lead = "### 🎯 Pick a goal\nOne stat, 20 ranked games, then an honest answer."
    if active:
        played = len(standing[1].games)
        lead = (f"### 🎯 Change your goal\nThis ends {_lower(coach.stat(active.goal.stat).label)} "
                + (f"without an answer, {_plural(played, 'game')} in." if played else
                   "before its first game."))
    items: list = [discord.ui.TextDisplay(lead)]
    files = await _picture(items, alt, coach_chart.render_standings, title, tuple(rows))
    offered = [s for s in found if not active or s.stat != active.goal.stat]
    low = [s for s in offered if s.low][:3]
    if low:
        items.append(discord.ui.TextDisplay("**Below your usual lately**"))
        items.append(discord.ui.ActionRow(*(
            CoachButton('start', s.stat, label=coach.stat(s.stat).label) for s in low)))
    if offered:
        items.append(discord.ui.ActionRow(GoalSelect(
            [s.stat for s in offered], "Or pick any other stat" if low else "Pick a stat")))
    past = await asyncio.to_thread(_past_text, player, None)
    if past:
        items += [discord.ui.Separator(), discord.ui.TextDisplay(past)]
    if back:
        items.append(discord.ui.ActionRow(*back))
    return _card(*items), files


async def _build_shared(goal_id: int, user: discord.abc.User, guild, client) -> Optional[Built]:
    """A goal that was reached, for the whole channel. None when it isn't one."""
    player = await _load(user.id, guild, client)
    saved = next((g for g in await asyncio.to_thread(
        coach_store.finished, database_manager, user.id, 100) if g.id == goal_id), None)
    if saved is None or saved.status != 'improved':
        return None
    block = coach.progress(saved.goal, player.games, datetime.now(timezone.utc))
    chart = _goal_chart(saved, block)
    key = saved.goal.stat
    items: list = [discord.ui.TextDisplay(f"### 🎯 {_plain(user.display_name)} reached a goal")]
    files = await _picture(items, _goal_alt(chart), coach_chart.render_goal, chart)
    what = praise(key, saved.saved, saved.goal.block_games)
    items.append(discord.ui.TextDisplay(f"**{what[0].upper()}{what[1:]}.** 👏"))
    items.append(discord.ui.ActionRow(CoachButton('open', label="Set your own goal")))
    return _card(*items), files


# ---------------------------------------------------------------------------
# Highs, for the public recap
# ---------------------------------------------------------------------------

def highs(match_id: str, puuids: Iterable[str]) -> Dict[str, coach.High]:
    """Each player's best stat of a match, for those who were far above their
    own usual. Never a low. Blocking."""
    found = {}
    owners = {}
    for account in database_manager.get_linked_accounts(list(puuids)):
        owners.setdefault(account['puuid'], account['discord_id'])
    for puuid, discord_id in owners.items():
        try:
            mine = _real_puuids(valorant_client.get_all_linked_accounts(discord_id)) or [puuid]
            games = coach.ranked_games(coach_store.with_doubles(
                database_manager, database_manager.get_trend_rows(mine)))
            at = next((i for i, r in enumerate(games)
                       if r['match_id'] == match_id and r['puuid'] == puuid), None)
            best = None if at is None else coach.high(games[at], games[:at], assets.agent_role)
            if best:
                found[puuid] = best
        except Exception as e:
            log_error("looking for a player's high", e)
    return found


# ---------------------------------------------------------------------------
# Controls
# ---------------------------------------------------------------------------

async def _privately(interaction: discord.Interaction, build: Callable[[], Awaitable[Built]]
                     ) -> None:
    """Answer with a new message only whoever pressed can see."""
    await interaction.response.defer(ephemeral=True, thinking=True)
    try:
        view, files = await build()
        await interaction.followup.send(view=view, ephemeral=True,
                                        **({'files': files} if files else {}))
    except Exception as e:
        log_error("opening a coaching card", e)
        await interaction.followup.send(
            "Couldn't open that just now. Try again in a moment.", ephemeral=True)


async def _review_last(interaction: discord.Interaction) -> Built:
    player = await _load(interaction.user.id, interaction.guild, interaction.client)
    if not player.games:
        return _notice(missing_history_text(player.data)
                       or "**No ranked games yet**, so there's nothing to review.")
    return await build_review(player.games[-1]['match_id'], interaction.user.id,
                              interaction.guild, interaction.client)


async def _share(interaction: discord.Interaction, goal_id: int) -> None:
    await interaction.response.defer()
    guild, client, user = interaction.guild, interaction.client, interaction.user
    try:
        built = await _build_shared(goal_id, user, guild, client)
        if built is None:
            await interaction.followup.send("Only a goal you reached can be shared.",
                                            ephemeral=True)
            return
        view, files = built
        await interaction.followup.send(view=view, **({'files': files} if files else {}))
        view, files = await build_goal(user.id, guild, client, shared=True)
        await interaction.edit_original_response(view=view, attachments=files)
    except Exception as e:
        log_error("sharing a goal", e)
        await interaction.followup.send("Couldn't share it just now. Try again in a moment.",
                                        ephemeral=True)


class ReviewButton(discord.ui.DynamicItem[discord.ui.Button],
                   template=r'shooty:review:(?P<match_id>[\w-]{1,48})'):
    """Sits under a match recap. Everyone who presses it gets their own review."""

    def __init__(self, match_id: str) -> None:
        self.match_id = match_id
        super().__init__(discord.ui.Button(
            label="My review", emoji="📋", style=discord.ButtonStyle.secondary,
            custom_id=f"shooty:review:{match_id}"))

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(match['match_id'])

    async def callback(self, interaction: discord.Interaction) -> None:
        await _privately(interaction, lambda: build_review(
            self.match_id, interaction.user.id, interaction.guild, interaction.client))


class WatchButton(discord.ui.DynamicItem[discord.ui.Button],
                  template=r'shooty:coach:watch:(?P<match_id>[\w-]{1,48}):'
                           r'(?P<round>\d{1,3}):(?P<step>\d{1,3})'):
    """Opens one round's replay beside the review, for the same eyes only."""

    def __init__(self, match_id: str, number: int, step: int) -> None:
        self.state = ReplayState(match_id, number, step)
        super().__init__(discord.ui.Button(
            label="Watch", emoji="🎬", style=discord.ButtonStyle.secondary,
            custom_id=f"shooty:coach:watch:{match_id}:{number}:{step}"))

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(match['match_id'], int(match['round']), int(match['step']))

    async def callback(self, interaction: discord.Interaction) -> None:
        await _privately(interaction, lambda: build_replay_message(
            self.state._replace(play=replay_video.available()),
            interaction.guild, interaction.client))


# action -> how its button looks unless told otherwise
_BUTTONS = {
    'open': dict(label="My goal", emoji='🎯'),          # in a new private message
    'work': dict(emoji='💪', style=discord.ButtonStyle.primary),
    'last': dict(label="Last game"),
    'trends': dict(label="Trend"),
    'home': dict(label="Back", emoji='↩️'),             # these change the card they are on
    'pick': dict(label="New goal", emoji='🎯'),
    'start': dict(style=discord.ButtonStyle.primary),
    'extend': dict(label="20 more games", emoji='➕', style=discord.ButtonStyle.primary),
    'share': dict(label="Share it", emoji='📣', style=discord.ButtonStyle.primary),
}


class CoachButton(discord.ui.DynamicItem[discord.ui.Button],
                  template=r'shooty:coach:go:(?P<action>\w+)(?::(?P<value>\w+))?'):
    """Everything else on the cards. ``value`` is a stat or a goal's id."""

    def __init__(self, action: str, value: Optional[str] = None, **button) -> None:
        self.action, self.value = action, value
        super().__init__(discord.ui.Button(
            custom_id=f"shooty:coach:go:{action}" + (f":{value}" if value else ''),
            **{'style': discord.ButtonStyle.secondary, 'label': "Open",
               **_BUTTONS.get(action, {}), **button}))

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(match['action'], match['value'])

    async def callback(self, interaction: discord.Interaction) -> None:
        action, value = self.action, self.value
        number = int(value) if value and value.isdigit() else -1
        user, guild, client = interaction.user.id, interaction.guild, interaction.client
        if action == 'share':
            await _share(interaction, number)
        elif action == 'last':
            await _privately(interaction, lambda: _review_last(interaction))
        elif action == 'trends':
            stat = value if value in trends.STATS else trends.DEFAULT_STAT
            await _privately(interaction, lambda: build_trend_message(
                TrendState(user, stat, (coach.MODE,), range='90d'), guild, client))
        elif action in ('open', 'work'):
            await _privately(interaction, lambda: build_goal(
                user, guild, client, start=value if action == 'work' else None, ask=True))
        else:
            await show(interaction, lambda: build_goal(
                user, guild, client, pick=action == 'pick',
                start=value if action == 'start' else None,
                extend=number if action == 'extend' else None))


class GoalSelect(discord.ui.DynamicItem[discord.ui.Select], template=r'shooty:coach:goal'):
    def __init__(self, keys: Optional[List[str]] = None, placeholder: str = "Pick a stat"
                 ) -> None:
        super().__init__(discord.ui.Select(
            custom_id="shooty:coach:goal", placeholder=placeholder,
            options=[discord.SelectOption(label=coach.stat(k).label, value=k,
                                          description=coach.stat(k).description[:100])
                     for k in keys or coach.GOALS]))

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls()

    async def callback(self, interaction: discord.Interaction) -> None:
        values = (interaction.data or {}).get('values') or [None]
        await show(interaction, lambda: build_goal(
            interaction.user.id, interaction.guild, interaction.client, start=values[0]))


DYNAMIC_ITEMS = (ReviewButton, WatchButton, CoachButton, GoalSelect)

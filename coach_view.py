"""The coaching cards: a review of one game, and the goal a player works on.

A card is about one player and written so that anybody can read it. A review
opens for its player alone, because five of them would flood the channel, and
has a button that posts it for everyone. ``/shootycoach`` answers in the
channel. What a control changes is always the goal of whoever pressed it:
the card in place when it is theirs, otherwise a private one of their own.

They follow the other cards' rules: Components V2 layouts whose whole state
lives in the controls' custom ids. A goal's progress is worked out from the
match rows each time someone looks, so it doesn't matter how the games arrived.
The verdict is stored by whichever look comes first after the last game.
"""

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from functools import partial
from typing import Awaitable, Callable, Dict, Iterable, List, NamedTuple, Optional, Set, Tuple

import discord

import chart_runtime
import coach
import coach_chart
import coach_moments
import coach_store
import trends
from database import database_manager
from insight_view import _plural
from replay_assets import assets
from replay_view import ReplayState, _card, _plain, open_replay
from round_replay import clock
from trend_view import (PlayerData, TrendState, _timezone, build_trend_message, load_player_data,
                        missing_history_text, post, show)
from utils import log_error
from valorant_client import valorant_client

logger = logging.getLogger(__name__)

PICTURE = "coach.png"
RECENT_FORMS = 8
PAST_GOALS = 4
VERDICT_GAMES = 5               # later reviews that still show an ended goal
AWAY = timedelta(days=14)

GOAL = 'goal'                   # what a share button posts, when it isn't a match
# Where a card is, which decides the controls on it.
PRIVATE, CHANNEL, POSTED = 'private', 'channel', 'posted'   # posted: only to look at

ROLES = {'duelist': 'duelists', 'initiator': 'initiators', 'controller': 'controllers',
         'sentinel': 'sentinels'}

# What to try next game. A first draft by someone who doesn't play with the
# squad: change a line here when it isn't how they would put it.
CUES = {
    'hs': "Crosshair at head height around every corner.",
    'fdr': "Let utility or a teammate go first.",
    'mk2': "Move after every kill.",
    'adr': "Be in the first or second fight of the round.",
    'apr': "Use utility for someone else's fight.",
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
        words = (f"**Goal reached!** That's {praise(key, saved.saved, games)}, and luck alone "
                 f"rarely gets that far.")
    elif saved.status == 'better':
        words = (f"**Leaning the right way.** {now} against {before} before, but luck can "
                 "still do that." + (" Twenty more games would tell more." if more else ""))
    elif saved.status == 'slipped':
        words = (f"**It went the other way this time.** {now} against {before} before. "
                 "That happens while trying something new"
                 + (", so give it longer or pick another stat." if more else "."))
    else:
        words = (f"**About the same {label} as before**: {now} against {before}. "
                 + ("Real change often takes longer." if more else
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


async def load_player(user_id: int, guild, client) -> Player:
    data = await load_player_data(user_id, guild, client)
    return Player(user_id, data, coach.ranked_games(data.rows))


def standing_goal(player: Player, now: datetime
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
    return database_manager.get_analysis_progress(player.data.puuids).waiting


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
        return coach_chart.Form(str(score), f"Better than {score}% of the last {behind} games",
                                marks, len(marks) - 1)
    if behind >= coach.MIN_FORM_GAMES:
        return coach_chart.Form("-", "This game's rounds aren't analysed yet", marks)
    to_go = coach.MIN_FORM_GAMES - behind
    caption = f"First score comes in {_plural(to_go, 'analysed game')}"
    if _to_come(player) >= to_go:
        caption = "Older games are being analysed for the first score"
    return coach_chart.Form(None, caption, (), None, behind, coach.MIN_FORM_GAMES)


def _track(c: coach.Comparison, tag: str, tone: str) -> coach_chart.Track:
    better = coach.better(c.stat)
    return coach_chart.Track(
        tag, tone, coach.stat(c.stat).label, better * c.value, better * c.usual,
        *sorted((better * c.low, better * c.high)),
        coach.text(c.stat, c.value),
        f"Usually {coach.brief(c.stat, c.low)} to {coach.brief(c.stat, c.high)}"
        + _where(c.stat, c.role))


def _strip(player: Player, game: dict, saved: coach_store.SavedGoal,
           block: coach.Progress) -> Optional[coach_chart.GoalStrip]:
    """The goal as a row of boxes, for as long as it says something new."""
    key, base = saved.goal.stat, saved.goal.baseline.value
    values = [coach.value(key, [r]) for r in block.games]
    marks = tuple(v != base and (v > base) == coach.stat(key).higher_is_better for v in values)
    current = next((i for i, r in enumerate(block.games) if r is game), None)
    heading, tone = "GOAL", 'plain'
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
        note = f"Starts with the next ranked game, {target}"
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
            return "**Played well in a loss.**"
        if score >= 90:
            return "**One of the best games lately.**"
        if score <= 40 and won:
            return "**Not the best game, and still a win.**"
        if score <= 15:
            return "**A rough one. Everybody has them.**"
    if compared and not strength and not focus:
        return "**A normal game.** Nothing was far from usual."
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
        accessory=WatchButton(match_id, moment.round))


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

    standing = standing_goal(player, datetime.now(timezone.utc))
    strip = goal = None
    active = False
    if standing:
        saved, block = standing
        active = saved.status == coach_store.ACTIVE
        strip = _strip(player, game, saved, block)
        goal = saved.goal.stat if strip else None
        if saved.status == 'improved' and block.games and block.games[-1] is game:
            headline = ("🎉 **Goal reached!** That's "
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


def _share_button(user_id: int, what: str, posted: bool) -> 'CoachButton':
    return CoachButton('share', user_id, what, disabled=posted,
                       **({'label': "Posted"} if posted else {}))


async def build_review(match_id: str, user_id: int, guild: Optional[discord.Guild],
                       client: discord.Client, place: str = PRIVATE,
                       posted: bool = False) -> Built:
    """How ``match_id`` went for ``user_id``. ``posted`` is for the private one
    after it was posted. The caller has already deferred."""
    player = await load_player(user_id, guild, client)
    missing = missing_history_text(player.data)
    if missing:
        return _notice(missing)
    game = next((r for r in player.data.rows if r['match_id'] == match_id), None)
    if game is None:
        return _notice("**You weren't in this match**, so there's nothing to review.",
                       CoachButton('last', user_id), CoachButton('open', user_id))
    try:
        replay = await valorant_client.get_replay(match_id)
    except Exception as e:
        log_error("loading a replay to review", e)
        replay = None
    title = f"### {_plain(player.data.name)}: {_plain(str(game.get('map') or 'a game'))}"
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
                'work', user_id, focus, label=f"Work on {_lower(coach.stat(focus).label)}"))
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
    if place == POSTED:
        controls = [ReviewButton(match_id), CoachButton('open', user_id)]
    else:
        if has_goal or not controls:
            controls.append(CoachButton('open', user_id,
                                        label="My goal" if has_goal else "Pick a goal"))
        if ranked:
            controls.append(CoachButton('trends', user_id, focus or goal or trends.DEFAULT_STAT))
        controls.append(_share_button(user_id, match_id, posted))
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
            f"{_plural(len(rows), 'Team Deathmatch', 'Team Deathmatches')} since the goal was set")


def _goal_chart(saved: coach_store.SavedGoal, block: coach.Progress) -> coach_chart.GoalChart:
    goal, key = saved.goal, saved.goal.stat
    bar, base = coach.bars(goal), goal.baseline.value
    if saved.status == coach_store.ACTIVE:
        tag, tone = f"{len(block.games)} of {goal.block_games} games", 'plain'
        big, side = ((coach.text(key, block.value), "so far") if block.games else
                     (coach.text(key, base), "is the start"))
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
                     extend: Optional[int] = None, place: str = PRIVATE,
                     posted: bool = False) -> Built:
    """The player's goal, or the stats to pick one from when there is none or
    ``pick`` is set. ``start`` sets a new goal first, unless ``ask`` is set and
    that would end another one, and ``extend`` gives the goal with that id
    twenty more games. ``posted`` is for the private card after it was posted."""
    player = await load_player(user_id, guild, client)
    missing = missing_history_text(player.data)
    if missing:
        return _notice(missing)

    def settle():
        now = datetime.now(timezone.utc)
        standing = standing_goal(player, now)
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
            standing = standing_goal(player, now)
        elif extend is not None and coach_store.extend(database_manager, user_id, extend):
            standing = standing_goal(player, now)
        return standing, pick
    standing, pick = await asyncio.to_thread(settle)
    if pick or standing is None:
        return await _build_pick(player, standing, place)

    saved, block = standing
    active = saved.status == coach_store.ACTIVE
    key = saved.goal.stat
    chart = _goal_chart(saved, block)
    items: list = [discord.ui.TextDisplay(f"### 🎯 {_plain(player.data.name)}'s goal")]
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
            notes.append("No ranked games for a while, so the goal waits")
        lines += [f"-# {note}." for note in notes]
        return '\n'.join(filter(None, lines)), _past_text(player, saved.id)
    text, past = await asyncio.to_thread(words)
    items.append(discord.ui.TextDisplay(text))
    if past:
        items += [discord.ui.Separator(), discord.ui.TextDisplay(past)]
    if active:
        _fetch_analysis(block.waiting)
    items.append(discord.ui.ActionRow(*_goal_controls(player, saved, place, posted)))
    return _card(*items), files


def _goal_controls(player: Player, saved: coach_store.SavedGoal, place: str, posted: bool
                   ) -> List['CoachButton']:
    if place == POSTED:
        return [CoachButton('open', player.id)]
    controls = []
    if saved.status == coach_store.ACTIVE:
        controls.append(CoachButton('pick', player.id, label="Change goal", emoji=None))
    else:
        if saved.status != 'improved' and saved.goal.block_games < coach.EXTENDED_GAMES:
            controls.append(CoachButton('extend', player.id, str(saved.id)))
        controls.append(CoachButton('pick', player.id))
    if player.games:
        controls.append(CoachButton('last', player.id))
    controls.append(CoachButton('trends', player.id, saved.goal.stat))
    if place == PRIVATE:
        controls.append(_share_button(player.id, GOAL, posted))
    return controls


async def _build_pick(player: Player, standing, place: str) -> Built:
    """The stats a goal can be about, the ones below the player's usual first."""
    found = await asyncio.to_thread(coach.standings, player.games)
    active = standing[0] if standing and standing[0].status == coach_store.ACTIVE else None
    back = [CoachButton('home', player.id)] if standing else []
    look = place == POSTED
    name = _plain(player.data.name)
    heading = f"### 🎯 {name} has no goal yet" if look else f"### 🎯 {name}, pick a goal"
    if not found:
        have = len(player.games)
        return _notice(
            f"{heading}\nGoals start after {coach.MIN_GOAL_GAMES} ranked games, so "
            f"there's a usual to beat. That's {coach.MIN_GOAL_GAMES - have} more.", *back)
    rows = []
    for s in found:
        better = coach.better(s.stat)
        sway = coach.NOTABLE * s.usual.error(coach.BLOCK_GAMES * s.usual.bottom / s.usual.games)
        rows.append(coach_chart.StandingRow(
            coach.stat(s.stat).label, coach.text(s.stat, s.recent),
            'plain' if abs(s.spreads) < coach.NOTABLE else 'good' if s.spreads > 0 else 'bad',
            *(better * v for v in (s.recent, s.usual.value)),
            better * s.usual.value - sway, better * s.usual.value + sway,
            f"usual {coach.text(s.stat, s.usual.value)}"))
    ready = {s.stat for s in found}
    for key in (k for k in coach.GOALS if k not in ready):
        have = sum(1 for r in player.games if coach.parts(key, r))
        rows.append(coach_chart.StandingRow(
            coach.stat(key).label, '', 'plain', None, 0, 0, 0,
            f"Can be a goal after {_plural(coach.MIN_GOAL_GAMES - have, 'more analysed game')}"))
    title = f"Last {coach.BLOCK_GAMES} games"
    alt = title + ': ' + ', '.join(
        f"{r.label} {r.shown} ({r.note})" if r.shown else f"{r.label}: {r.note.lower()}"
        for r in rows) + '.'
    lead = heading if look else f"{heading}\nOne stat, 20 ranked games, then an honest answer."
    if active:
        played = len(standing[1].games)
        lead = (f"### 🎯 {name}, change the goal?\nThis ends {_lower(coach.stat(active.goal.stat).label)} "
                + (f"without an answer, {_plural(played, 'game')} in." if played else
                   "before its first game."))
    items: list = [discord.ui.TextDisplay(lead)]
    files = await _picture(items, alt, coach_chart.render_standings, title, tuple(rows))
    offered = [s for s in found if not active or s.stat != active.goal.stat]
    low = [s for s in offered if s.low][:3]
    if look:
        items.append(discord.ui.ActionRow(CoachButton('open', player.id, label="Set my own goal")))
        return _card(*items), files
    if low:
        items.append(discord.ui.TextDisplay("**Below usual lately**"))
        items.append(discord.ui.ActionRow(*(
            CoachButton('start', player.id, s.stat, label=coach.stat(s.stat).label) for s in low)))
    if offered:
        items.append(discord.ui.ActionRow(GoalSelect(
            player.id, [s.stat for s in offered], "Or pick any other stat" if low else "Pick a stat")))
    past = await asyncio.to_thread(_past_text, player, None)
    if past:
        items += [discord.ui.Separator(), discord.ui.TextDisplay(past)]
    if back:
        items.append(discord.ui.ActionRow(*back))
    return _card(*items), files


# ---------------------------------------------------------------------------
# Controls
# ---------------------------------------------------------------------------

async def _privately(interaction: discord.Interaction, build: Callable[[], Awaitable[Built]]
                     ) -> None:
    """Answer with a new message only whoever pressed can see."""
    await interaction.response.defer(ephemeral=True, thinking=True)
    try:
        await post(partial(interaction.followup.send, ephemeral=True), build)
    except Exception as e:
        log_error("opening a coaching card", e)
        await interaction.followup.send(
            "Couldn't open that just now. Try again in a moment.", ephemeral=True)


async def _review_last(interaction: discord.Interaction) -> Built:
    player = await load_player(interaction.user.id, interaction.guild, interaction.client)
    if not player.games:
        return _notice(missing_history_text(player.data)
                       or "**No ranked games yet**, so there's nothing to review.")
    return await build_review(player.games[-1]['match_id'], interaction.user.id,
                              interaction.guild, interaction.client)


_posting: Set[int] = set()        # private cards whose post is under way


async def _share(interaction: discord.Interaction, what: str) -> None:
    """Post a private card for everyone: the goal, or the review of a match.
    Pressing again before the button says so doesn't post it twice."""
    build = build_goal if what == GOAL else partial(build_review, what)
    who = interaction.user.id, interaction.guild, interaction.client
    card = interaction.message.id
    again = card in _posting
    _posting.add(card)
    try:
        await interaction.response.defer()
        if again:
            return
        try:
            await post(interaction.followup.send, lambda: build(*who, place=POSTED))
        except Exception as e:
            log_error("posting a coaching card", e)
            await interaction.followup.send("Couldn't post it just now. Try again in a moment.",
                                            ephemeral=True)
            return
        try:
            view, files = await build(*who, posted=True)
            await interaction.edit_original_response(view=view, attachments=files)
        except Exception as e:
            log_error("marking a coaching card as posted", e)
    finally:
        if not again:
            _posting.discard(card)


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
                           r'(?P<round>\d{1,3})(?::\d{1,3})?'):     # the moment, once
    """Opens one round's video beside the review, for the same eyes only."""

    def __init__(self, match_id: str, number: int) -> None:
        self.state = ReplayState(match_id, number)
        super().__init__(discord.ui.Button(
            label="Watch", emoji="🎬", style=discord.ButtonStyle.secondary,
            custom_id=f"shooty:coach:watch:{match_id}:{number}"))

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(match['match_id'], int(match['round']))

    async def callback(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            await open_replay(partial(interaction.followup.send, ephemeral=True), self.state,
                              interaction.guild, interaction.client)
        except Exception as e:
            log_error("opening a round from a review", e)
            await interaction.followup.send(
                "Couldn't open that just now. Try again in a moment.", ephemeral=True)


# action -> how its button looks unless told otherwise
_BUTTONS = {
    'open': dict(label="My goal", emoji='🎯'),          # in a new private message
    'work': dict(emoji='💪', style=discord.ButtonStyle.primary),
    'last': dict(label="My last game"),
    'trends': dict(label="My trend"),
    'share': dict(label="Post", emoji='📣'),
    'home': dict(label="Back", emoji='↩️'),             # these change the card they are on
    'pick': dict(label="New goal", emoji='🎯'),
    'start': dict(style=discord.ButtonStyle.primary),
    'extend': dict(label="20 more games", emoji='➕', style=discord.ButtonStyle.primary),
}


async def _change(interaction: discord.Interaction, player: int, start: Optional[str] = None,
                  **how) -> None:
    """Change the goal card of ``player`` in place when they are the one asking.
    Anyone else gets a private card of their own, and is asked before a goal
    they already have ends."""
    user, guild, client = interaction.user.id, interaction.guild, interaction.client
    if player == user:
        place = PRIVATE if interaction.message.flags.ephemeral else CHANNEL
        await show(interaction, lambda: build_goal(
            user, guild, client, start=start, place=place, **how), shared=True)
    else:
        await _privately(interaction, lambda: build_goal(
            user, guild, client, start=start, ask=True))


class CoachButton(discord.ui.DynamicItem[discord.ui.Button],
                  template=r'shooty:coach:go:(?P<action>\w+):(?P<player>\d+)'
                           r'(?::(?P<value>[\w-]{1,48}))?'):
    """Everything else on the cards. ``player`` is whom the card is about and
    ``value`` a stat, a goal's id or a match."""

    def __init__(self, action: str, player: int, value: Optional[str] = None, **button) -> None:
        self.action, self.player, self.value = action, player, value
        super().__init__(discord.ui.Button(
            custom_id=f"shooty:coach:go:{action}:{player}" + (f":{value}" if value else ''),
            **{'style': discord.ButtonStyle.secondary, 'label': "Open",
               **_BUTTONS.get(action, {}), **button}))

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(match['action'], int(match['player']), match['value'])

    async def callback(self, interaction: discord.Interaction) -> None:
        action, value = self.action, self.value
        user, guild, client = interaction.user.id, interaction.guild, interaction.client
        if action == 'share':
            await _share(interaction, value or GOAL)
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
            await _change(interaction, self.player, pick=action == 'pick',
                          start=value if action == 'start' else None,
                          extend=int(value) if (value or '').isdigit() else None)


class GoalSelect(discord.ui.DynamicItem[discord.ui.Select],
                 template=r'shooty:coach:goal:(?P<player>\d+)'):
    def __init__(self, player: int, keys: Optional[List[str]] = None,
                 placeholder: str = "Pick a stat") -> None:
        self.player = player
        super().__init__(discord.ui.Select(
            custom_id=f"shooty:coach:goal:{player}", placeholder=placeholder,
            options=[discord.SelectOption(label=coach.stat(k).label, value=k,
                                          description=coach.stat(k).description[:100])
                     for k in keys or coach.GOALS]))

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(int(match['player']))

    async def callback(self, interaction: discord.Interaction) -> None:
        values = (interaction.data or {}).get('values') or [None]
        await _change(interaction, self.player, start=values[0])


DYNAMIC_ITEMS = (ReviewButton, WatchButton, CoachButton, GoalSelect)

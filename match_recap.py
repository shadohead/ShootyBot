"""The recap of a match: its card in pictures, with a few words under them.

The words only say what the card doesn't. When the card can't be made or
sent, the rest still goes out, with who played and what the coach says about
each of them in its place.
"""

import asyncio
import random
from typing import Any, Dict, Iterable, List, NamedTuple, Optional, Tuple

import discord

import coach_recap
import rank_ups
import recap_message
from match_squad import called, puuid_of, someone_to_link, teammates
from match_view import MatchCard, headline, match_card
from recap_message import section
from replay_posts import recap_buttons
from utils import log_error, parse_henrik_timestamp, plain
from valorant_client import ValorantClient, get_player_rank, rank_emoji

NOTES_SECONDS = 5               # the most a recap waits for what the coach says about it
MOST_WORDS = 3_400              # in the box; Discord takes 4,000 characters in all, and ranks can follow
HIGHLIGHTS = "🎆 Match highlights"
_COLOR = {True: 0x3ba55d, False: 0xed4245, None: 0xff4655}


class Recap(NamedTuple):
    """A recap, ready to be sent to any number of channels."""
    match_id: Optional[str]
    headline: str                       # goes above it, and into notifications
    won: Optional[bool]                 # None for a draw, or when it isn't known
    squad: List[Dict[str, Any]]         # see match_squad
    rank_ups: rank_ups.Ranks
    pending: List[Dict[str, Any]]       # of the squad, whose new rank isn't known yet
    notes: coach_recap.Notes            # what the coach says about each player
    highlights: str = ""
    comment: str = ""
    facts: str = ""
    card: Optional[MatchCard] = None
    invite: bool = False                # somebody with them can still link an account

    def message(self) -> Dict[str, Any]:
        """The arguments of one send. Views and files can't be sent twice."""
        view = discord.ui.LayoutView(timeout=None)
        pictures, files = recap_message.galleries(self.card.panels if self.card else (), "match")
        # The pictures aren't in the box with the words, where they would be smaller.
        for item in (discord.ui.TextDisplay(self.headline), *pictures):
            view.add_item(item)
        words = self._words()
        if words:
            view.add_item(discord.ui.Container(
                *words, accent_colour=_COLOR[self.won], id=recap_message.WORDS))
        buttons = recap_buttons(self.match_id, invite=self.invite)
        if buttons:
            view.add_item(discord.ui.ActionRow(*buttons, id=recap_message.BUTTONS))
        return {'view': view, 'allowed_mentions': discord.AllowedMentions.none(),
                **({'files': files} if files else {})}

    def _words(self) -> List[discord.ui.TextDisplay]:
        """What the card doesn't say, and without one also what it would have.
        Discord turns a whole recap down for one character too many, so of what
        would be too long only the first lines are there."""
        found, room = [], MOST_WORDS - len(self.comment) - len(self.facts)
        if self.rank_ups:
            text = rank_ups.told(self.squad, self.rank_ups)
            found.append(discord.ui.TextDisplay(text, id=recap_message.RANK_UPS))
            room -= len(text)
        for title, text in (
                ("📈 Against their usual", "" if self.card else _said(self.squad, self.notes)),
                ("👥 Squad", "" if self.card else _who_played(self.squad)),
                ("🎯 Goal reached!", _cheers(self.squad, self.notes)),
                (HIGHLIGHTS, self.highlights)):
            text = _first_lines(text, room - len(section(title, "")))
            if text:
                found.append(discord.ui.TextDisplay(section(title, text)))
                room -= len(found[-1].content)
        return found + [discord.ui.TextDisplay(text) for text in (self.comment, self.facts) if text]

    def in_words(self) -> 'Recap':
        """The same recap for where its card can't go."""
        return self._replace(card=None)


class Score(NamedTuple):
    """The part of a ``Flow`` that is known without the rounds."""
    won: Optional[bool]                 # None for a draw
    us: int
    them: int


def _score(match: Dict[str, Any], squad: List[Dict[str, Any]]) -> Optional[Score]:
    """The result as the squad's team saw it, for when there is no card."""
    teams = match.get('teams') or {}
    team = ((squad[0].get('player_data') or {}).get('team') or '').lower() if squad else ''
    ours, theirs = teams.get(team), teams.get('blue' if team == 'red' else 'red')
    if not ours or not theirs:
        return None
    won = ValorantClient._match_result(teams, team)
    return Score(None if won is None else bool(won),
                 ours.get('rounds_won') or 0, theirs.get('rounds_won') or 0)


# ---------------------------------------------------------------------------
# The words
# ---------------------------------------------------------------------------

# By whether we won: a close one, a one-sided one, and everything between.
_RESULT = {
    True: (("Clutched it out 😮‍💨 nail-biter.",
            "Down to the wire, but it's a dub 🏆",
            "We do not miss when it's close 😤"),
           ("Absolute domination 🧹",
            "Easy work 😎",
            "Sent them to the lobby 💀"),
           ("GG, that's a dub 🏆",
            "Clean win 💪",
            "Business as usual 😎")),
    False: (("So close 😤 came right down to the wire.",
             "Coin-flip game, could've gone either way.",
             "One round away. We run it back.",
             "Heartbreaker. That one stings."),
            ("Yeah... we don't talk about that one 💀",
             "Got stomped. Shake it off.",
             "That was a beatdown. Reset and refocus.",
             "Wrong server. Requeue. 🫠"),
            ("Tough loss. On to the next one.",
             "Not our round. Let's run it back.",
             "We move. 🫡",
             "Lost the match, not the war.")),
}
_WARM_UP = ("Warm up game 🔥",
            "Just shaking off the rust 🔥",
            "Doesn't count, we were warming up 😤")
_AGAIN = ("Can't end it on that one 😅",
          "Run it back, we get the next one.")
_LONG_NIGHT = {
    True: ("{} games in, end it on that one? 😏",
           "End on a high note? 🎉",
           "Perfect note to log off on 😌"),
    False: ("{} games deep and we are NOT ending on that one 😤",
            "That's {} in a row, one more to end on a W? 🙏",
            "{} games in and we can't end on that one 😅"),
}


def comment(score: Score, game_number: int) -> str:
    """A word on a win or a loss, by how close it was and how many games in a
    row this was: the first is a warm-up, and nobody ends the night on a loss."""
    margin = abs(score.us - score.them)
    lines = [random.choice(_RESULT[score.won][0 if margin <= 2 else 1 if margin >= 8 else 2])]
    if game_number >= 3:
        lines.append(random.choice(_LONG_NIGHT[score.won]).format(game_number))
    elif not score.won:
        lines.append(random.choice(_WARM_UP if game_number <= 1 else _AGAIN))
    return section("🏆 GG" if score.won else "😅 Tough Loss", "\n".join(lines))


def _first_lines(text: str, room: int) -> str:
    """As many whole lines as there is room for."""
    if len(text) <= room:
        return text
    return text[:text.rfind("\n", 0, room + 1)] if "\n" in text[:max(0, room + 1)] else ""


def _duration(seconds: Any) -> str:
    minutes, seconds = divmod(int(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}h {minutes}m" if hours else f"{minutes}m {seconds}s"


def _facts(metadata: Dict[str, Any]) -> str:
    """What the card has no room for, in one line of small letters."""
    started = parse_henrik_timestamp(metadata.get('game_start', ''))
    line = " • ".join(filter(None, (
        metadata.get('mode'),
        metadata.get('game_length') and _duration(metadata['game_length']),
        started and discord.utils.format_dt(started, 'R'),
        metadata.get('matchid')
        and f"[Tracker.gg](https://tracker.gg/valorant/match/{metadata['matchid']})")))
    return line and f"-# {line}"


def _highlights(squad: List[Dict[str, Any]], card: MatchCard) -> str:
    """What else stood out in the match, a line each."""
    names = {puuid_of(dm): called(dm) for dm in squad}
    return "\n".join(
        f"{mark} **{award.title}** · "
        + (f"{names[card.puuids[i]]}: " if i is not None else "") + plain(award.text)
        for i, mark, award in card.highlights)


def _who_played(squad: List[Dict[str, Any]]) -> str:
    """The squad with their kills, deaths and assists, a line each."""
    lines = []
    for dm in squad:
        player = dm['player_data']
        stats, rank = player.get('stats') or {}, get_player_rank(player)
        agent = f" ({player['character']})" if player.get('character') else ""
        numbers = "/".join(str(stats.get(key, "-")) for key in ('kills', 'deaths', 'assists'))
        lines.append(f"**{called(dm)}**{agent}: {numbers}"
                     + (f" • {rank_emoji(rank)} {rank}" if rank else ""))
    return "\n".join(lines)


def _said(squad: List[Dict[str, Any]], notes: coach_recap.Notes) -> str:
    """The coach's lines."""
    return "\n".join(f"**{called(dm)}** {note.words()}" for dm in squad
                     for note in notes.get(puuid_of(dm), ()))


def _cheers(squad: List[Dict[str, Any]], notes: coach_recap.Notes) -> str:
    """The goals that were reached with this match."""
    return "\n".join(f"**{called(dm)}**: {note.cheer}" for dm in squad
                     for note in notes.get(puuid_of(dm), ()) if note.cheer)


# ---------------------------------------------------------------------------
# All of it
# ---------------------------------------------------------------------------

async def _notes(match_id: Optional[str], puuids: Iterable[str],
                 client: discord.Client) -> coach_recap.Notes:
    """What the coach says about each player, by PUUID. The recap goes out
    without it when that takes long or goes wrong."""
    try:
        return await asyncio.wait_for(coach_recap.notes(
            match_id, [p for p in puuids if p], client), NOTES_SECONDS)
    except Exception as e:
        log_error("looking for the coach's lines on a recap", e)
        return {}


async def build(match: Dict[str, Any], members: List[Dict[str, Any]], client: discord.Client,
                game_number: int = 1) -> Recap:
    """The recap of a match some of our linked players were in."""
    metadata = match.get('metadata') or {}
    match_id = metadata.get('matchid')
    squad = members + teammates(match, members)
    names = {puuid_of(dm): dm['member'].display_name for dm in members}

    async def drawn() -> Tuple[coach_recap.Notes, Optional[MatchCard]]:
        notes = await _notes(match_id, names, client)
        return notes, await match_card(match, names, notes)
    # Both can wait for the network, so neither waits for the other.
    (notes, card), (promoted, pending) = await asyncio.gather(
        drawn(), rank_ups.check(squad, match_id))
    score = card.played if card else _score(match, squad)
    where = metadata.get('map') or "an unknown map"
    invite = len(squad) > len(members) > 0 and await asyncio.to_thread(
        someone_to_link, members[0]['member'].guild, [dm['member'].id for dm in members])
    return Recap(
        match_id, headline(score, where) if score else f"**Match over** on {plain(where)}",
        score.won if score else None, squad, promoted, pending, notes,
        _highlights(squad, card) if card else "",
        comment(score, game_number) if score and score.won is not None else "",
        _facts(metadata), card, invite)

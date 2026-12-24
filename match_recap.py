"""The recap of a match: a headline, the pictures of its card and its buttons.

Everything worth saying is in the pictures, so that nothing is told twice. When
they can't be made or sent the recap still goes out, with all of it in words.
"""

import asyncio
from typing import Any, Dict, Iterable, List, NamedTuple, Optional, Sequence, Tuple

import discord

import coach_recap
import rank_ups
import recap_message
from match_awards import EACH, Award
from match_squad import called, puuid_of, someone_to_link, teammates
from match_view import MatchCard, headline, kind, match_card
from recap_message import section
from replay_posts import recap_buttons
from utils import log_error, plain
from valorant_client import ValorantClient, get_player_rank, rank_emoji

NOTES_SECONDS = 5               # the most a recap waits for what the coach says about it
MOST_WORDS = 3_400              # in place of a card; Discord takes 4,000 characters in all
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
    kind: str = ""                      # the mode, and how long it took
    card: Optional[MatchCard] = None
    drawn: bool = True                  # False where the card can't go
    invite: bool = False                # somebody with them can still link an account

    def message(self) -> Dict[str, Any]:
        """The arguments of one send. Views and files can't be sent twice."""
        view = discord.ui.LayoutView(timeout=None)
        parts, files = self._parts()
        for part in parts:
            view.add_item(part)
        buttons = recap_buttons(self.match_id, invite=self.invite)
        if buttons:
            view.add_item(discord.ui.ActionRow(*buttons, id=recap_message.BUTTONS))
        return {'view': view, 'allowed_mentions': discord.AllowedMentions.none(),
                **({'files': files} if files else {})}

    def _parts(self) -> Tuple[List[discord.ui.Item], List[discord.File]]:
        """Everything above the buttons, and the pictures to send along."""
        parts: List[discord.ui.Item] = [discord.ui.TextDisplay(self.headline)]
        if self.card and self.drawn:
            pictures, files = recap_message.galleries(self.card.panels, "match")
            return parts + pictures, files
        words = self._words()
        if words:
            parts.append(discord.ui.Container(*words, accent_colour=_COLOR[self.won]))
        return parts, []

    def _words(self) -> List[discord.ui.TextDisplay]:
        """What the pictures would have shown. Discord turns a whole recap down for
        one character too many, so of what would be too long only the first lines
        are there."""
        found, room = [], MOST_WORDS - len(self.kind)
        for title, text in (
                (rank_ups.TITLE, rank_ups.told(self.squad, self.rank_ups)),
                ("🎯 Goal reached!", _cheers(self.squad, self.notes)),
                ("👥 Squad", _who_played(self.squad)),
                ("📈 Against their usual", _said(self.squad, self.notes)),
                ("🎆 What stood out", _stood_out(self.squad, self.card) if self.card else "")):
            text = _first_lines(text, room - len(section(title, "")))
            if text:
                found.append(discord.ui.TextDisplay(section(title, text)))
                room -= len(found[-1].content)
        return found + [discord.ui.TextDisplay(f"-# {self.kind}")] * bool(self.kind)

    def in_words(self) -> 'Recap':
        """The same recap for where its card can't go."""
        return self._replace(drawn=False)

    async def promoting(self, ranks: rank_ups.Ranks) -> 'Recap':
        """The same recap with everyone who ranked up by now."""
        return self._replace(rank_ups=ranks, card=self.card and await self.card.promoting(
            rank_ups.by_puuid(self.squad, ranks)))

    def put_on(self, layout: discord.ui.LayoutView) -> List[discord.File]:
        """Turn a posted recap into this one, for ``recap_message.change``. One that
        went out in words stays in words."""
        pictured = any(isinstance(part, discord.ui.MediaGallery) for part in layout.children)
        parts, files = (self if pictured else self.in_words())._parts()
        recap_message.put_parts(layout, parts)
        return files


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

def _first_lines(text: str, room: int) -> str:
    """As many whole lines as there is room for."""
    if len(text) <= room:
        return text
    return text[:text.rfind("\n", 0, room + 1)] if "\n" in text[:max(0, room + 1)] else ""


def _stood_out(squad: List[Dict[str, Any]], card: MatchCard) -> str:
    """The accolades, a line each: everyone's first one before the second ones."""
    names, scene = {puuid_of(dm): called(dm) for dm in squad}, card.scene

    def line(i: Optional[int], award: Award) -> str:
        who = "" if i is None else (names.get(card.puuids[i]) or plain(scene.names[i])) + ": "
        return f"{award.mark} **{award.title}** · {who}{plain(award.text)}"
    everyone: Sequence[Optional[int]] = [*scene.squad, None]
    return "\n".join(line(i, scene.accolades[i][k]) for k in range(EACH) for i in everyone
                     if len(scene.accolades.get(i, ())) > k)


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


async def build(match: Dict[str, Any], members: List[Dict[str, Any]],
                client: discord.Client) -> Recap:
    """The recap of a match some of our linked players were in."""
    metadata = match.get('metadata') or {}
    match_id = metadata.get('matchid')
    squad = members + teammates(match, members)
    names = {puuid_of(dm): dm['member'].display_name for dm in members}
    # Both can wait for the network, so neither waits for the other.
    notes, (promoted, pending) = await asyncio.gather(
        _notes(match_id, names, client), rank_ups.check(squad, match_id))
    guild = members[0]['member'].guild if members else None
    card = await match_card(match, names, notes, rank_ups.by_puuid(squad, promoted), guild)
    score = card.scene.played if card else _score(match, squad)
    where = metadata.get('map') or "an unknown map"
    invite = len(squad) > len(members) > 0 and await asyncio.to_thread(
        someone_to_link, guild, [dm['member'].id for dm in members])
    return Recap(
        match_id, headline(score, where) if score else f"**Match over** on {plain(where)}",
        score.won if score else None, squad, promoted, pending, notes, kind(metadata), card,
        invite=invite)

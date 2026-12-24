"""The menu under every private card, which leads from any of them to all the others.

``/shooty`` opens it, and so does each button under a recap that answers in
private. So nobody has to know a command: what is worth seeing is posted by
itself, and the rest is one choice away for whoever wants it.

A card says which page it is with a ``Place`` in its ``place`` attribute, and
``trend_view`` puts the menu under it whenever only one person sees it. The menu
keeps the place in its custom ids, so it outlives restarts. What the pages show
is up to ``commands/menu_commands.py``.
"""

from typing import Dict, List, NamedTuple, Optional, Tuple

import discord

Built = Tuple[discord.ui.LayoutView, List[discord.File]]


class Page(NamedTuple):
    label: str
    emoji: str
    about: str


OWN: Dict[str, Page] = {
    'stats': Page("My stats", "📊", "Rank, last games, agents, maps and guns"),
    'games': Page("My games", "📋", "How each one went, with moments to rewatch"),
    'maps': Page("My maps", "🗺️", "Where you keep dying, and where you get your kills"),
    'goal': Page("My goal", "🎯", "Work on one stat and see if it really improves"),
    'trends': Page("Trends", "📈", "How any stat is moving, in any mode"),
    'insights': Page("What wins me games", "🏆", "What goes with your wins and your losses"),
    'stack': Page("Our stack", "👥", "How you do together"),
    'ourmaps': Page("Our maps", "🧭", "Where to plant, fight and be careful on each map"),
    'board': Page("Leaderboard", "🥇", "This server, by any stat or gun"),
    'sessions': Page("Sessions", "📅", "Every time you played together, and how it went"),
    'year': Page("My year", "🎆", "Your numbers, your titles and your partner in crime"),
    'accounts': Page("My accounts", "🔗", "Add or remove a Riot account"),
    'help': Page("How it works", "❓", "What the bot posts by itself, and the few commands"),
}
# What there is to see about somebody else.
THEIRS: Dict[str, Page] = {
    'stats': Page("Their stats", "📊", "Rank, last games, agents, maps and guns"),
    'versus': Page("Face-off with me", "⚔️", "The two of you, and who wins which stat"),
    'trends': Page("Their trends", "📈", "How any stat is moving, in any mode"),
    'insights': Page("What wins them games", "🏆", "What goes with their wins and losses"),
    'mine': Page("Back to my stats", "↩️", "And everything else"),
}


class Place(NamedTuple):
    """Which page a card is."""
    page: str
    player: int = 0                 # whom it is about; 0 is whoever looks at it
    # What is chosen on it, for posting it the way it looks. None can't be posted,
    # because there is nothing on it or because it is nobody else's business.
    state: Optional[str] = None


class MenuSelect(discord.ui.DynamicItem[discord.ui.Select],
                 template=r'shooty:menu:to:(?P<page>\w*):(?P<player>\d+)'):
    """Turns the card into another page."""

    def __init__(self, page: str, player: int, viewer: int) -> None:
        self.player = player
        pages = OWN if player in (0, viewer) else THEIRS
        super().__init__(discord.ui.Select(
            custom_id=f"shooty:menu:to:{page}:{player}", placeholder="More",
            options=[discord.SelectOption(label=p.label, emoji=p.emoji, description=p.about,
                                          value=key, default=key == page)
                     for key, p in pages.items()]))

    @classmethod
    async def from_custom_id(cls, interaction, item, match) -> 'MenuSelect':
        return cls(match['page'], int(match['player']), interaction.user.id)

    async def callback(self, interaction: discord.Interaction) -> None:
        page = ((interaction.data or {}).get('values') or ['stats'])[0]
        me = interaction.user.id
        # A page there is only for oneself is about oneself, and so is "mine".
        player = self.player if page in THEIRS and page != 'mine' else me
        await interaction.client.get_cog('MenuCommands').turn(
            interaction, Place('stats' if page == 'mine' else page, player or me))


class PersonSelect(discord.ui.DynamicItem[discord.ui.UserSelect], template=r'shooty:menu:who'):
    """Shows somebody else's stats."""

    def __init__(self) -> None:
        super().__init__(discord.ui.UserSelect(
            custom_id="shooty:menu:who", placeholder="Look up somebody else"))

    @classmethod
    async def from_custom_id(cls, interaction, item, match) -> 'PersonSelect':
        return cls()

    async def callback(self, interaction: discord.Interaction) -> None:
        values = (interaction.data or {}).get('values') or [interaction.user.id]
        await interaction.client.get_cog('MenuCommands').turn(
            interaction, Place('stats', int(values[0])))


class PostButton(discord.ui.DynamicItem[discord.ui.Button],
                 template=r'shooty:post:(?P<page>\w+):(?P<player>\d+):(?P<state>.*)'):
    """Posts the card for everyone, the way it looks."""

    def __init__(self, place: Place) -> None:
        self.place = place
        super().__init__(discord.ui.Button(
            label="Post", emoji="📣", style=discord.ButtonStyle.secondary,
            custom_id=f"shooty:post:{place.page}:{place.player}:{place.state}"))

    @classmethod
    async def from_custom_id(cls, interaction, item, match) -> 'PostButton':
        return cls(Place(match['page'], int(match['player']), match['state']))

    async def callback(self, interaction: discord.Interaction) -> None:
        await interaction.client.get_cog('MenuCommands').publish(interaction, self.place)


class MenuButton(discord.ui.DynamicItem[discord.ui.Button], template=r'shooty:menu:open'):
    """Under what the bot posts for everyone: opens the menu for whoever presses it."""

    def __init__(self) -> None:
        super().__init__(discord.ui.Button(
            label="My stats", emoji="📊", style=discord.ButtonStyle.secondary,
            custom_id="shooty:menu:open"))

    @classmethod
    async def from_custom_id(cls, interaction, item, match) -> 'MenuButton':
        return cls()

    async def callback(self, interaction: discord.Interaction) -> None:
        await interaction.client.get_cog('MenuCommands').open(
            interaction, Place('stats', interaction.user.id))


class FaceoffButton(discord.ui.DynamicItem[discord.ui.Button],
                    template=r'shooty:faceoff:open:(?P<games>\w+):(?P<match>[\w-]{1,48})'):
    """Where the players of a match or a night are known: asks whoever presses it which of
    them to compare (``faceoff_view``). ``games`` is ``faceoff.NIGHT`` or ``MATCH``."""

    def __init__(self, games: str, match_id: str) -> None:
        self.games, self.match_id = games, match_id
        super().__init__(discord.ui.Button(
            label="Face-off", emoji="⚔️", style=discord.ButtonStyle.secondary,
            custom_id=f"shooty:faceoff:open:{games}:{match_id}"))

    @classmethod
    async def from_custom_id(cls, interaction, item, match) -> 'FaceoffButton':
        return cls(match['games'], match['match'])

    async def callback(self, interaction: discord.Interaction) -> None:
        await interaction.client.get_cog('FaceoffCommands').ask(
            interaction, self.games, self.match_id)


DYNAMIC_ITEMS = (MenuSelect, PersonSelect, PostButton, MenuButton, FaceoffButton)


def menu_opener(words: str) -> discord.ui.LayoutView:
    """What a typed command is answered with, which can't be in private."""
    view = discord.ui.LayoutView(timeout=None)
    view.add_item(discord.ui.TextDisplay(words))
    view.add_item(discord.ui.ActionRow(MenuButton()))
    return view


def attach(built: Built, viewer: int) -> Built:
    """Put the menu under a card only ``viewer`` sees, if it is one of the pages."""
    view, _ = built
    place: Optional[Place] = getattr(view, 'place', None)
    if place is None:
        return built
    view.add_item(discord.ui.ActionRow(MenuSelect(place.page, place.player, viewer)))
    if place.page == 'stats':
        view.add_item(discord.ui.ActionRow(PersonSelect()))
    if place.state is not None:
        view.add_item(discord.ui.ActionRow(PostButton(place)))
    return built

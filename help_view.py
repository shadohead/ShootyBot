"""``/shootyhelp``: one card with a dropdown to move between topics."""

from typing import NamedTuple, Optional

import discord

_ACCENT = 0xFF4655


class Topic(NamedTuple):
    label: str
    emoji: str
    summary: str
    body: str


TOPICS = {
    'all': Topic("Everything", "🤖", "The commands you'll use most", """\
**🎯 Sessions**
`/st` - Start a Fresh Shooty Session (FSS™)
`/sts` - Show the queue
`/stm` - Mention everyone in the party
`/stplus <number>` - Bring guests
`/shootytime <time>` - Start a session with a time on it
`/stend` - End the session and post the recap
`/shootyrestore` - Bring back the previous party

**👥 Party**
`/shootysize <number>` - Set the party size
`/shootykick <name>` - Remove someone from the queue
`/shootyclear` - Empty the queue

**🎮 Valorant**
`/shootylink <username> <tag>` - Link your account
`/shootystats` · `/shootystatsdetailed` · `/shootyrank`
`/shootytrends` · `/shootyinsights` · `/shootystack`
`/shootycompare` · `/shootyleaderboard` · `/shootywho`

**⚙️ Channel**
`/shootysetup` - Role, voice channel, game and size in one place
`/shootylfg` · `/shootybeacon <message>` - Other servers' queues"""),
    'party': Topic("The party card", "🎉", "What every button on the queue does", """\
**👍 I'm in** - You'll play with any party size
**5️⃣ Full stack only** - You're in only if the party fills up
**✅ Ready** - Mark yourself ready. Press again to undo
**👋 Leave** - Drop out. Your guests leave with you
**+1 guest** - Bring someone who isn't on Discord
**📣 Ping** - Mention everyone in the queue
**🔄 Bump** - Move the queue to the bottom of the chat
**⚙️ More** - Guests, party size, a start time, removing people, clearing and ending

**Reading the card**
🟩 in · 🟦 in for a full stack only · ⬜ open
✅ ready · 🔊 in a voice channel
**3(5)/5** means 3 are in, 5 counting full stack only

-# Reactions still work too: react with 👍, 5️⃣, ✅, 🔄 or 📣 on the queue, and remove yours to leave."""),
    'valorant': Topic("Valorant", "🎯", "Accounts, stats, charts and matches", """\
**🔗 Accounts**
`/shootylink <username> <tag>` - Link and verify an account
`/shootymanuallink <username> <tag>` - Link without verification
`/shootyaddalt <username> <tag>` - Add an alternate account
`/shootylist [member]` - List linked accounts
`/shootyprimary` · `/shootyremove` - Pick from your accounts
`/shootyunlink` - Unlink your account

**📊 Stats**
`/shootystats [member]` - Session stats
`/shootystatsdetailed [member] [account]` - Full match analysis
`/shootyrank [member] [account]` - Rank, RR and last game's change
`/shootycompare <player1> [player2]` - Head to head
`/shootyfun [member]` - Fun stats and achievements
`/shootyleaderboard [stat]` · `/shootyweaponstats <weapon>` - Server rankings
`/shootystatshelp` - What every stat and badge means

**📈 Charts**
`/shootytrends [member] [stat] [mode]` - How a stat is moving
`/shootyinsights [member] [view]` - What goes with winning
`/shootystack [players] [view]` - How your stack does together

**🎮 Matches**
`/shootywho` - Who's playing now
`/shootylastmatch [member]` - The latest match
`/shootyhistory [limit]` - This channel's sessions
`/shootyinfo` - API status

-# Right-click someone, then Apps, to see their stats, rank, trends or a comparison privately."""),
    'admin': Topic("Admin", "⚙️", "Channel setup and bot management", """\
**🏠 This channel** (needs Manage Channels)
`/shootysetup` - Set everything below from one panel
`/shootysetrole <role>` - Role to ping for sessions
`/shootysetgame <name>` - Game name for cross-server LFG
`/shootysetvoice [channel]` - Voice channel for the card's Join button and the bot's status

**🌐 Across servers**
`/shootylfg` - Everyone queued for the same game
`/shootybeacon <message>` - Message the other channels playing it

**🎯 Match tracking** (administrators)
`/shootymatchtracker <start, stop or status>`

**🔧 Bot management** (typed commands only)
`$shootysync` - Sync slash commands to this server
`$shootysyncglobal` - Sync slash commands everywhere
`$shootycheck` - Bot status and loaded commands"""),
}

_ALIASES = {
    'main': 'all',
    'val': 'valorant', 'valorant-commands': 'valorant',
    'administration': 'admin', 'config': 'admin',
    'reactions': 'party', 'emojis': 'party', 'controls': 'party', 'buttons': 'party',
}


def resolve_topic(text: Optional[str]) -> Optional[str]:
    """The topic key for a typed category, or None when there is no such one."""
    wanted = (text or 'all').strip().lower()
    wanted = _ALIASES.get(wanted, wanted)
    return wanted if wanted in TOPICS else None


class HelpSelect(discord.ui.DynamicItem[discord.ui.Select], template=r'shooty:help'):
    def __init__(self, topic: str = 'all', item: Optional[discord.ui.Select] = None) -> None:
        super().__init__(item or discord.ui.Select(
            custom_id="shooty:help",
            options=[discord.SelectOption(label=t.label, value=key, emoji=t.emoji,
                                          description=t.summary, default=(key == topic))
                     for key, t in TOPICS.items()]))

    @classmethod
    async def from_custom_id(cls, interaction, item, match) -> 'HelpSelect':
        return cls(item=item)

    async def callback(self, interaction: discord.Interaction) -> None:
        topic = resolve_topic(self.item.values[0] if self.item.values else None) or 'all'
        await interaction.response.edit_message(view=help_layout(topic))


DYNAMIC_ITEMS = (HelpSelect,)


def help_layout(topic: str) -> discord.ui.LayoutView:
    chosen = TOPICS[topic]
    view = discord.ui.LayoutView(timeout=None)
    view.add_item(discord.ui.Container(
        discord.ui.TextDisplay(f"## {chosen.emoji} {chosen.label}"),
        discord.ui.TextDisplay(chosen.body),
        discord.ui.Separator(),
        discord.ui.ActionRow(HelpSelect(topic)),
        discord.ui.TextDisplay("-# Commands work with a slash, and most with `$` too."),
        accent_colour=_ACCENT))
    return view

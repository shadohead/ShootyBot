"""What the bot does by itself, and what is left to know: a page of the menu."""

import discord

from menu import Built, Place
from replay_view import _card

_TEXT = ("### ❓ How it works", """\
**By itself**
📋 After every ranked match two or more of you played: a card, the rounds worth \
watching, and a video of every round
📊 When you're done for the night: how the whole session went
🎯 In both, who beat their usual and who reached a goal
🎆 On New Year's Day: the year you had""", """\
**The queue**
`/st` starts one and pings the role, `/st 8:30 PM` for later
👍 I'm in · 5️⃣ only if we full stack · 🔄 post it again · 📣 mention everyone
`/stsettings` has guests, party size, start time, removing people and ending it
-# **3**(5)**/5** is 3 in, 5 with those who only full stack. **Bold** is in voice.""", """\
**Who was better?**
`/faceoff` puts two to five of you against each other, in everything or in one stat

**Everything else**
`/shooty`, or a button under any recap. Only you see it, until you press 📣 Post.
-# Right-click somebody, then Apps, for their stats. `/shootysetup` says what this \
channel is for, and has its role and voice channel.""")


async def build_help() -> Built:
    items = [discord.ui.TextDisplay(_TEXT[0])]
    for text in _TEXT[1:]:
        items += [discord.ui.TextDisplay(text), discord.ui.Separator()]
    view = _card(*items[:-1])
    view.place = Place('help')
    return view, []

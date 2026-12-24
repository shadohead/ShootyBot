# ShootyBot

A Discord bot for getting a Valorant stack together, plus a stats site built from the same match data.

- **Queue**: `/st` posts a queue that people join with a tap, and `/st 8:30 PM` opens one with a start time.
- **Match recaps**: when a match ends, three pictures tell it at a glance: the score and every round, the squad with their numbers, openings and trades and who ranked up, and everyone's agent with two accolades, each with its own icon.
  Its **Match stats** button opens a private page with the scoreboard, who beat whom, how the match swung, and who backed up whom.
- **Session recaps**: when everyone is done for the night, a picture of it follows by itself: every match, everyone's totals with an arrow where they were far from their usual, what stood out, and what it did to their rank.
  The best moments of the night join it as one short video: aces, clutches, many kills at once and last-second defuses, up close and with sound.
- **The year**: on New Year's Day the squad's year follows by itself: every night they played, their maps, duos and records, what nobody asked for, and two titles for everyone.
  **My year** under it shows whoever presses it their own.
- **Coaching**: **My review** under a recap scores the match against the player's own last 100 games, names what went best and worst, and offers up to three rounds to watch again.
  It also shows on the map where the player keeps dying, once that is clearly more than luck, with the rounds it happened in.
  A player can pick a stat to work on, and hears after 20 ranked games whether it really improved or was just luck.
  The recaps say who was far above or below their usual, how each goal stands, and who reached one.
- **Round videos**: every round of a match like a broadcast for the whole stack: the minimap with players alive, buys, a kill feed, and trades, untraded deaths, 1v1s and thrown leads marked.
  After each match all of them go in a thread on the recap to scroll through, and the play of the match and the lost round that turned the most are posted under it.
  **All rounds** under any recap leads to its thread, and opens one for a match that has none.
  Videos of past matches are made in quiet times, so they are there at once.
  Videos need `ffmpeg` on the host.
  They have the game's sounds: the gun behind each kill, chimes that climb with a player's kills, the spike and the announcer.
- **Face-offs**: `/faceoff` settles who was better, for two to five players, in everything or in one stat, over the last night they all played, the last match, the last 20 games or all time.
  There is also a button for it under a session's recap and on a match's stats page.
- **Maps**: **Our maps** in the menu says where to plant, which spots to fight from and where to be careful, on each side of every map the squad plays, and puts where everybody dies early next to where the squad does.
  **Map** on a match's stats page sets what came of every plant next to how often everybody wins it.
  When two or more of the squad start a match, a short version for its map is posted by itself, and goes away when the recap comes.
  For that, one of them has to have their Riot account linked in Discord's own settings, under Connections.
  What everybody does comes from [vstats.gg](https://www.vstats.gg), a few files a day.
- **Everything else**: `/shooty`, or a button under any recap, opens a private menu: stats, games, maps, goal, trends, what goes with winning, the stack, the leaderboard, past sessions, the year and linked accounts.
  Only whoever opened it sees it, until they press **Post**.
- **Stats site**: the same numbers as a navigable site on GitHub Pages (see below).

There are five commands: `/st`, `/stsettings` for the queue that is open, `/shooty`, `/faceoff`, and `/shootysetup` for what a channel is for, its ping role, voice channel and party size.
The queue works the same for League of Legends or the gym, and everything about Valorant stays out of those channels.
Right-clicking a member and opening **Apps** shows their stats privately.

## Setup

You need Python 3.9 or newer and a Discord bot application ([discord.py's guide](https://discordpy.readthedocs.io/en/stable/intro.html) walks through creating one).

```bash
pip install -r requirements.txt
cp .env.example .env    # then fill in BOT_TOKEN and HENRIK_API_KEY
python3 bot.py
```

`.env.example` documents every setting.
The Henrik API key comes from [docs.henrikdev.xyz](https://docs.henrikdev.xyz).
In the recap channel the bot needs **Attach Files** for pictures and videos, and **Create Public Threads** and **Send Messages in Threads** for the thread with every round.
Without them the recap still comes, in words or without the thread.

## Stats site

`site/` is a static Svelte site with a page for the squad, one per player, one for stacks, and one explaining the numbers.
A GitHub Actions workflow (`.github/workflows/site.yml`) rebuilds it every three hours: it asks Henrik for the roster's new matches, exports them as JSON, and publishes to GitHub Pages.
The machine that runs the bot is not involved.

One-time setup:

1. In the repository's settings, set **Pages > Source** to **GitHub Actions**.
2. Add the Henrik key as the secret `HENRIK_API_KEY`.
3. Say who is on the site, either by committing `site/roster.json` or by setting the repository variable `SHOOTY_ROSTER` to the same JSON:

   ```json
   [
     "SoloPlayer#NA1",
     {"name": "Shown name", "accounts": ["Main#NA1", "Alt#tag"]}
   ]
   ```

4. Run the **Stats site** workflow once from the Actions tab.

Everyone on the roster has their stats and Riot ID published, so ask first.

After that, players can be added from the "Add a player" form on the site's squad page.
It opens a prefilled GitHub issue; when someone with write access to the repository files it, or adds the `approved` label to someone else's, a workflow checks the Riot ID with Henrik, adds it to `site/roster.json` and rebuilds the site.

To work on the site locally:

```bash
SHOOTY_ROSTER='["Name#tag"]' python3 site_export.py --out site/static/data
```

```bash
cd site && pnpm install && pnpm dev
```

## Development

```bash
pytest -q --no-cov -n 8
```

```bash
cd site && pnpm run check && pnpm run test
```

`CLAUDE.md` is the detailed guide to the architecture, the Henrik API usage rules and how each stat is computed.

## Deployment

Production runs under launchd on a Mac.
With `.env` in place, this installs the bot and an update check every minute for the current user.
A new version of main is tested first, waits for a session in progress to finish, and is taken back if the bot doesn't start on it:

```bash
./setup_launchd.sh
```

It runs under systemd on a Linux host such as a Raspberry Pi.

```bash
sudo ./setup_pi_env.sh
```

```bash
sudo ./setup_systemd.sh
```

This installs `shootybot.service`, which keeps the bot running, and `shootybot-update.timer`, which checks for updates every 15 minutes and waits for a session in progress to finish.
Logs are in `journalctl -u shootybot.service`, and the unit templates are in `deploy/`.

## Legal

ShootyBot was created under Riot Games' "Legal Jibber Jabber" policy using assets owned by Riot Games.
Riot Games does not endorse or sponsor this project.

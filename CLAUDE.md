# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Overview

ShootyBot is a Discord bot for managing gaming sessions and party formation. It helps users organize groups for multiplayer games by tracking who wants to play and managing party sizes, and it recaps the matches they play.

## Architecture

The bot follows a clean, modular architecture:

- **bot.py**: Main entry point that loads cogs and handles Discord events
- **config.py**: All configuration, emojis, and message templates in one place
- **database.py**: SQLite database layer optimized for Raspberry Pi with ACID compliance
- **context_manager.py**: State management with database persistence
- **data_manager.py**: Players with their linked accounts, and queue sessions, as the rest of the bot sees them
- **commands/**: Command cogs: the queue (`session_commands.py`, `party_commands.py`), `/shootysetup` (`admin_commands.py`), `/faceoff` (`faceoff_commands.py`) and the menu (`menu_commands.py`, see "Commands and the Menu")
- **menu.py / games_view.py / accounts_view.py / help_view.py**: The menu under every private card, and the pages for a player's games, their linked accounts and how it all works
- **queue_view.py**: The private settings panel that `/stsettings` opens (see "The Queue")
- **handlers/**: The queue's post and its reactions (`reaction_handler.py`), its text (`message_formatter.py`), its settings panel (`queue_controls.py`) and start times (`schedule.py`); also the background sync of the match history (`history_sync.py`) and of videos and threads (`replay_jobs.py`), and posting the year (`year_recaps.py`)
- **setup_view.py / valorant_view.py**: The `/shootysetup` panel and the account link form
- **valorant_client.py**: Henrik API integration, account linking, and the stat line of each player in a match
- **channel_game.py**: Which channels are for Valorant (see "Valorant and Everything Else")
- **match_tracker.py**: Asks about the queues' players and finds their finished matches
- **match_squad.py / match_recap.py / recap_message.py / recap_posts.py / rank_ups.py**: Who of a match is ours, the recap's message, where it goes, and who ranked up (see "Match Recap and Match Page")
- **trends.py / trend_chart.py / trend_view.py**: Stat trend maths, chart rendering and the interactive trends page
- **match_backfill.py / match_failures.py**: The background analysis of past games, and the matches it has given up on (see "Past Games")
- **match_facts.py / match_awards.py / award_rules.py / award_player.py / award_squad.py / records.py / record_history.py / award_icons.py / match_card.py / round_strip.py / highlights.py / card_art.py / match_page.py / match_view.py**: The pictures on a match recap and the match page behind its button (see "Match Recap and Match Page")
- **win_chance.py**: How likely a team is to win a round at every moment, and the play of the match (see "Match Recap and Match Page" and docs/win-chance.md)
- **palette.py**: The colours of every picture, chart and video (see "Match Recap and Match Page")
- **canvas.py**: What every card is drawn on, with more pixels than it is laid out in, and the corners and headings they share (see "Match Recap and Match Page")
- **player_facts.py / player_card.py / player_view.py**: The stats page and the leaderboard (see "Player Card and Leaderboard")
- **faceoff.py / faceoff_lines.py / faceoff_card.py / faceoff_view.py**: Two to five players against each other, by every stat or by one (see "Face-Off")
- **sessions.py / session_card.py / session_view.py / night_recaps.py**: The recap of a night, the list of past ones, and posting it by itself (see "Session Recap")
- **reel_moments.py / reel_video.py / night_reel.py**: The best moments of a night as one video in its recap (see "Reel of the Night")
- **year.py / year_card.py / year_view.py / handlers/year_recaps.py**: The year of a server and of each player, and posting it on New Year's Day (see "The Year")
- **round_replay.py / replay_chart.py / replay_video.py**: A match's rounds as videos on the minimap (see "Round Replays")
- **round_picks.py**: Which rounds are worth watching, and the headline of each (see "Every Round's Video")
- **replay_studio.py / replay_worker.py / replay_library.py / replay_posts.py / replay_filler.py**: Making every round's video in the background, keeping them on disk and posting them in the match's thread (see "Every Round's Video")
- **stage/ and stage_*.py**: Rounds and reels in 3D, through the players' eyes (see "Rounds in 3D")
- **replay_inbox.py / replay_renew.py / helper/send-replays.ps1**: Taking in the game's own replay files, and showing matches as they really were (see "Replay Files")
- **presence_notes.py / handlers/presence_recorder.py**: Notes how Discord shows a running Valorant (see "What Discord Shows of a Game")
- **live_game.py / live_store.py / live_view.py / handlers/live_matches.py**: The brief of a map when a match on it starts (see "When a Match Starts")
- **coach.py / coach_view.py / coach_recap.py**: Match reviews, goals and the coach's lines on a recap (see "Coaching")
- **death_spots.py / death_map.py / map_scene.py / death_view.py / maps_view.py**: Where a player keeps dying on a map (see "Where a Player Keeps Dying")
- **vstats.py / map_facts.py / map_card.py / map_brief.py / our_maps_view.py / ability_use.py / handlers/map_numbers.py**: What everybody's games say about a map next to how the squad plays it (see "What to Do on a Map")
- **site_export.py / site/**: The stats site on GitHub Pages and the exporter that feeds it (see "Stats Site")

## Development Commands

```bash
# Install dependencies
pip install -r requirements.txt

# Run the bot (development)
python3 bot.py  # Linux/Mac
py -3 .\bot.py  # Windows

# Production on a Mac: installs the bot + an update check every minute as launchd agents
./setup_launchd.sh
launchctl kickstart -k gui/$(id -u)/com.shootybot.bot   # restart it by hand
tail -f bot.log update.log

# On a Linux host: systemd, installs the bot service + every-15-min update timer
sudo ./setup_systemd.sh           # (re)install units; also activates a new update cadence

# Run in production (legacy screen path)
./run_python_script.sh

# CI/CD Auto-Update & Monitoring Commands
./setup_auto_update.sh            # Legacy cron: auto-start, monitoring & 15-min updates
./run_python_script.sh --start         # Start bot manually
./run_python_script.sh --monitor       # Run health check manually
./run_python_script.sh --force-update  # Force immediate update check
./run_python_script.sh --check-only    # Check for updates without applying
tail -f monitor.log                # Monitor health check logs
tail -f update.log                 # Monitor auto-update logs
tail -f cron.log                   # Monitor cron execution logs

# Run tests
pytest -q --no-cov -n 8          # Run all tests side by side, in about 20 seconds
pytest                           # Run all tests one by one, with coverage
pytest --cov=. --cov-report=html  # Run with coverage report
pytest tests/unit/test_*.py -v    # Run specific test files

# Test database system
pytest --no-cov tests/unit/test_database.py tests/unit/test_data_manager.py
```

## Testing

**Comprehensive test suite available** (1,100+ tests):

### Test Commands:
```bash
# Run all tests with coverage
pytest --cov=. --cov-report=html

# Run specific test modules
pytest tests/unit/test_valorant_client.py -v      # API integration tests
pytest tests/e2e -v                               # The real bot against a local fake Discord
pytest tests/unit/handlers -v                    # Reactions, queue text, settings panel, schedules

# Test individual components
pytest tests/unit/test_data_manager.py -v        # Data persistence tests
```

### Test Coverage:
- **tests/e2e/**: runs the real client, cogs and SQLite against `fake_discord.py`, a local REST and gateway server.
  It rejects what Discord rejects (Components V2 rules, duplicate custom ids, a second response to one interaction), and the `server` fixture fails a test on any rejection.
  Add a step here whenever a control or command that posts a card changes.

### Manual Testing:
For features not covered by unit tests:
1. Run the bot locally with a test Discord server
2. Test Discord UI interactions (reactions, slash commands)
3. Verify cross-server webhook functionality
4. Test real-time Valorant API integration

## Key Implementation Details

### Discord Integration:
- **Few commands**: four in the slash menu, everything else posts itself or is a page of the menu (see "Commands and the Menu")
- **Cog architecture**: Commands organized in separate cog files with `setup()` functions
- **Emoji reactions**: `/st` posts a plain message and the bot reacts to it with 👍 5️⃣ 🔄 📣, which people tap (see "The Queue")
- **State management**: Per-channel context in `shooty_context_dict`

### Data Management:
- **SQLite database**: ACID-compliant database with WAL mode for better concurrency
- **Raspberry Pi optimized**: Database configuration tuned for Pi's ARM architecture and SD card I/O
- **Session tracking**: Comprehensive session statistics and participant history
- **User profiles**: Multi-account Valorant linking
- **Auto-backup**: State backup/restore functionality for error recovery

### External APIs:
- **Henrik API**: Valorant account info, match history, and statistics
- **Rate limiting**: Proper handling of API rate limits and authentication
- **Real-time data**: Live Valorant activity detection via Discord presence

### Performance:
- **Concurrent operations**: Async/await patterns throughout
- **Efficient state**: Minimal memory footprint with lazy loading
- **Batch operations**: Bulk user operations where possible

## Configuration

**Option 1 (Recommended)**: Create a `.env` file (copy from `.env.example`):
```
BOT_TOKEN=your_discord_bot_token
SHOOTY_ROLE_CODE=<@&your_role_id>
HENRIK_API_KEY=your_henrik_key_here  # Optional - for higher rate limits
LOG_LEVEL=INFO
```

**Option 2**: Set environment variables directly
**Option 3**: Use the legacy `DiscordConfig.py` file (copy from `example.DiscordConfig.py`)

The bot will check for configuration in this order: `.env` file → environment variables → `DiscordConfig.py`

## Production Host (a Mac)

Production runs on an always-on Mac from a clone of its own that nobody edits; development happens in other checkouts.
It moved there from a Raspberry Pi 3 B+ on 2026-12-22, because a round video took 47 s on the Pi at best and takes 2 s here.

- **`setup_launchd.sh`** installs two agents of the logged-in user from `deploy/`: `com.shootybot.bot` and `com.shootybot.update`.
  Run it again by hand after either plist changed; the updater only logs that it is needed, because it can't replace itself.
- **Every merge to main goes live within about a minute**, after the tests have passed there.
  See "Update cadence (launchd on the Mac)".
- **launchd relaunches a bot that exits, and the updater restarts one that is stuck** (`.bot_health` older than 15 minutes).
- **The bot holds a `caffeinate` assertion**, so the Mac doesn't fall asleep under it.
- **Agents start at login, not at boot.**
  After a restart or a power cut the bot is down until somebody logs in.
- **This computer runs other things.**
  Never stop a process by name here, and never assume a `bot.py` is ours: `bot.other_instance` and `runs_the_bot` both compare folders.
- **Only one machine may run the bot.**
  Two with the same token both answer everything.
- **The Pi is a switched-off standby**: its services are disabled and its cron jobs removed, but its folder, `.env` and an older database are still there.
  To go back, `launchctl bootout` both agents, copy `data/` to the Pi without `data/replay_videos`, then run `sudo ./setup_systemd.sh pi` there.
  So keep the code working on it: Python 3.9, `ffmpeg` 4.3 and little memory.

## Raspberry Pi Host Environment (Standby)

The standby is a low-RAM Raspberry Pi (~921 MiB) on **Raspberry Pi OS Bullseye (glibc 2.31)**. Provision the host with **`setup_pi_env.sh`** (idempotent): `sudo ./setup_pi_env.sh`, then `sudo systemctl restart shootybot.service`.

**The non-negotiable rule: the Pi must NEVER compile a Python dependency from source.** Building a native package (numpy/matplotlib/contourpy) exhausts memory → kernel OOM-killer hangs the entire box → it needs a physical power-cycle. This took the bot fully down on 2026-06-15 (an auto-update pulled `matplotlib`/`numpy` and the source build OOM-froze the Pi).

`setup_pi_env.sh` enforces two things that keep all deps as prebuilt wheels:

1. **`/etc/pip.conf`** points at **piwheels** (`extra-index-url=https://www.piwheels.org/simple`) with `prefer-binary=true` and `only-binary=numpy,scipy,pandas,matplotlib,contourpy,kiwisolver,pillow,fonttools`. The `only-binary` list makes pip **error loudly instead of compiling** those heavy packages.
2. **The venv is built on Bullseye's native Python 3.9** (`python3 -m venv venv`), **NOT 3.11**. piwheels' `cp311` wheels are built on Bookworm (glibc 2.34+) and fail to import on Bullseye (`GLIBC_2.34 not found`) — which is what forces the source builds. On 3.9, pip auto-resolves to the newest 3.9-compatible versions (matplotlib 3.9.x / numpy 2.0.x), all as wheels. The codebase is verified 3.9-safe (no `match`/`case`, no PEP 604 runtime unions).

Also: numpy's piwheels wheel links system OpenBLAS — `setup_pi_env.sh` installs `libopenblas0 libgfortran5`. Swap is raised to 1 GB as an OOM safety net.

**Gotcha:** if charts stop rendering, check `venv/bin/python` is still 3.9, because a stray `python3.11 -m venv` reintroduces the glibc problem.
matplotlib imports are guarded (`chart_runtime.warm_up`), so a broken matplotlib only costs the stats charts; it never crashes the bot, and the match recap is drawn with Pillow and doesn't need it.

## Auto-Update & Crash-Safe Sessions

ShootyBot self-updates from GitHub and survives restarts without losing an
in-progress session.

- **The bot may restart at any moment, also in the middle of a session or a match, and that must lose nothing.**
  This is a requirement for every feature: whatever it needs later goes into the database before anybody sees a result, and what was cut short is taken up again after the start.
  Give a new feature an end-to-end test that leaves `launch()` halfway and enters it again, like `test_a_restart_in_the_middle_of_a_session_loses_nothing`.
  A background task that somebody is waiting for needs a row in the database that says so, as `recap_work` does for what follows a recap.
- **An update therefore never waits for a session to end.**
  The bot is away for about ten seconds, and a match that ends meanwhile is found by the first check afterwards.

### Update cadence (launchd on the Mac)
- `com.shootybot.update` runs `deploy/update_mac.sh` every minute, and it does nothing unless launchd runs the bot from the script's own folder.
- **A new version is tested first**, in a temporary copy without the bot's keys or data.
  That takes about a minute, and what fails is run once more by itself in case the Mac was only too busy.
  Both launchd agents need their `ProcessType`: launchd throttles a job without one, and with builds running the tests then took over ten minutes.
  A version that fails both times is left alone for an hour, or until there is a newer one.
- **A time limit in a test only ends a hang.** Make it far longer than the work takes on a quiet machine.
  `test.log` has the details, and `rm .update_rejected` retries at once.
- **A version the bot doesn't come up on is taken back**: the bot has 2 minutes to write `.active_session`, which it does once connected.
  If the previous version doesn't come up either, Discord is to blame and the new one is tried again after an hour.
- **Each version of `requirements.txt` has its own packages** in `venvs/`, and `venv` points at the ones in use.
  So the new ones are installed and tested before the bot gets them, and going back needs no installing.
- Changes the bot doesn't run (`NOT_THE_BOT`: docs, the site, tests) are pulled without tests or a restart.
- `update.log` only gets a line when something happens.
  It and `bot.log` are cut back when they pass 20 MB, since launchd never rotates them.
  `shooty_bot.log`, the bot's own copy of the same lines, starts over at 10 MB and keeps one older file.

### Checks on GitHub
- `.github/workflows/tests.yml` runs the tests on Python 3.12 and 3.9 and the lint (`ruff.toml`) for every pull request and every push to main.
- **Never add the Mac as a self-hosted runner.**
  This repository is public, so a stranger's pull request could then run code on it.
- **Tests never see the bot's keys or data** (`tests/conftest.py`), also when they run beside a live bot.
- **Test names must be the same in every process**, or `pytest -n` refuses to start: give a parameter an `id` when it holds a time or anything random.

### Update cadence (systemd)
- **`deploy/shootybot-update.timer`** fires **every 15 minutes** (`OnCalendar=*:0/15`)
  → `shootybot-update.service` → `run_python_script.sh --force-update`. (The
  legacy non-systemd path in `setup_auto_update.sh` installs equivalent
  `*/15` cron jobs.)
- **`apply_updates()`** in `run_python_script.sh`:
  1. `git pull`, then **self-deploy**: if the pull changed `deploy/` or
     `setup_systemd.sh`, reinstall the units (`sudo -n ./setup_systemd.sh <owner>`).
  2. Restart systemd-aware: `sudo -n systemctl restart shootybot.service`, falling
     back to signaling the process (systemd `Restart=` relaunches it), then to the
     legacy screen path.
- **Drift self-heal** — `ensure_systemd_units_current()` runs on every
  `--force-update` and reinstalls units when the installed timer differs from the
  repo's (this is how the 5 AM→15 min change converges on its own after the older
  updater first pulls it). **Bootstrap:** to activate a *new cadence* instantly
  (instead of waiting for the next self-heal run), run once: `sudo ./setup_systemd.sh`.
  Reinstalling units does NOT restart the bot, so it's safe mid-session.
- **What counts as "in progress"** (`MatchTracker.is_stack_in_progress`): a stack
  queued for Valorant where someone has it open, or a game was detected within
  `ACTIVITY_WINDOW_HOURS`. Only background work asks (the analysis of past matches,
  and round videos on a small machine), to stay out of the way.
  It never delays an update and never ends a session.
  Open queues remain saved until a session or party command changes them, or they are done playing.
- **Tracker state is per session**: `MatchTracker.reset_stack_tracking()` wipes a
  channel's `has_played`/`last_activity` (memory + `stack_state` row) on every new
  `/st` and whenever a stack ends. On startup, `stack_state` rows are only loaded
  for stacks rebuilt from reactions. A leftover row once auto-ended a fresh `/st`
  44s after it was posted ("inactivity after 17h").
- Privilege: the update service runs as the bot user; `sudo -n` is used
  best-effort. Without passwordless sudo it logs the one command to run by hand;
  the process-signal restart fallback needs no sudo.

### Commands and the Menu

There were about forty commands, and the people using the bot found that far too many.
Now the slash menu has `/st`, `/stsettings`, `/shooty`, `/faceoff` and `/shootysetup`, and right-clicking a member has **Shooty stats**.

- **What is worth seeing is posted by itself**: match recaps with their rounds, the recap of a night, and the year.
  Everything else is a page only its reader sees, so it can't clutter a channel.
  Before adding a command, add it to a recap or make it a page (`menu.OWN`, `menu.THEIRS` and `MenuCommands.page`).
  `/faceoff` is one because the owner asked for it: it takes names, and its answer is for the channel.
- **A card is a page when its view has a `place`** (`menu.Place`).
  `trend_view.show` and `privately` put the menu under it whenever only one person sees it, and never under a card in a channel.
- **`Place.state` is what is chosen on the card**, so that 📣 **Post** posts it the way it looks.
  None means there is nothing to post, and so there is no button.
- **The menu's custom ids hold the whole place** (`shooty:menu:to:<page>:<player>`, `shooty:post:<page>:<player>:<state>`), so it outlives restarts.
  Discord allows 100 characters, and the insights page needs 94 of them.
- **A typed `$shooty...` or `$st...` command that is gone answers with a button that opens the menu.**
  Nothing typed can be answered in private.
  The queue's own typed commands (`$sts`, `$stm`, `$stend`, `$stplus`, `$shootykick`, ...) still work; they are `commands.command`, so they aren't in the slash menu.
- **Somebody without a linked account is asked where it matters**: a recap has a link button only when somebody in the players' queue or voice channel has none (`match_squad.someone_to_link`).
  Strangers on the team are no reason to ask.
- **An alternate account never replaces the main one** (`accounts_view.link`), and PUUIDs and account names never go into a custom id.

### The Queue (`/st`)

- **Keep it a plain message: the count, the names on one line, and four reactions, 👍 5️⃣ 🔄 📣.**
  Version 3.0.0 made it a boxed card with labelled buttons, a tagline and a coloured bar; the people using it found that bigger and more burdensome, so it was undone.
- **The controls are reactions, not buttons.** Versions 3.1 and 3.2 had buttons, and people asked for the reactions back.
  Discord shows someone's own reaction at once, so nobody waits for the bot, and one made while the bot is slow or restarting is caught up later.
  A button press shows nothing until the bot answers, and is lost after 3 seconds.
  The other side of that: a tap always looks like it worked, so a post that moved or ended loses its reactions (`_withdraw_reactions`).
- **Adding 👍 or 5️⃣ joins or switches, taking it off leaves.**
  Whoever started the queue, and everyone after 🔄, is in it without a 👍 of their own on the post.
  So a 5️⃣ from somebody with no 👍 there switches them, and only somebody whose own 👍 is there stays with it.
- **The bot's status counts each person once, and only in open queues** (`ShootyContext.is_open`).
  A queue nobody used for `OPEN_HOURS`, or whose post was deleted, is kept but not counted: it once said 17 when 7 people were waiting.
- **Undo brings people back and takes nobody out** (`restore_state`): whoever joined since stays.
- **Never ask a queued user for their presence or voice.**
  A reaction comes with a copy of the member that never changes again, so ask the server's own (`guild.get_member`).
- **The bot adds its reactions in the background** (`offer_reactions`), because Discord takes about a second for four and `/st` shouldn't wait.
  Without the right to react the queue still works for anyone who adds an emoji by hand.
- **A reaction is one request: the edit.** Use `get_partial_message`, never `fetch_message`, to edit the queue.
  Changes are made and saved under the party lock and drawn after it, so several people reacting at once share an edit (`update_party_message`).
- **There is no ready state.** A name is bold when that person is in a voice channel, and nothing else marks them.
- **Everything else is in the private panel behind `/stsettings`.** A reaction can't open something only one person sees.
- **The panel lists when each person last did something with the queue** (`ShootyContext.last_active`), so stale ones are easy to spot.
  Don't put the times on the message itself; that was tried and was too much.
  It is a `<t:...:R>` timestamp that Discord keeps current, so it needs no edits.
  A reaction added or removed, `$stplus` and a settings change all count; joining voice doesn't.
- **The panel's controls are `DynamicItem`s whose custom id holds their state** (`shooty:panel:b:<action>:<session>`), registered in `bot.setup_hook`.
  Nothing lives in memory, so they keep working across restarts, and a panel from an ended session is recognised.
  Discord drops an interaction after 3 seconds, so anything that has to wait for a lock defers first (`party_busy`).
  A modal must be the first response, so it can never wait.
- **`/st` sends one finished message.** It is written from a draft copy before the live queue is touched, so a failed send changes nothing.
- **Only the post that opens a session may ping the role.** Edits and reposts pass `AllowedMentions.none()`.
- **`/st` with a time stores `scheduled_for` in the saved queue** and a 5 second loop announces it, so a restart doesn't lose it.
  The time is cleared and saved before the announcement is sent, and one more than 30 minutes late is dropped.

### Valorant and Everything Else

The queue is for anything: Valorant, League of Legends, the gym.
It works the same everywhere, and what is about Valorant belongs only to channels that are for it.

- **`channel_game.channel_games` is the only place that answers whether a channel is for Valorant.**
  Recaps, polls, link buttons, "in progress" and the session counts all ask it; never look at a channel's name or setting anywhere else.
- **What is set in `/shootysetup` wins, in both directions.** The panel offers the usual games in a select.
- **Then comes what happened there** (`records`): a channel is for Valorant when its queues led to a match far more often than chance.
  A queue led to one when two of its linked players were in the same match within `LEADS` of the second one's tap, and hadn't queued elsewhere since.
  Chance is the same taps moved to the same hour of other weeks, because friends who go to the gym together also play together on many evenings.
  Only the clearest channel of a server counts; a second one has to be set.
- **Then its name**, with "shooty" or "valorant" in it, and only while the server has no channel set to Valorant.
- **Any other channel gets nothing about Valorant.**
  Somebody who opens a queue there and may set it up is asked once, privately, what it is for, if a queue there ever led to a match.
- **It is worked out in a thread before the queues are restored, and once a day after that** (`learn`), so the answer is there right after an update.
- **Who gets a recap doesn't depend on their queue.** Somebody queued for the gym who played with people from a Valorant queue is in its recap.
- **A session is saved with its game** (`sessions.game_name`), and only one for Valorant adds to `total_sessions`.

### Session persistence (restart-safe)
- **`/st` and explicit reposts own the active message ID.** Never infer ownership
  in `on_message`: that redirects changes away from the real queue.
- **Queue snapshots:** `party_state` stores player IDs, guests, last activity,
  session/message IDs, the scheduled time, the last processed reaction membership, and
  the backup that **Undo clear** brings back. Context
  settings and the snapshot commit in one SQLite transaction before message edits.
  This includes the auto-added session starter, who need not react to join.
- **Recovery:** restore matching snapshots for open sessions of any age and reconcile
  only reaction deltas since the snapshot. Manual kicks, clears, and restores
  survive even when old reactions remain. Legacy installations without a snapshot
  fall back to rebuilding from reactions. Failed reads preserve existing state;
  the next party event retries before it may overwrite the saved queue.
  A deleted post (404) restores its matching saved snapshot without creating a
  replacement, so an explicit new `/st` remains available. A legacy deleted post
  with no snapshot also permits `/st`; permission/network errors remain pending.
- **Concurrency:** queue commands, the settings panel and raw reactions share a per-channel
  lock. Message edits also serialize and render the latest state after acquiring
  their lock. 🔄 reposts the queue below newer chat with mentions
  disabled and takes the reactions off the old post. It explicitly transfers the active message ID
  while retaining members, guests and session identity. Its fresh
  reaction baseline prevents a restart from treating old reactions as removals.
  Repeated READY events neither rebuild live party state nor start another match tracker.
- **End/restore:** ending retires the active message ID; later reactions cannot
  revive it. Restore copies the backup sets/dict so later mutations do not erase
  the backup. Only an explicit new `/st` resets the reaction baseline.
- **Rollout:** the additive `party_state` table is created on startup. Before the
  first production upgrade, back up SQLite using its backup API (include WAL
  contents), and wait until existing queues end. The old running version has no
  durable record of the auto-added starter, guests or command overrides, so a
  restart during an existing queue cannot recover those from reactions alone.
  No dependency installation or systemd/security changes are required.
- **Reactions use raw events** (`on_raw_reaction_add/remove`) so existing session
  messages still work when the in-memory Discord message cache is empty.

## MCP (Model Context Protocol) Servers

ShootyBot can leverage MCP servers for enhanced capabilities when working with Claude Code:

### Available MCP Servers:
- **GitHub**: Direct repository management, issue tracking, and pull request creation
- **Web Research**: Real-time web search and content extraction for up-to-date information
- **Context7**: Access to library documentation for frameworks and APIs
- **Perplexity**: Advanced web-based question answering
- **Playwright**: Browser automation for testing Discord web interfaces

### Usage with Claude Code:
When using Claude Code (claude.ai/code) with this project, MCP servers provide:
- **GitHub Integration**: Create issues, manage pull requests, and update code directly
- **Documentation Access**: Fetch latest Discord.py and Henrik API documentation
- **Web Search**: Research gaming APIs, Discord bot patterns, and Valorant data
- **Testing Support**: Automated browser testing for Discord web features

### MCP Configuration:
MCP servers are automatically available in Claude Code. No additional configuration needed in the bot itself.

### Common MCP Use Cases:
1. **API Documentation**: `mcp__Context7__get-library-docs` for Discord.py reference
2. **Issue Creation**: `mcp__github__create_issue` for bug tracking
3. **Web Research**: `mcp__webresearch__search_google` for Valorant API updates
4. **PR Management**: `mcp__github__create_pull_request` for code submissions

## SQLite Database System

ShootyBot uses a lightweight SQLite database optimized for Raspberry Pi 4 deployment:

### Database Features:
- **ACID compliance**: Full transaction support with rollback capability
- **WAL mode**: Write-Ahead Logging for better concurrency and crash recovery
- **Foreign key constraints**: Data integrity enforced at database level
- **Optimized indexes**: Query performance tuned for common access patterns
- **Memory efficient**: 32MB cache size suitable for Raspberry Pi memory constraints

### Database Schema:
- **users**: Discord user profiles with session/game statistics
- **valorant_accounts**: Multiple Valorant accounts per user with primary account support
- **sessions**: Gaming session tracking with participant management
- **session_participants**: Many-to-many relationship for session membership
- **channel_settings**: Per-channel configuration (role codes, game names, party sizes)

### Database Management:
```bash
# Database optimization (automatic, but can be manual)
# VACUUM and incremental_vacuum for compact storage
```

### Raspberry Pi Optimizations:
- **Reduced I/O**: Batch operations to minimize SD card writes
- **Memory tuning**: Conservative cache sizes for 1-8GB Pi memory configurations
- **Concurrent access**: WAL mode allows simultaneous reads during writes
- **Crash recovery**: Database remains consistent even after power loss
- **Performance**: Sub-second response times for typical bot operations

## Best Practices & Development Guidelines

### Code Organization:
- **Modular design**: Keep related functionality in separate modules
- **Cog pattern**: Use Discord.py cogs for command organization with proper `setup()` functions
- **Config centralization**: All configuration, messages, and emojis in `config.py`
- **Separation of concerns**: Handlers for UI logic, managers for data persistence

### Error Handling:
- **Graceful degradation**: Bot should continue functioning even if external APIs fail
- **User feedback**: Always provide clear error messages to users
- **Logging**: Use appropriate log levels (DEBUG, INFO, WARNING, ERROR)
- **State recovery**: Implement backup/restore for critical user state

### Testing Strategy:
- **Unit tests first**: Test business logic and API integration thoroughly
- **Mock external dependencies**: Use realistic API response data in tests
- **Discord.py testing**: Test command callbacks directly, not the wrapped commands
- **Coverage targets**: Aim for >90% coverage on core modules

### Performance Considerations:
- **Async patterns**: Use async/await for all I/O operations
- **Rate limiting**: Respect Discord and external API rate limits
- **Memory management**: Clean up unused contexts and data periodically
- **Database optimization**: SQLite with WAL mode, indexes, and memory-efficient queries
- **Raspberry Pi tuning**: 32MB cache, MEMORY temp store, and incremental vacuum

### Discord Bot Patterns:
- **Hybrid commands**: Support both slash commands and traditional prefix commands
- **Component UX**: Put quick actions on buttons, selects and modals built as `DynamicItem`s, and keep errors and personal panels ephemeral
- **Context management**: Maintain per-channel state efficiently
- **Permission handling**: Check user permissions before executing admin commands

## Common Gotchas & Troubleshooting

### Discord.py Issues:
- **Command sync timing**: Slash commands may take time to appear in Discord UI
- **Intents**: Ensure proper intents are enabled for message content and reactions
- **Event loop**: Don't mix sync and async code - use proper async patterns
- **Context object**: Always check if context/interaction is still valid before responding

### Data Persistence:
- **SQLite transactions**: Use ACID transactions for data consistency
- **Database schema**: Normalized schema with foreign key constraints
- **Backward compatibility**: Handle old data formats gracefully when adding new fields
- **File permissions**: Ensure bot has read/write access to data directory
- **Database backup**: Regular database optimization with VACUUM command

### External API Integration:
- **Henrik API changes**: API structure may change - test with real response data
- **Rate limiting**: Implement exponential backoff for rate-limited requests
- **Authentication**: API keys may be required - handle missing keys gracefully
- **Timeouts**: Set reasonable timeouts for API requests to prevent hanging

### Testing Challenges:
- **Discord mocking**: Use proper Mock objects for Discord.py components
- **Async testing**: Use pytest-asyncio and proper async test patterns
- **Time-dependent tests**: Mock datetime.now() for consistent test results
- **Database operations**: Use temporary SQLite databases for testing
- **Command callback testing**: Test hybrid command callbacks directly using `.callback(cog, ctx)`

### Production Deployment:
- **Process management**: launchd on a Mac is the production path, systemd (`shootybot.service`) the one for Linux hosts; screen/tmux is the legacy fallback
- **Auto-update**: every 15 minutes, session-aware and self-deploying — see "Auto-Update & Crash-Safe Sessions" above
- **Environment isolation**: Use virtual environments in production
- **Graceful shutdown**: Handle SIGTERM/SIGINT for clean bot shutdown (state also rebuilds from reactions on restart)

### Debugging Tips:
- **Enable debug logging**: Set LOG_LEVEL=DEBUG for detailed operation logs
- **Test with real data**: Use actual Discord servers and API responses for testing
- **State inspection**: Add debug commands to inspect bot state during development
- **Error boundaries**: Catch and log exceptions at appropriate levels

### Code Quality Issues:
- **Variable scope**: ALWAYS ensure variables are defined before use - trace through execution paths
- **Test before committing**: Write and run tests for any code changes to verify they work
- **Think through edge cases**: Consider scenarios where data might be missing or None
- **Error messages**: Check error logs carefully - undefined variable errors are preventable

## Development Workflow

### Adding New Features:
1. **Plan the architecture**: Identify which modules need changes
2. **Write tests first**: Create unit tests for new functionality
3. **Implement incrementally**: Add features in small, testable chunks
4. **Test thoroughly**: Run full test suite before committing
5. **Update documentation**: Update CLAUDE.md with new patterns or gotchas

### Code Review Checklist:
- [ ] Unit tests added/updated for new functionality
- [ ] Error handling implemented for failure cases
- [ ] Logging added at appropriate levels
- [ ] Documentation updated (CLAUDE.md, docstrings)
- [ ] Performance impact considered (async patterns, rate limits)
- [ ] Discord.py best practices followed
- [ ] Configuration externalized appropriately

### Release Process:
1. Run the full test suite: `pytest -q --no-cov -n 8`, and `ruff check .`
2. Update version/changelog if applicable
3. Open a pull request and wait for its checks
4. Merge it: the bot tests it and runs it about two minutes later
5. Look at `update.log` on the host, which says "Running" with the version

## Henrik API Usage Architecture

ShootyBot uses a tiered approach to keep Henrik API usage cheap and fast:

### Endpoint Tiers (cheapest first):
1. **SQLite (free)**: Full match JSON is cached in `henrik_matches` until `_make_room` drops the ones read longest ago at the 50 MiB limit.
   Per-player computed stats live separately in `player_match_stats` (one row per puuid+match), with versioned round analysis.
2. **Lightweight endpoints (few KB, served from Henrik's DB/cache)**:
   - `v1/by-puuid/stored-matches/{region}/{puuid}` - which games were played + basic scoreboard
   - `v1/by-puuid/mmr-history/{region}/{puuid}` - live competitive updates (new-match polling)
   - `v2/by-puuid/mmr/{region}/{puuid}` - current rank/RR
3. **Heavy endpoints (multi-MB, live Riot fetch)**:
   - `v3/by-puuid/matches/{region}/{puuid}` - full matchlist (**size capped at 10 by the API**)
   - `v2/match/{matchid}` - single match details

### Key Rules:
- **Always prefer by-puuid endpoints** - they skip Riot-ID resolution and survive renames.
  PUUIDs starting with `manual_` are placeholders from a command that is gone, and must not be
  sent to by-puuid endpoints (`ValorantClient._usable_puuid` handles this).
- **Never mutate `base_url`** - endpoint paths carry their version prefix (`v1/...`, `v3/...`).
- **Stats flow**: the stats cards never fetch full matches while somebody waits.
  They are drawn from saved rows, `sync_light_matches` adds the newest games with one cheap call, and `schedule_rich_backfill` analyses them for next time.
- **Match tracker polling**: polls `get_recent_competitive_updates()` (few KB) for all
  stack members **concurrently** with `force_refresh=True` (the poll is the freshness
  source; the 60s response cache would only delay detection). The interval is adaptive:
  60s baseline, 30s while any queued member's Discord presence shows Valorant open
  (presence is gateway data - free). Only queues for Valorant are asked about. Full match details are fetched at most once per new
  match id, then stat rows are recorded for every linked player in the match
  (`record_match_stats_for_players`). The tracker iterates only in-memory contexts with
  queued members (never `get_context()` per text channel), and persists its state only
  when it changed (`_state_dirty`) - an idle cycle does zero SQLite writes, with the
  30-day state cleanup running at most daily.
  A queue nobody used for `QUIET_AFTER_HOURS`, with nobody playing, is only asked about every `QUIET_INTERVAL_SECONDS`.
  Queues stay open until ended, and those checks were more than half of all requests.
- **A match counts as seen only once its recap could be made.**
  When its details aren't ready the next check tries again, until the match is too old for a recap.
- **Match recaps only go to a channel for Valorant** (`recap_posts.channels_for`, see "Valorant and Everything Else").
  Of several, the ones whose queue holds players of the match get it, and otherwise the best one.
  With none it goes nowhere: never guess an unrelated channel (a first-text-channel fallback once put recaps in a fitness channel).
- **A queue that is done playing is emptied** (`MatchTracker._empty_finished_queues`),
  `EMPTY_AFTER_HOURS` after its last match started and after the last tap, unless somebody still has the game open or a time is set.
  In the first year and a half of saved queues nobody ever played from one again after that, and people were counted in them for a day.
  Its session goes on, and **Undo clear** brings everyone back.
  A queue that hasn't played is never touched.
- **Sessions persist until explicitly ended**: idle time, offline presence and
  queue age never end a session, or clear the players of a queue that hasn't played. Startup recovery accepts open
  sessions of any age, including their saved guests. Only **End** in `/stsettings`,
  `$stend` or an explicit new `/st` ends one. The recap of a night never does.
- **4xx responses are returned, not retried** - only 429 (after waiting) and 5xx/network
  errors go through retry with backoff. Henrik's `x-ratelimit-remaining`/`x-ratelimit-reset`
  headers are honored before sending requests. A request counts from when it goes out, not from
  when it began to wait (`_check_rate_limit`).
- **Work nobody waits for leaves `api_clients.RATE_RESERVE` requests of the minute to the rest.**
  Ask `client.seconds_until_room(RATE_RESERVE)` before each request.
  `client.rate_reserve` does the same for every request of a process and is only for the site's exporter: in the bot it would slow the live tracker.
- **After a surrender Henrik pads `rounds` with rounds nobody played** (`end_type` "Surrendered") and counts them in `rounds_played`.
  `round_replay.played_rounds` drops them where payloads enter the bot (`fetch_match` and `get_stored_match`) and keeps who gave up as `metadata.surrendered`.
  Rows analysed before that lack `only_played_rounds` in `extra`, and `_trend_row` treats them as not analysed when they cover more rounds than the scoreboard.
- **Adding new statlines**: extend the row dict in `build_match_stats_row()` (and the
  `extra` JSON column), then add it up in a `trends.Stat`.
  Historical rows are recomputed from cached match payloads without API calls when present.
  If a payload has been evicted, the background analysis fetches it again (see "Past Games").
  The `extra` JSON column already carries: spike plants/defuses (incl. ninja defuses),
  money spent / loadout values / most expensive death, friendly fire & AFK rounds
  (summed from teammate `damage_events` and per-round `was_afk`; the match-level `behavior`
  block is fractional and is not used), total ability casts (None = data missing), fastest kill
  (ms) and longest kill distance (game units, ~100/meter). Clutch attempts/wins
  (`1v1`-`1v5`) are detected per round, closing at a real defuse, and fill the `clutches_*` columns.
- **Kills come from `ValorantClient._normalize_kill_events`, never a round's own `kills` field.**
  Henrik counts self-deaths (fall damage, own utility, the spike) as kills there.
  Every kill-based metric (first bloods, multikills, aces, fastest kill, side kills, the recap) reads `enemy_kill` events.
- **A draw is `won = None`, not a loss** (`ValorantClient._match_result`); win rates count decided games only.
- **Rank-up detection** (`rank_ups.check`): only trust the
  mmr-history row whose `match_id` is this match, and compare its `tier` with the
  previous row's. Never fall back to `v2 mmr` `current_data` or the latest row -
  Henrik publishes each player's row independently (minutes apart), so at recap
  time those can still describe the *previous* game and re-report an old promotion.
  Players whose row hasn't landed are re-checked by `rank_ups.follow_up`, which
  puts their badge on the posted recap.

### Stat Trends

The trends page charts how a stat moves over time, one line per game mode.
The pieces are deliberately separated so each is testable alone:

- **`trends.py`** - pure maths: the stat registry (`STATS`), mode normalisation, filtering, bucketing and the recent-vs-previous comparison.
  Add a stat by adding one `Stat(...)` entry; the select menu and chart pick it up.
  Discord allows 25 options, and there are 21 stats.
  `higher_is_better=False` (first death %) turns arrows, colours, "best" and the order of maps and agents around, so anything that ranks a stat has to look at it.
- **`trend_chart.py`** - matplotlib renderer (lazy import, runs in an executor, returns `None` on failure so the card degrades to text).
- **`trend_view.py`** - the Components V2 `LayoutView` and its controls.
- **`handlers/history_sync.py`** - the background sync loop.

Rules that are easy to break:

- **Ratios come from summed counts, never averaged percentages.**
  A day's headshot % is `sum(head) / sum(shots)`, so a short warm-up game can't swing it.
- **A game whose own ratio is undefined still pools.**
  A deathless game has no single-game K/D, but `trends.row_contributes` keeps its kills in every daily, weekly, overall and comparison-window pool.
  Only its raw per-game point stays absent.
- **Absent inputs mean no point, not zero.**
  Free-for-all Deathmatch has no rounds and Riot publishes no hit or damage breakdown for it (shots and damage are all 0 in the payload), so headshot %, ADR, ACS and KAST cannot be computed there.
  K/D and kills per game work in every mode.
  Whether Team Deathmatch carries shot data was not verified against live data; the card explains a gap only where the stored games really have none.
- **Team Deathmatch "team scores" are kill totals, not rounds.**
  Only `trends.ROUND_MODES` get a `rounds_played`.
- **Data source is the `player_match_light` table** (one small scoreboard row per player per match, every mode), filled by `ValorantClient.sync_light_matches()` from Henrik's `stored-matches` (a few hundred bytes per match) and by `record_match_stats_for_players()` for matches the tracker processed.
  Round-analysis stats (`trends.RICH_STATS`: KAST, first blood diff, first death %, survival, multikills, 2+ kill rounds, pistol rounds, attack/defense splits) are LEFT JOINed from `player_match_stats`; gate on `has_rich`, never read a 0 as a measurement.
- **Attack/defense stats (`trends.SIDE_STATS`) are inferred, because Henrik's round data has no side field.**
  `ValorantClient._attacking_team_by_round()` takes the team that planted in the first half as the first-half attackers and swaps at the half; an overtime round only gets a side when the spike was planted in it.
  The results live in the `extra` JSON of `player_match_stats` (`atk_rounds`, `atk_wins`, `atk_kills`, `atk_deaths` and the `def_` equivalents).
  Gate on `has_sides` (see `database._trend_row`), which requires current valid analysis and at least one inferred side round.
  `trends.needs_analysis(row)` checks `ANALYSIS_VERSION` and validity; a valid analysis with no inferable sides does not loop through backfill forever.
  Viewing a rich stat calls `schedule_rich_backfill()`, which puts the newest five of its games at the front of the background analysis (see "Past Games").
- **Henrik's stored history only holds matches requested while they were still in the player's recent list.**
  `handlers/history_sync.py` re-syncs every tracked account every `TRENDS_SYNC_INTERVAL_HOURS`.
  Recent deathmatch and team deathmatch lists are fetched at that cadence (at least one hour), on first sync, and on explicit refresh, through the shared `HENRIK_REQUESTS_PER_MINUTE` limiter.
  Ordinary card loads inside that cadence only request lightweight history; explicit refresh still has its 60-second throttle.
  Either practice endpoint failing, malformed or unavailable entries, write failures, or a failed stored page makes sync return `None` instead of claiming success.
  First sync, process restart, daily sync and forced refresh reconcile through three stored pages even when the first page is known; all syncs remain capped at ten pages and known rows on visited pages are refreshed.
  This repairs bounded recent holes without claiming a complete historical mirror.
- **Practice coverage is persisted per account in `practice_coverage`.**
  The first successful ingest of both practice modes starts an interval; later successful ingests extend it only when no more than two practice cadences have elapsed and a saturated recent list does not leave a gap.
  Otherwise a new interval starts, preserving older covered periods.
  A target game's start and its entire preceding two hours must lie inside a covered interval; historical games and sync gaps are unknown, not cold.
  Coverage writes invalidate the account's trend snapshot and chart generation.
- **Round analysis is versioned and must be measured.**
  `player_match_stats.extra` stores `analysis_version`, `analysis_valid`, `observed_rounds` and `sides_analysed`.
  Version 2 corrects survival and mode-specific pistols and removes the round-data-missing estimates.
  Version 3 stops counting self-deaths as kills, reads official assists from `assistant_puuid`, drops the 50+ damage assist fallback, closes clutches at a defuse, measures friendly fire and AFK from rounds, stores draws as undecided, and marks a row invalid unless the player appears in every round.
  Bumping it re-analyses every stored row, so the site's TypeScript constant and parity fixtures move with it (see "Stats Site").
  Missing or incomplete round payloads have unavailable counters stored as NULL; old versions and invalid rows have `has_rich=0` and cannot contribute to trends, insights or stack metrics.
  Stale rows are done again by the background analysis, from the raw cache when it still has the match, otherwise from Henrik.
  Survival counts every observed surviving round independently of kill, assist or trade qualification for KAST.
  Pistol indexes are 0 and 12 for standard half-length modes and 0 and 4 for Swiftplay; other modes have no pistol measurement.
  Rates divide by measured rounds only, and a number that can't be known is None and shown as `-`, never as 0.
  ACS over several games is summed score over summed rounds, never an average of per-game ACS.
- **All view state lives in the components' custom ids** (`shooty:trend:<control>:<player>:<stat>:<modes>:<granularity>:<range>`) and every control is a `DynamicItem` registered in `bot.py`.
  There is no in-memory view state and no timeout, so old messages keep working after restarts.
  Modes are packed as indexes into `trend_view._MODE_ORDER`: append to `trends.MODES`, never reorder it.
- **On a card in a channel, someone other than whoever posted it gets a private copy** (`apply_state`), so exploring never changes the shared message.
- Day and week buckets follow `TRENDS_TIMEZONE` (default `US/Pacific`).

### Past Games (`match_backfill.py`)

Round stats need a match's full payload, and coaching needs about 100 analysed games per player, so the bot works through past games by itself.
`ValorantClient.backfill` is one worker that keeps every linked player's newest `trends.ANALYSED_GAMES` (120) competitive games analysed, newest first, one match at a time.
A player's accounts count together, and one fetched match fills in every linked player who was in it.
`HistorySync.cog_load` starts it unless `TRENDS_SYNC_INTERVAL_HOURS` is `0`.

- **The queue is worked out from the database before every match** (`database_manager.get_matches_to_analyse`), so there is no progress to save or to get out of step.
  A restart carries on, and a newly linked player or a new `ANALYSIS_VERSION` needs nothing extra.
- **It stays out of the way**: 30 seconds between matches, `RATE_RESERVE` requests of the minute left alone, and nothing while a stack is playing (`count_active_sessions`).
  Games a card asked for (`ask`) go first and do not wait for the stack to finish, but keep to the reserve.
- **Raw payloads are not stored.**
  `ValorantClient.analyse_match` keeps the stat rows, positions and compact replay and drops the payload, and reads a cached copy without marking it as used, so recent matches stay in the 50 MiB cache.
- **Analysis runs in a worker thread.**
  Nothing in `record_match_stats_for_players` may need the event loop, and long work must not hold the database lock.
- **`match_failures` holds matches that could not be analysed**, shared with the site's exporter: tried again after `RETRY_DAYS`, given up on after `MAX_ATTEMPTS`.
  Only an answer about the match counts (not found, no usable rounds).
  An outage, a 429 or a bad key makes `fetch_match` raise, and the worker backs off from five minutes to an hour; a match that got no answer `MAX_SILENT` times is noted as well.
- **`database_manager.get_analysis_progress(puuids)`** tells how complete a player's history is: how many of the newest games are `analysed` and how many are still `waiting`.
  Games that can't be had are passed over for older ones, so `waiting == 0` means there is no more to come.
  Pass all of a player's PUUIDs together. It blocks, but takes about a millisecond.

### Stat Insights

The page **What wins me games** answers how stats relate to each other and to the result, from the same rows as trends.
It has five views, switched with a select on the card:

- `factors` - stats ranked by how sharply they separate wins from losses.
- `levels` - win rate in the low, middle and high games for one stat (tie-safe levels that aim at thirds).
- `link` - one stat against another as a scatter with a fitted line, within a mode or across modes (for example Team Deathmatch headshot % against Competitive attack win %).
- `warmup` - covered games with a deathmatch or team deathmatch start in the preceding 2 hours against games with no recorded warm-up.
- `split` - one stat by map, agent, game of the session or weekday.

The layering mirrors trends:

- **`insights.py`** - pure maths, one function per view, no Discord or matplotlib.
- **`insight_chart.py`** - one renderer per view, in the colours of the cards (`palette`).
- **`insight_view.py`** - the card, its state (`InsightState`) and controls.
  It reuses `trend_view.load_player_data()`, `missing_history_text()` and `show()`.

Rules that are easy to break:

- **Win factors rank by a standardised effect size (Cohen's d over per-game values), but display levels pooled from counts.**
  The effect size is what makes a 3 point headshot gap comparable with a 0.3 K/D gap.
  The pooled levels include every game carrying the stat's inputs, including games whose own value is undefined.
- **Complete separation is shown, not dropped.**
  When every win shares one value and every loss another, Cohen's d has no finite value and `Factor.effect` is infinite (`Factor.separated`).
  Charts label it "completely separates" in words and keep it out of the bar scale instead of inventing a finite width.
- **Mixed signals claim no direction.**
  When the per-game effect and the pooled in-wins / in-losses columns point opposite ways (`Factor.mixed`, via `insights.directions_disagree`), the row is drawn gray, labelled mixed, and excluded from the chart title.
  A directional bar next to pooled columns going the other way would contradict the numbers beside it, so mixed rows keep only their bar's magnitude and an explanation in the body.
- **Across modes a point is a calendar day on which both modes were played**, since no single game carries both stats.
  Win rate is all-or-nothing in one game, so any link involving it is per day too.
- **Warm-up comparisons use start-to-start timing, not the time since practice ended.**
  Keep practice context from the selected cutoff minus two hours, but count only target games inside the selected range.
  Each metric carries its own eligible warm/no-warm-up counts, with the minimum applied to each group separately; win rate counts only decided games and rich metrics only analysed games.
  The card reports excluded unknown-history games and their reason, and uses descriptive observed rates rather than causal or equivalence claims.
  The chart shows eligible counts, omits below-threshold metrics, and states that bar lengths compare only within each stat.
- **Every result carries its sample size and nothing is concluded below the `insights.MIN_*` thresholds.**
  The sample is always the eligible games: those carrying the chosen stat's inputs (`trends.row_contributes`), never every game in range.
  One analysed KAST game plus four unanalysed ones is one eligible game in `insights.Group.games`, in the split view's thresholds, and in the overall counts the card states.
  The card says what is missing instead of drawing a chart from a handful of games.
- **The card describes association only**; keep the wording to "tends to" and keep the caveat line.
- **Games with the same stat value always share a level** (`insights._tie_safe_cut`).
  Splitting a tie would sort equal games into "Low" and "High" arbitrarily and invent a pattern, so a stat that barely varies yields no levels at all.
- **Levels get a verdict only with `insights.MIN_PER_LEVEL_GAMES` games in every level, and are called thirds only when their sizes nearly match.**
  The verdict considers all three win rates, so a middle peak or dip is named as one instead of compared end to end.
  The body states each level's actual size, and below-minimum levels are drawn gray.
- **A session is a start-to-start run across every mode.**
  A gap of `insights.SESSION_GAP` (3 hours) or more between two game starts starts a new session.
  Positions are stamped from the full history in every mode (`insights.annotate_session_positions`) before the range trims it, so the range edge never relabels a session's second game as its first.
- **Chart titles state the finding, not the axes** ("Observed win rate: 60% after warm-up, 45% without").
  `insight_view` writes the title from the same numbers as the body text; the subtitle carries player, mode, range and sample size.
- **Every insights bar chart is the same list**: a card for each row (`insight_chart._row_axes`) with a name on the left, a thin bar, the value at its tip and supporting numbers in aligned columns, and no value axis to read.
  Blue is the measured thing, gray is context (the cold comparison, or a group with too few games), and blue/red is only for higher in wins / higher in losses.
  None has a colour key: what a bar is stands next to it ("warm", "without"), the two directions are named under the axis, and a row with too few games is gray as a whole and says "only 2".
  Green and red text mark a change as good or bad and always come with an arrow and a signed number.
- The scatter's trend line is white only when the link is at least weak (`|r| >= 0.2`); otherwise it is gray and labelled "no clear trend".
- State lives in custom ids (`shooty:ins:<control>:<player>:<view>:<range>:<mode>:<stat>:<x mode>:<x stat>:<dimension>`), with the same append-only mode indexes as trends.
  `stat`/`mode` are the subject of every view; `x_stat`/`x_mode` are only the horizontal axis of `link`.
- A select that has a value shows that option's label and not its placeholder, so every option label names what it sets ("Mode: Competitive", "Horizontal: Headshot %").

**Performance**

- A 16-account LRU holds read-only trend rows indexed by UTC start time, and committed light or rich writes invalidate the affected accounts and advance their generations.
- A shared PNG LRU is bounded by 24 trend, insight and stack charts and 4 MiB, with keys based on card state, row generations and the selected time window.
- One chart worker serializes all pyplot renders and warms the shared matplotlib backend at startup.

### Stack Insights

The page **Our stack** analyses a stack of 2 to 5 Discord members who queue together, and a select changes who they are.
It opens with whoever is in this channel's queue with the reader, or else with whom they last played (`MenuCommands`, `_stack_of`).
It has eight views, switched with a select on the card (the two formation views are described under Formations below):

- `together` - win rate solo, as a duo, as a trio and in bigger stacks.
- `duos` - each pair's win rate together against the average pair's (all pairs' games pooled).
- `compare` - one stat per member, with the stack against without it.
- `impact` - whose chosen stat separates stack wins from stack losses.
- `maps` - the stack's win rate on each map.
- `trend` - one stat over time per member, in stack games only.

The layering mirrors insights:

- **`stack_insights.py`** - pure maths, one function per view, no Discord or matplotlib.
- **`stack_chart.py`** - one renderer per view, built on `insight_chart`'s helpers.
- **`stack_view.py`** - the card, its state (`StackState`) and controls.
  It loads every member with `trend_view.load_player_data()` and reuses `trend_view.show()`.

Rules that are easy to break:

- **Two members played together when both have a row for the same `match_id` on the same team.**
  The `team` column of `player_match_light` decides it when both rows carry one.
  Older rows have no team, so they fall back to equal non-null `won` values.
  Known teams are partitioned first, and an unknown-team row joins a partition only when its result is compatible with exactly one of them, so it can never chain known opponents into one group.
  Rows that cannot be decided either way are not together.
  Free-for-all deathmatch has no teams and is never together, so the card offers team modes only.
- **A stack game is one match counted once, however many members were in it.**
  Solo groups pool member-games instead, and the chart says so.
  A member's several linked accounts are merged before matching, so an alt still counts as the same member.
- **One Riot account linked to two members is left out and named.**
  `stack_insights.overlapping_puuids` drops that account's rows before anything is counted, so one player can never count as two stack members.
  The card's footer warns which members share the account.
- **Pairs are compared with the average pair, never with the members' own win rates.**
  A 5-stack game counts for ten pairs and a duo game for one, so the baseline pools every pair's games the same way.
  Own win rates would credit a pair with a strong third member, and a per-game baseline makes every pair look good whenever big stacks win more.
- **Impact reuses the win-factors effect size.**
  Each member is ranked by Cohen's d of the chosen stat between their stack wins and stack losses, with levels pooled from counts.
  It inherits the complete-separation and mixed-signal handling, and its not-enough-data state counts per-member measured wins and losses (`stack_insights.impact_samples`), never the stack's global results.
- **Five snowflakes do not fit in a custom id.**
  The `insight_stacks` table maps the sorted member list to a short id, and custom ids (`shooty:stk:<control>:<stack id>:<view>:<range>:<mode>:<stat>`) carry that id.
  Mode indexes stay append-only, as in trends and insights.
- **Every result carries its sample size and nothing is concluded below the `stack_insights.MIN_*` thresholds.**
  Sample sizes are eligible games carrying the stat's inputs, as in the insights card.
  Groups under the minimum are drawn gray with their changes uncoloured, and are never named best or worst.
  Insufficient, unavailable, flat and changed stay separate states: a compare with no member eligible on both sides says there are not enough games, never that nothing changes.
  A trend rise needs the recent-vs-previous window and a leader needs `MIN_GROUP_GAMES` stack games, so two sparse weekly points cannot bypass the minimum.
  Pairs, sizes or members tied at the top are called tied rather than singling one out.
- **The card describes association only**; keep the wording to "tends to" and keep the caveat line.
  Chart titles state the finding, and the subtitle carries the stack's names, mode, range and games together.
  Members without history are named in the footer and left out rather than read as zeros.

#### Formations

- `setups` shows round win rate by your team's shape at first contact, attack above defense.
- `lurk` shows, per selected member, the team's attack round win rate when that member was the possible lurk against their other attack rounds.
- Shapes are map-independent (`position_insights.shape_of`): all 5 together, 4 together + possible lurk, 4 together + 1 apart, splits 3-2 / 3-1-1 / 2-2-1, spread out, and on defense "stacked on one site" (4+ on A, B or C) checked first.
  Rounds pool across maps and timing so groups can reach the evidence gates; the map select narrows the pool, and each row names its most common site split ("A 2 · Mid 1 · B 2").
  Timing is summarised on the card (median snapshot second, share within 15s), never a separate bucket.
- The labels describe all five teammates, with controls for at least two selected members or all selected members present.
- `positions.py` is pure and normalizes v2/v3 and v4 events without additional Henrik requests.
- Choose the earliest timestamped snapshot and add only the absent victim's death location from that same kill; never repair it with another event's positions.
- Reject unsupported modes, non-5v5 rosters, missing positions, missing/unknown earlier kill times, simultaneous first kills, unknown/conflicting sides, late snapshots and plant/post-plant observations.
- Henrik fills every v2/v3 round's `plant_events`/`defuse_events` with time 0 and no actor when nothing happened.
  A plant or defuse is real only when `bomb_planted`/`bomb_defused` says so (or, without the flag, an actor exists); otherwise every first kill reads as post-plant.
- The existing side resolver supplies v2/v3 halves and conservative overtime inference; contradictory plant evidence invalidates regulation sides, and v4 role strings require recognized values and consistency with plants.
- Complete-link groups have maximum diameter 2,500 world units; the isolated +1 must be at least 3,000 units from every member of the four-player core.
- A possible lurk additionally requires attack and a distinct contemporaneous tactical region from the core, never merely a different eventual plant site.
- Regions use nearest valorant-api.com callouts within 1,800 units with a 350-unit margin over the next different region, preserving named A/Mid/B/C/spawn occupancy rather than sorting counts.
  A player between callouts keeps the round (shapes use distances only) and is "unclear" in the site split; region-based labels (stacked, possible lurk) never count an unclear player.
  On live data this kept about a third of team-rounds that region ambiguity used to discard.
- These distances and the 30s cutoff are reviewable hypotheses, not validated tactical boundaries; the facts also retain the 15s sensitivity flag.
- `position_geometry.py` stores only small parsed callouts under DATA_DIR, with a content hash, atomic replacement, last-good fallback and at most one fetch attempt per day, including failed attempts across restarts.
- Geometry refresh runs in the background and never waits in a card build.
- `match_round_positions` and `match_position_analysis` retain compact facts and explicit empty-analysis status independently of raw Henrik cache eviction.
- `ValorantClient._record_positions` runs before the per-player recording loop and on full-match stats paths; the analysis of past games reuses that recorder.
- A rules or geometry change replaces that match's facts atomically; viewing formations schedules at most three retained raw matches on one background worker with zero Henrik calls.
  Shared games with no analysis under the current rules and geometry (`position_store.unanalysed`) are also asked for from the background analysis (see "Past Games"), which records positions, and the card footer counts them.
- Raw `henrik_matches` is size-limited and can be evicted, so missing older analyses cannot always be rebuilt without fetching the match again.
- Positional joins require actual payload team IDs, never the older equal-result fallback, and deduplicate match + team + round.
- Win rates pool decided round wins/counts, never game percentages; coverage is the classified share of all team-rounds in scope, including excluded and unanalysed ones from saved scoreboard totals.
- Setup evidence requires 30 decided rounds and five games per group; member comparisons require 20 candidate and 30 other rounds with five games each, and both require 60% of the team-rounds in scope to be classified.
- Below gates, show gray counts and limited data with no ranking or verdict; intervals above gates resample whole games in a bounded deterministic bootstrap.
- Titles state numbers only above the gates: the two highest attack shapes (else defense), and the most frequent possible lurk against their own other attack rounds.
- Formation custom-id suffixes are optional, leaving old message IDs decodable; append view keys and never change existing keys or mode indexes.
- PNG keys include formation rules, geometry and result content so analysis changes invalidate the chart.
- Snapshots occur at kills/plant only, callouts are sparse labels rather than reviewed polygons, and proximity does not imply trade access through walls.
- Use association wording and "possible lurk", never tactical intent, continuous paths or a recommendation to lurk more.
- Real full-match/manual-label validation and actual Pi latency/peak-memory measurement remain necessary before claiming classifier accuracy.

### Match Recap and Match Page

A match recap is a headline, three pictures below each other and one row of buttons.
Everything worth saying is in the pictures.
The first has the result, every round, and the best player of the team as the MVP, by name.
It is narrower than the others (`match_card.NARROW`), because the owner found it too wide.
The second has the team against the other one, the squad with their numbers, openings and trades included, rank-ups and the coach's lines.
The third has a tile for everyone, with their agent's portrait, their name on it and two accolades, and a gold one for the whole squad.
Its **Match stats** button opens the match page privately, with five views: Scores, Duels, Rounds, Team and Map.
With two or more linked players in the match there is also a **Face-off** button (see "Face-Off").
It is there because the row under a recap can be full, and because the page opens under every old recap too.
Both are drawn from the compact replay (see "Round Replays"), so the page works under old recaps too.

- **`match_facts.py`** - pure: everyone's line, who killed whom, trades, clutches, how the lead moved and the match in a few words.
- **`match_awards.py`** - pure: chooses the accolades, two for each squad member and two for the squad together (`accolades`).
- **`award_rules.py`** - pure: the table of every accolade, with its key, title, and when a number is worth telling.
- **`award_player.py` / `award_squad.py`** - pure: what each accolade counts, and the words for it.
- **`records.py`** - pure: the records a match broke, for a player and for the squad, which are given as accolades.
- **`record_history.py`** - reads the games those are compared with, off the event loop.
- **`award_icons.py`** - draws the icon of every accolade, found by its key; one it doesn't know gets a general one.
- **`match_card.py`** - draws the recap's pictures with Pillow: a `Scene` goes in, and pictures (`render_card`) and the same in words (`in_words`) come out.
  It decides nothing about the match, and it holds the pieces other pictures share (`head`, `row`, `Table`, `glyph`).
- **`round_strip.py`** - every round as a tile with a mark for how it ended, one line per half on a recap (`halves`) and two rows on the match page (`two_rows`).
- **`highlights.py`** - draws the third picture, and the sheet to read off where an agent's head is.
- **`card_art.py`** - the game's pictures for one drawing (`Art`), and where in a portrait the head is (`HEADS`).
- **`palette.py`** - the colours of every picture, chart and video, and nothing else.
- **`canvas.py`** - what every card is drawn on, used like Pillow's own `Image` and `ImageDraw`.
- **`match_page.py`** - draws the page's views, except Map, which is `map_brief.look_back` (see "What to Do on a Map").
- **`win_chance.py`** - pure: the chance to win a round after every kill, plant and defuse (`courses`), what that did to the match, and the plays that moved it most (`plays`).
  `play_of_the_match` is our team's best, for the page and for an accolade, or none when nobody of ours turned much.
  `deeds` has the play that tells each round, for the page and for the rounds under a recap, so both say the same.
- **`match_view.py`** - fetches the art, draws off the event loop, and has the page's message and buttons.
- **`match_squad.py`** - who of the match is linked in this server, and who else was on their team.
- **`match_recap.py`** - the headline, and the recap in words only.
  `build` puts the recap together for every way to post one, and `Recap.message()` gives fresh arguments for each send.
- **`recap_message.py`** - the parts of a posted recap, and changing them (`change`).
- **`rank_ups.py`** - who ranked up, also when Henrik tells us minutes later.
- **`recap_posts.py`** - which channels get a recap, sending it, and what follows it (rank-ups and rounds).

Rules that are easy to break:

- **Every number comes from `match_facts.Facts`**, so the card, the page and the words can't disagree.
  Kills, deaths, assists, score and damage are the scoreboard's own (`totals` in the replay); the rest is counted from the rounds.
- **The chance to win is an average of what teams made of such a moment**, so never word it as what somebody should have done, and never add it up into a rating of a player.
  Its numbers were fitted to real matches and belong together, so don't nudge one: `docs/win-chance.md` has how they were made, how well they hold and where they are weak.
- **A number that can't be known is None and drawn as `-`.**
  With any untimed kill or missing round, trades, openings, KAST and the accolades that count rounds are left out for the whole match.
  A column of the scoreboard in which nobody has a number is left out.
- **An accolade is always true, and a player's first one is never a put-down.**
  The second one may tease (`Rule.tease`), but only about something unusual.
  Each goes to whoever stands out most in it, and a player's two are about different things (`alike`).
  Two players only share one when there is nothing else left to say of them (`ANYBODY`).
- **To add an accolade, add a `Rule` to `award_rules` rather than branching.**
  Measure its `usual` and `great` over real matches, so that it doesn't turn up every time, and draw its icon in `award_icons` under the same key (`ALL_AWARD_KEYS` has every one there is).
  A key stays when its title changes, because the icon hangs on it.
- **The title is the joke and the line under it the proof**, and both have to fit the card (`match_awards.ROOM`, about 20 letters).
  Where a name may not fit, give the words twice, the second time without it, and `_fitting` picks.
  `test_match_awards.py` measures every rule over random matches, and fails when one of them can't happen there.
- **The squad's accolades tell of one round, one run or the match as a joke**, like a round won from three players down.
  How many opening duels and trades there were in all are numbers for `match_facts.together`, not accolades.
- **A record comes before every other accolade**, a best in the first place and a worst in the second.
  Only full-length competitive games from before the match count, so a recap that is made again later says the same.
  A new one goes into `records.RECORDS` or `SQUAD_RECORDS`, with enough games to compare with (`least`) and more than a tie (`by`), and should stay rarer than one in ten matches for a player.
  Overtime doesn't help a total become a record (`FULL`).
  "Ever" means in the games we know: scoreboards go back as far as Henrik had them, and rounds only as far as the saved replays.
  That is why nothing personal is taken from the round analysis, which is missing for most old games.
- **The recap never waits long for its picture.**
  `ART_SECONDS` limits the wait for art, which keeps loading for next time, and `CARD_SECONDS` limits the whole card.
  `Art.wanted` lists all of it, icons with a gun on them included, so that it loads side by side and drawing never waits for the network.
  A portrait that is missing leaves the small face on the agent's colour.
  When anything goes wrong with it, or a channel refuses pictures, that channel gets the recap in words (`Recap.in_words`), so keep that path working.
- **A recap comes once and isn't lost.**
  One that no channel took is tried again with every check while the match is new, unless the bot isn't allowed to post there.
  `posted_recaps` keeps what each server has had across restarts, and `utils.once` stops Discord from posting it twice when only the answer to it was lost.
- **What still follows a recap survives a restart** (`recap_work.py`).
  Late ranks and the rounds to watch each have their mark in the recap's row, which goes away once both are there or after `LATE`.
  `RecapPosts.resume`, called when the tracker starts, builds the recap again from the saved match and goes on.
- **Say a thing once.**
  With a picture the only text is the headline, which is also what a notification shows.
- **What is new in a picture goes in its words too.**
  Each section of the card (`match_card.SECTIONS`) draws one picture and has a text for it, for who can't see it.
- **No picture of a recap is taller than 1080 x 630** (`match_card.TALLEST`), because Discord shrinks a taller one and it loses width.
  A squad of five has exactly three pictures, whatever there is to say.
  When there is a lot, the rows of the scoreboard move closer together, and as a last resort the least important of the coach's lines is left out (`_arranged`).
  Nothing on the first two is smaller than 26 px.
- **The columns of the scoreboard are placed by what is in them** (`Table`), with the same gap between all of them.
  "Openings" becomes "Opens" when a long name needs the room.
  Without kill data its last two columns and the team's line are left out.
- **A card never explains its own colours or marks**: if it would need a legend, the design changes.
- **A new agent needs a line in `card_art.HEADS`**, or their portrait is cut where most heads are.
  `python highlights.py heads.png <agent>` draws the portrait with a ruler to read it off.
- **The squad's tile says "5 stack" only when everyone on the card was in one party** (`match_squad.one_party`), and "Team" when they weren't or Henrik doesn't say.
- **Cards are laid out 1080 wide and drawn 1.5 times as large** (`canvas.SCALE`), because a sharp screen shows them 1200 pixels wide.
  Write places and sizes in the layout's numbers, and make a small picture with `canvas.small` so that it keeps its pixels.
  Only a test or a saved picture sees the real size (`canvas.real`).
- **Everything the bot posts has one look, and it is in one place.**
  The colours are `palette`'s, for cards, matplotlib charts (`palette.css`) and round videos alike, and no other file has a ground, a text colour or a team's colour of its own.
  The corners (`box`, and `Canvas.cut_out` for a picture) and the headings (`heading`) come from the canvas's `Look`.
  A team's colour is too dark for small words on a row, so those are `palette.lighter`.
  Words are in sentence case, and only the map's name, VICTORY and DEFEAT are in capitals.
- **A rank-up can arrive minutes later**, and is a badge in the picture.
  `rank_ups.follow_up` has the card drawn again from the same `Scene` and swaps the pictures of the posted recap, or its words where it went out in words.
  The buttons stay as they are by then, because the link to the rounds can arrive in the meantime.
- **A row holds five buttons, and with "Link my Riot account" it is full** (`replay_posts.recap_buttons`).
- **Names are drawn through `match_card.printable`**, which drops what the font can't draw and falls back to the agent.
  In an accolade no number comes after a name, because a right-to-left name would pull it to the wrong side.
- **`shooty:advstats:<match>` is under every recap ever posted**, so that id must keep working; the page's own buttons are `shooty:match:<view>:<match>`.
- **The coach's lines in a player's row** (far above usual, far below, how the goal stands) come from `coach_recap.notes` (see "Coaching"); the card goes out without them when that is slow or fails.

### Player Card and Leaderboard

The stats page is one picture with three views on buttons: Overview, Agents and maps, and Guns.
The leaderboard ranks the server, with a select for the stat and one for the gun.

- **`player_facts.py`** - pure: every stat (`MEASURES`), a player against their own usual, streaks, agents, maps, guns, and the ranking.
- **`player_card.py`** - draws all of it with Pillow, with the match card's pieces.
- **`player_view.py`** - loads the rows, fetches the art, and has the messages, their buttons and selects.

Rules that are easy to break:

- **All linked accounts count as one player**, and only full-length competitive games count (`coach.ranked_games`).
- **A stat is summed over games**, never an average of averages, and one that can't be known is None and drawn as `-`.
- **Up and "to work on" need two standard errors** (`NOTABLE`), with the coach's own measure of luck.
  By luck alone that marks about one stat in twenty.
  Anything less is shown without a verdict, so don't call it a trend.
- **A stat that is clearly down is shown as openly as one that is up**, in plain words and never as a joke.
- **What a stat means stands next to it**, so there is no page that explains them.
- **The card never waits for Henrik**: `trend_view.post` shows the saved games first, and the rank and newest games when they arrive.
- **Ids**: `shooty:player:<view>:<user>`, `shooty:leaderboard` and `shooty:leaderboard:gun`.
  `shooty:leaderboard` is also under the embeds from before the picture.
  Those can't turn into one, so they answer privately, and `_RENAMED` knows the values they send.
- **To add a stat**, add a `Measure` where more is better, and name it in `OVERVIEW` or `BOARD`, or give it a `Stat` in `faceoff.STATS`.

### Face-Off

Who was better, two to five of them, by every stat or by one: `/faceoff`, a **Face-off** button on the match page and under a session's recap, and a page of the menu about somebody else.
It isn't the "Head to head" of the match page, which is us against the opponents.
Two players look at each other with the stats between them, or with one stat as large as it gets, and more stand on a podium.

- **`faceoff.py`** - pure: the stats (`STATS`), what each player has in one (`bout`), who won it and who won the most.
- **`faceoff_lines.py`** - pure: the cheeky line at the bottom.
- **`faceoff_card.py`** - draws it.
- **`faceoff_view.py`** - finds the games, and has the message, its selects, and the question behind the button.

Rules that are easy to break:

- **A night or a match only counts the matches all of them were in**, on the same team.
  Everybody had the same rounds there, so multikills, clutches and assists are counted.
  Over games of their own they are rates, and it says how many games each one has.
- **Without such a match it is about each one's last 20 games, and says so.**
  Saved matches don't go back forever, so it says there is none on record, never that they didn't play together.
- **Whoever has the better number as it is shown wins the stat**, and equal ones are a tie.
  There is no measure of luck, because it is a joke about one night, so no word of it may say who is the better player.
- **A stat somebody has too little of (`Stat.enough`) has a `-`**, and is left out when fewer than two have it.
  A match that isn't analysed counts for nobody in the stats that need it.
- **A line is true of the numbers it stands under**, by its condition (`Line.when`).
  One about the loser is only used when a single player came last, and it has to fit in `FITS` characters.
- **The result belongs to the channel, and choosing doesn't.**
  Anybody can switch the stat or the games under it, in that same message.
  The button asks in private who is in it, and whoever was there themselves always is.
- **Ids**: `shooty:faceoff:open:<n or m>:<match>` is the button, and the selects are `shooty:faceoff:<stat, games, about or who>:<games>:<match>:<stat>:<group>`.
  The group is an id of `insight_stacks`, and a night is named by one of its matches, so an old face-off stays about its night.
  A posted one has no menu, and the page's state in `shooty:post:versus:...` is the same as in the selects.
- **To add a stat**, add a `Stat` where more is better, and lines for it in `LINES`.
- **An agent looks to the side `LOOKS_RIGHT` says**, so check the portrait of a new one.

### Session Recap

When everyone is done for the night, one picture of it is posted by itself: its matches, everyone's totals, what it did to their rank, and the coach's lines.
The **Sessions** page lists the server's nights the same way, and a select opens any of them.

- **`sessions.py`** - pure: which matches make a night (`nights`), who was in the squad, totals, ranks.
- **`session_card.py`** - draws the recap and the list, with the match card's `head`, `row` and `Table`.
- **`session_view.py`** - looks everything up, asks Henrik after a night that just ended, and has the messages and their controls.
- **`night_recaps.py`** - when a night is over, and posting its recap where its matches' recaps went.

Rules that are easy to break:

- **A night comes from the matches, never from the queue.**
  Queues stay open for days and are opened again in the middle of an evening, so they say nothing about it.
  It is matches two linked players of the server played on the same team, less than `sessions.GAP` apart.
  Squads that play at the same time have a night each.
- **It is over when fewer than two who played are left**, because the next match takes two.
  Once they were seen to close the game or to leave voice that is 15 minutes after the last match (`LEFT`), and otherwise 90 (`QUIET`).
  One of them playing on alone doesn't delay it, and neither does somebody in voice who plays something else.
  What they do is watched from the first match on.
  Three hours after the last match it is over in any case.
- **The recap ends nothing**: no queue, and nobody is taken out of one because of it.
  When they go on playing, a new recap takes the place of the old one, which is deleted.
- **It comes once.**
  `night_recaps` in the database has the last match each posted recap covers, and `utils.once` stops Discord from posting it twice.
  A night of one match gets none, and neither does one whose matches had no recap here.
- **Ending a queue posts it right away** (`NightRecaps.finish`), if there is one to post.
- **A saved match doesn't say who was in a party.**
  Unlinked teammates are shown when they played next to `FULL_PARTY` linked players, or in most of several matches; anybody else was matched with them.
- **Whoever played less than half of the matches comes last**, and gold goes to the best of the others.
  Fewest deaths only counts when everyone played the same number of matches.
- **A long night has more matches than fit**, so the picture shows the newest `TILES` and counts the others.
- **The coach judges a night's matches together** (`coach_recap.about`), with the same bar and words as one match.
- **An arrow beside a number means far above or below that player's usual** (`coach.moved`), by the coach's own bar.
  Their usual itself isn't on the card.
- **What is saved is posted at once** (`trend_view.post`), and the new ranks and any missing match are edited in within `ASK_SECONDS`.
  RR changes aren't saved, so an older night shows only the rank, read from the next match's replay.
- **A channel that refuses the picture gets the recap in words**, so keep `_in_words` complete.
- **Ids**: `shooty:session:open:<page>` and `shooty:session:list:<page>`, and a night is named by any of its matches.
  Up to version 3.3 a channel stood before the page and the values were ids of `/st` sessions, which `session_view.find` still understands.

### Reel of the Night

Soon after a night's recap its best moments join it as one video: aces, clutches, many kills at once, a spike defused in the last moment, and at most one thing to laugh about.
Each clip starts with a card that says who and what, and then shows that part of the map from close up.

- **`reel_moments.py`** - pure: finds the moments of a match (`find`), says how good one is (`worth`), picks the ones for a reel (`choose`), and decides which parts of a round a clip shows and how fast (`parts`).
- **`reel_video.py`** - draws the clips on the map and their sound, in a worker process.
- **`stage_reel.py`** - the same in 3D, with the same title cards, and `reel_video` where that can't be done.
- **`night_reel.py`** - looks a night's moments up and puts the reel into the recap.

Rules that are easy to break:

- **The recap never waits for its reel.**
  It is posted first, and the reel is added to that message, below the pictures and above the buttons.
  `recap_message.change(..., add=True)` keeps the files that are there.
- **It comes once, and the message itself says whether it did**, so there is no table for it.
  After a restart the recaps of the last `night_recaps.LATE` that have none get another chance.
  It goes away with its recap when they play on.
- **A recap can be replaced while its reel is still being made.**
  `Reels.follow` drops that one, and a reel only ever goes to the messages it was made for, never to whatever recap a night has by then.
- **`worth` is the only place that ranks**, on the scale of the tags' weights in `round_replay`.
  What a moment is comes first: an ace, then a clutch by its size, then four kills, then three.
  Within that, `win_chance.plays` says how much it turned the round, so kills against a team that was beaten anyway aren't shown, and neither are those of a round they lost.
  Don't rank by the win chance alone: it puts three kills from behind above a 1v3, and nobody wants to see that.
- **A clutch never loses to easy kills**, not even one that the spike won.
- **Nobody gets a third clip before everyone with a good moment has one**, and a second one has to be `AGAIN` better than somebody else's first.
- **A night without anything special gets no reel.**
  It takes one moment that is worth `GREAT`, or `ENOUGH` that are good.
- **A clip is drawn, not cut out of a round's video.**
  It uses the same `Pace`, `Painter` and sounds, so a change to those changes the reel too.
  What lies between two kills is hurried through in `WAIT_MS` and is silent.
- **All sounds are mixed at once by `replay_sound.save`**, with the levels of a round, so nothing gets louder at a cut.
- **Only linked players and their steady teammates count.**
  An ace of somebody they were matched with isn't theirs.
- **It never takes a worker from a round somebody waits for**: `REEL` comes after `MATCH` and before `IDLE` in `replay_studio`.
  It isn't kept in the library, and its modules are not part of the library's `fingerprint`.
- `RECAP_ROUNDS=0` turns it off together with the round videos.

### The Year

On January 1 at noon, in the bot's time zone (`TRENDS_TIMEZONE`), the year that just ended is posted by itself: a cover, the maps, the duos, the records, a moment for everyone, what nobody asked for, and a tile with two titles for everyone.
Its one button, **My year**, answers whoever presses it in private, and both are the `year` page of the menu.
There it is the running year, but in January the one before (`year_view.current`).

- **`year.py`** - pure: `look_back` makes a `Year` from the saved rows of the linked players and the replays of their matches.
- **`year_card.py`** - draws it, and has the same in words.
- **`year_view.py`** - the messages and the `YearButton`, and keeps the last year of each server until somebody plays again, because making one takes a few seconds.
- **`handlers/year_recaps.py`** - when and where it is posted.

Rules that are easy to break:

- **Everything comes from ranked matches, never from the queue.**
  Queues are also opened for other games and for the gym and stay open for days, so sessions, hours and who was in a queue are not in it.
- **Not every match has a replay, and the bot may have missed some.**
  So players are compared by how often something happens in a round, never by how often it happened.
  Counts and records are of the matches the bot saw, which is what the line above the pictures says.
- **It is for fun, and a roast gets old fast.**
  The first version was half jokes at somebody's cost, and the people in it asked for interesting numbers instead.
  So a list of facts has at most `TEASES` of them (`year._mild`), and what the whole server sees teases the squad, not one player.
  One at a single player's cost is for their own private year, where `_jokes` picks the most unusual match.
- **"Moments of the year" has one for each player, and no two the same** (`year._one_each`).
  Each is a good accolade of `award_rules` at its best, or counted over the year, and goes to whoever has the most of it.
- **"Nobody asked, but" is trivia, so it needs no statistics, but all of it is true.**
  It has what was spent and six facts (`year.Fun`), mostly from the replays.
  A number that misses a match says so: "at least", or a "+" behind a count.
- **A title is no luck**: the player is at least `SURE` standard errors from the others of the server together, or from their own first half of the year, over at least `MIN_GAMES` matches (`MIN_HALF` in each half).
  Whoever has too few of those gets one that goes for anybody (`ANYBODYS`) and compares nothing.
  The first title is never a tease, and no two players share an earned one.
  The second is one only for whoever there is nothing else to say of, not even that one agent is theirs (`_mains`).
- **What is no number of the year is left out**: hours are a guess, and saved ranks don't go back far enough for a peak.
- **It comes once.**
  `year_recaps` in the database has the servers that got a year, and is never cleaned up.
  Before posting, the channel is searched for the button of that year, in case only the note of it was lost, and `utils.once` covers an answer that got lost on the way.
  What fails is tried again every half hour for a week (`LATE`), and after that it is old news.
- **It goes to the server's Valorant channel**, or where the last recap of a night went.
  A queue that is open at noon can be for anything, so it is never asked.
- **A server with fewer than `MIN_TOGETHER` matches together gets nothing**, and a player needs `MIN_PART` for a year of their own.
- **A channel that refuses the pictures gets the year in words**, so keep `squad_in_words` complete.
- **To add a title**, give an accolade of `award_rules` a `Kind` in `year.KINDS`; its icon and its name come with it.
  For another moment, add a `Moment` with the key of an accolade to `year.MOMENTS`, and for another joke, add its key to `year.JOKES` and tell it in `year._jokes`.
  A title that is too long for its tile fails `test_no_title_of_a_moment_is_cut_short`.
- **Ids**: `shooty:year:mine-<year>` and `shooty:year:squad-<year>`.

### Round Replays

A round on the map is a video in the style of a broadcast, to pause and scrub: minimap, players alive, buys, kill feed and key moments.
It is what people get where there is no 3D (see "Rounds in 3D"), and its guess at how everybody moved is what 3D starts from.
Where people find them is in "Every Round's Video" below.

- **`round_replay.py`** - pure: `build` reduces a full match to a small saved document, `tell` reads one round from one team's side and tags its key moments.
- **`replay_store.py`** - the `match_replays` table, the newest `MAX_REPLAYS` matches; `round_threads` and `round_cards`, where each match's rounds were posted; and `late_recordings`, the matches whose replay file came since.
- **`replay_assets.py`** - map art, paintings, portraits, icons and sounds, fetched when first needed and cached under `DATA_DIR/replay_assets`.
- **`replay_ground.py`** - the map cropped to where people can walk, routes on it, and where everyone is at any instant.
- **`replay_chart.py`** - `Painter`, which draws any instant of a round at 1280x720 with Pillow.
- **`replay_pace.py`** - pure: how fast the video runs at each point, and the conversion between video and round time.
- **`replay_magnifier.py`** - pure: which fights are too tight to read on the map, and where their magnifier goes.
- **`replay_sound.py`** - what is heard when (`cues`), where each recording comes from, the sounds made here, and the mix.
- **`replay_video.py`** - pipes the frames through the system `ffmpeg` into an H.264 MP4 with the sound beside them.
- **`replay_view.py`** - a card with one round and the way to the others, its state (`ReplayState`) and controls.

Rules that are easy to break:

- **There is no focus player.**
  One picture serves the whole stack, so it is drawn once and cached for everyone.
  Don't add per-player variants; they multiply the drawing by the size of the stack.
- **Positions exist only at kills, plants and defuses.**
  The clock stands still on those, and only there is the picture exact.
  Movement between them is a guess, and it has to look like people playing: nobody creeps, jumps or runs through a wall.
  Never word it as what someone did.
- **How people move between two recorded spots is decided in `replay_ground.Tracks`**, and every recorded spot is kept to the pixel.
  They take the shortest walkable route at a pace the game knows, get into place early, wait there and take the last steps so as to arrive on time.
  They wait where no enemy sees or hears them, and keep away from enemies they pass if another way is not much longer: standing face to face looks like a fight nobody recorded.
  Whoever plants or defuses stands still for as long as that takes, if there was time to get there.
- **A faster move is better than a jump** (`Tracks._can`): abilities can add `DASH` metres to a run.
  What nobody can do on foot is a teleport, drawn as one blink of `BLINK_MS` right before the next event, where the video runs at normal speed.
  That was 24 times in 400 saved rounds, nearly always Omen, Yoru or a fall on Abyss.
- **Bind's teleporters are in `replay_ground.TELEPORTERS`**, one way each, and the green line Riot draws between their ends is not floor.
- **Riot's label for a spawn isn't always on the spawn**, and Summit's attackers would start off the map, so `replay_ground.SPAWNS` corrects some from saved rounds.
  Look at the first second of a video when a map is new.
- **A position in Iso's arena is on no map** (`round_replay.on_map`), so it counts as not recorded.
- **Everyone is named**: linked players in the server by their name there, everyone else by their in-game name from the saved document.
  A name the font can't draw falls back to the agent, as in "our Sova".
  An opponent is always "enemy ..." in a phrase, and so is whose agent it is, since both teams can have the same one (`Cast.who`).
  In-game names are strangers' text, so anything put in a message goes through `replay_view._plain`.
- **Trades use the KAST window** (3 seconds, the killer killed by a teammate).
  "Not traded" is only said while a teammate was still alive to do it, and the distance beside it is a straight line that ignores walls.
- **A player seen on the map after dying was revived**, and counts as standing again.
  `_detect_clutch` in `valorant_client.py` doesn't know about revives, so its clutch count can differ from the replay's.
- **Kills after a defuse or the detonation decide nothing**: they get no trade, clutch or lead tags.
- **A round with any untimed kill has no events**, because the order and head count would be guesses.
- **The video speaks for itself**: a card has a title, the video and the controls.
  A list of every kill under it was tried and dropped, because the kill feed and key moments already show it.
  Words stand in for the video only when something went wrong or it is still being made.
- **There are no stills to step through.**
  There were, with four buttons and a drawing thread for them, and pausing the video shows the same: its clock stands still on every kill.
- **Good and bad are a shape as well as a colour.**
- **There is no legend, and nothing may need one.**
  A mark is a picture of the thing (the spike, a shot into a head), a word where it stands ("ability", "Spike" and "Defuse" on the timeline), or it goes.
  Players between recorded moments used to be drawn faded, which meant nothing without the note that explained it and pulsed at every kill.
- **Video time is not round time.**
  The clock stands still on every kill, plant and defuse, runs normally around them and at `FAST` or more in the waits between, so convert with `replay_pace.Pace`, never by adding an offset.
  Kills at the same instant are shown one after the other.
  Everything in the picture shows round time (0:00 is when the barriers drop), except that the timeline is spaced like the player's scrub bar.
  A video can start before 0:00, so give `Pace` the painter's `tracks.start` and expect negative round times.
  The picture shows the speed whenever it isn't normal, and players must stay slow enough to follow.
- **Only one kill is marked on the map at a time**, while the clock stands still, so it is always drawn on exact positions.
  The killer is larger with a solid name tag, the victim is greyed out with an outlined one, and the arrow between them has the killer's team colour.
  Don't add other lines or white rings to the map.
- **A kill among people who are bunched up is shown in a magnifier beside the fight, and the map itself never moves.**
  Zooming the whole map was tried and dropped: about half of those kills have someone alone elsewhere, and a lurker or the other half of a split went out of sight.
  The magnifier goes where it covers the fewest players, a fight shares one, and a kill in it is marked only there.
  Anything drawn on the map goes through `Painter.point`, which works for both.
- **Before the first event everyone comes from their own spawn**, spread out on it, and is where they are first recorded exactly on time.
  When the first kill is too early to run there, the video starts while people still buy ("-0:05", "Buy phase"), because that is when defenders set up and attackers walk up to the barriers.
  It starts just early enough for the one with the longest way to run it, and everyone else leaves at most `EARLY_MS` before the barriers drop.
- **Overtime swaps sides every round, starting as the match did** (`round_replay.attackers`), because the saved document leaves a round there open unless the spike went down.
  When a side is unknown all the same, people wait where they are first seen.
- **Henrik gives hits per victim for the whole round, not per bullet**, so the headshot mark means "hit at least one headshot", never "the last shot was one".
  When one player killed another twice in a round (a revive) the hits can't be split and are left out.
- **Dying in the spike's explosion is not a death on the scoreboard, but a fall is.**
  Henrik reports both as a self-kill; `_details` tells them apart by the time since the plant.
- **`ffmpeg` is a system package** (`setup_pi_env.sh`), and Bullseye has 4.3, so check flags against that version.
  Without it no videos are made, a recap stands alone, and whoever asks for a round is told so.
- **The sounds are Riot's, so never commit one: this repository is public.**
  `replay_sound.RECORDINGS` holds only addresses and cut points, and each bot fetches its own copy.
  Guns are cut from Riot's skin previews, using skins that have no sounds of their own and so fire the standard gun; `ffmpeg` downloads only the part it needs.
  Kill chimes and announcer lines come from the Valorant fan wiki, and the plant and defuse from a soundboard site.
  No recording was found for the headshot ping, the spike's beeps, its explosion or a knife, so those are made in `made`.
- **A missing sound never costs anyone a video.**
  Without a recording a gun or chime falls back to one made here and anything else is silent, and if mixing fails the video is silent.
- **Every sound is made equally loud as a phone plays it, and no attack may stand out** (`replay_sound._even`).
  The owner said three times that some sounds were far too loud, and turning everything down didn't help.
  The usual measure (ITU-R BS.1770) had them level, but it counts deep bass nearly in full over 400 ms: on a phone the guns came out 9 dB apart and the announcer up to 7 dB over a typical one, and a Spectre's first 5 ms stood 13 dB over its own body where an Operator's stood 3.
  So `_power` hears little of the bass, `_loudness` takes the loudest quarter of a second, and `_hold` keeps an attack within `PUNCH` dB of its sound.
- **The mix is squeezed as a whole too**: `_squeeze` halves how many dB each moment is away from a gun, and a last `_hold` lets stacked sounds hit no harder than one.
  The levels at the top of the file go in before that, so a change of 2 dB there is heard as about 1.
- **Rounds are not normalised one by one, on purpose.**
  The same sound has the same level in every video, which already puts the loudest moment of every round within about 1 dB and the average within about 1 LU either way.
  Matching the averages would make the guns louder in a round full of quiet beeps.
- **To make everything louder or quieter change only `VOLUME`**, which leaves the balance alone.
  It is set so that the loudest quarter of a second is no louder on a phone than in the version whose loudest sounds were "way too loud", and the hardest hits are softer.
  The rest of a round is about 5 dB fuller than it was then, near -32.5 LUFS measured as mono.
  Check a change with `ffmpeg -i round.mp4 -af ebur128=peak=true -f null -`, and by the loudest 10 ms, not the average alone.
- **What matters more pushes the rest aside** (`_step_aside`): guns step back under a chime, and everything steps back under the announcer.
- **The kill chime steps up with each kill by the same player in the round**, for both teams, with the other team's quieter.
  The announcer speaks for whoever won, one line at a time, and a late line is dropped rather than talking over the next.
- Bump `replay_assets.SOUND_VERSION` when a source or cut in `RECORDINGS` changes, or bots keep playing the old one.
- Frames are piped one at a time and encoded without look-ahead on two threads, because the Pi has little memory.
- A card whose video isn't ready within `trend_view.PATIENCE` says so first (`trend_view.show` and `post` with `meanwhile`).
  A control used in the meantime wins, and the video nobody waits for any more is given up.
- `ValorantClient._record_positions` saves the replay of every full match it sees.
  An older match is rebuilt from the raw cache or with one Henrik detail request.
- `match_replays`, `round_threads`, `round_cards` and `late_recordings` are emptied from the public site state (`site_export._STATE_DROP`).
- Bump `REPLAY_VERSION` when the saved document changes; older rows are rebuilt when opened.
  Something new that can be missing needs no bump: a round's damage (`dmg`) is read with `.get`, and what counts it says nothing of older matches.
  Bump `replay_assets.INDEX_VERSION` when `parse_index` keeps something new.
- **A round belongs to the channel, unlike a stats card**: whoever uses a control on a card moves it for everyone (`trend_view.show(..., shared=True)`).
  Private copies were tried and dropped, because people want to watch a round together.
- All state lives in custom ids (`shooty:rep:...:<match>:<round>`); round 0 means "the most telling one".
  Older cards have a moment and a mode behind the round, and their buttons lead to the round's video.

### Every Round's Video

Nobody should have to press a button and wait for a round.
After a match every round's video is made, posted in a thread on the recap and kept, so whatever anyone opens later is there at once.
In quiet times the videos of past matches are made too, but not posted.
**My games** in the menu leads to any of them.

- **`replay_worker.py`** - a script that makes videos in a process of its own; it knows nothing of Discord or the database.
- **`replay_studio.py`** - starts and stops those processes, and decides whose video is next.
- **`replay_library.py`** - the videos on disk, under `DATA_DIR/replay_videos/<code fingerprint>/<match>/`.
- **`round_picks.py`** - pure: the words and the weight of every round (`retold`), and the two to show under a recap (`to_watch`).
- **`replay_posts.py`** - what follows a recap, the rounds to watch and the thread with all of them, and the buttons that lead there.
- **`replay_filler.py`** - past matches in idle time, started by `handlers/replay_jobs.py`.

**Making them**

- **A video is never made in the bot's own process.**
  Drawing holds the interpreter's lock and a whole core, so it would slow every answer down, and a thread could only ever use that one core.
- The order is somebody waiting, the rounds to watch, the rest of that match, idle filling (`ASKED, RECAP, MATCH, IDLE`).
  Idle filling uses half the workers, and somebody waiting may use one more than usual, so they never wait for background work to finish.
  A round wanted twice is made once, at the higher priority.
- `worker_count` is a third of the cores, four at most and two where rounds are in 3D: two on the Mac, one on a Pi.
  In 3D two made six rounds in the same 46 s as three, with 4.6 GB instead of 6.7, and four took 9.4.
  Everything runs at `nice` 10, and a worker with nothing to do for `REST_SECONDS` leaves and gives its memory back, 140 MB or with a Chrome over 2 GB.
- **Workers end with the bot however it goes.**
  Each has a process group of its own with its `ffmpeg`, which the studio kills, and a worker whose input closes clears its folder and kills the group itself.
  So keep the listening thread in `replay_worker` first, and never start one through `multiprocessing`, which would import `bot.py` again.
- A worker gets a folder under `replay_videos/.work` for everything it writes, and whatever a crash leaves there goes at the next start.

**Keeping them**

- **A video is filed under what it shows** (`replay_library.title`: round, team, the names on screen, replay version) **and the code that made it** (`fingerprint`, every module `replay_worker` and `stage_video` import, and the page in `stage/`).
  Whether there is a replay file of the match and whether this computer can do 3D count too.
  So a change to the picture or the sound needs no version bump: the old videos are deleted at the next start and made again.
  That is an hour or so of idle work, and an old round takes a few seconds again until then.
  What only chooses rounds or words them stays out of those modules, `round_replay` included, or a new headline would cost every video.
- **The cap holds** (`REPLAY_VIDEOS_GB`): room is made before a video goes in, by the matches unused the longest.
  A match filled in idle time counts as used when it was played, so filling never pushes out a newer match for an older one, and it stops where the library is full.
  Nothing is added when the disk has less than `FREE_BYTES` left; a video is then still shown, and remembered in memory for a while.
- A match takes about 35 MB, 1.5 MB a round, and in 3D about 95 MB, 4.5 MB a round.
- A damaged file counts as missing and is made again.
  One made while a sound or picture couldn't be fetched is marked `.rough` and made again after a week.
- The library is only a cache: deleting `replay_videos` costs nothing but the time to make them again.

**One way to watch**

- **A match has one thread in a server, and everything leads there**: the recap's **All rounds** button, the same button on the rounds to watch, the session recap and **My games**.
  Buttons are made with `replay_posts.rounds_button` and links with `rounds_link`, so never post a round some other way.
- As soon as the thread is open the button under the recap becomes a plain link, one tap for everyone.
  On a recap without a thread it opens one there, and whoever pressed it gets the way there privately.
- When a recap goes to several channels, the first that can have a thread gets it and the others lead there.
- **Where there can't be a thread** (a voice channel, no permission, a card about several matches), the button shows one round with a menu of the others.
- **Each recap is followed by the rounds worth watching** (`RECAP_ROUNDS=0` turns them and the thread off): the play of the match, or without one the round won that turned the most, and the round lost that did (`round_picks.to_watch`).
  There are always two, next to each other, as long as two can be shown.
  When both would be about the same kind of play, another loss that turned about as much (`CLOSE`) has the second place.
- **A round has one headline everywhere**, in the match page's words: what a player did, and what the round was won or lost from when that is news (`TURNED`).
  Without a play worth telling it is what went wrong for us, as `round_replay.tell` says it.
  The stars in the thread and in the menu go by the same weight.
  They are a silent reply posted once the videos are made; the recap never waits for it.

**Posting and filling**

- The thread is opened once the first video exists, so a match that can't be shown leaves no empty thread.
  Each message holds as many rounds as Discord takes (`PAGE_BYTES`, `PAGE_ROUNDS`), and a new half starts a new one.
  A round that failed is left out.
- Everything is posted silently and mentions nobody.
- Where the bot may not open a thread, or the channel can't have one, that is logged once and the videos are made anyway.
  It needs "Create Public Threads", "Send Messages in Threads" and "Attach Files".
- **A thread that was cut short is taken up again** (`replay_posts.finish`, every ten minutes), by a restart or a lost connection.
  `round_threads` has the last round that was posted, saved with every message, so nothing is posted twice unless the bot dies between the two.
  Once the thread is a day old (`GIVE_UP`) the first try that fails is the last.
  A deleted thread is forgotten and its recap gets the button back (`thread_deleted`).
  One that takes no more messages is left alone, or forgotten if it never took any.
- **The filler never asks Henrik.**
  It uses saved replays and full matches still in the raw cache (`replay_store.newest` and `saved`), and only for servers with two linked players from the match.
  A match that can't be made is left alone for a day.
- On a machine with one worker it waits while a session is running.

### Rounds in 3D

A round is seen as the players saw it: the real map, agents and guns, through the eyes of whoever of us does something worth seeing.
It works for every match, because where nothing is known the movement of "Round Replays" is taken over the map's real floor.
With the game's own replay file everything is exact (see "Replay Files").

- **`stage_video.py`** - a round from start to end: what the page is told, the encoding, and the map video when 3D fails.
- **`stage_motion.py`** - where everybody is and looks at any moment, and who shoots when (`Guessed`).
- **`stage_moves.py`** - pure: how people step, stop, turn and hold a place in the game, whatever the round (`Step`, `Aim`, `holding`, `views`).
- **`stage_sight.py`** - whether a wall is between two points.
- **`stage_recording.py`** - the same from a replay file (`Recorded`), and the small files kept of those (`Recordings`).
- **`stage_floor.py`** - the floor of a map that can be reached, and ways over it, from the map's solid shapes.
- **`stage_script.py`** - pure: whose eyes, from when to when (`Take`).
- **`stage_sound.py`** - pure: what is heard, with the sounds and the mix of `replay_sound`.
- **`stage_hud.py`** - the pieces written over the picture, drawn with Pillow in the style of everything else.
- **`stage_browser.py`** - a Chrome without a window, and the little web server that is all it talks to.
- **`stage/`** - the page: three.js draws on the graphics card, and Chrome encodes.
- **`stage_assets.py`** and **`stage_maps.py`** - the maps, agents, guns and hands: which files, and where they come from.
- **`stage_reel.py`** - the reel of a night.

Rules that are easy to break:

- **The maps, agents and guns are Riot's, so never commit one: this repository is public.**
  `stage/files.tsv` holds only names, sizes and checksums at one commit of `unkwsr/open-aim`.
  Each bot fetches its own copy into `DATA_DIR/stage` when a map is first needed, 40 to 100 MB for a map and 50 MB for the rest, and uses only files that match.
  A map that isn't there yet (Breeze) stays on the map video.
- **A video never fails because of 3D.**
  Whatever goes wrong, the round is made on the map and marked `.rough`, so it is tried again after a week.
  After two failures in a row a worker leaves it at that until it is started again.
- **A page that gets stuck is noticed by its silence** (`QUIET_SECONDS`), not only by the time limit, and the round gets one more try in a new Chrome.
  The log says what the page did last.
  It has to say something whenever it gets anywhere, so anything new that takes long needs an `alive`.
- **Requests between the page and the bot can break**: several maps of a hundred megabytes at once use up what macOS has for connections.
  So the page only fetches through `stage/net.js`, which asks again, and the pieces of an answer are numbered because one may come twice.
- **A small computer never tries** (`stage_video.CORES`), and neither does one without Chrome.
- **Movement that is a guess is labelled in the picture** ("Exact at every kill, a guess in between"), and only then.
  Never word it as what someone did.
- **The numbers in `stage_motion` and `stage_moves` were measured on a real recording**, not made up: how long two people see each other before a kill, how far they step out, how fast they stop, how far off they aim.
  A tuple of five holds the 10th, 25th, 50th, 75th and 90th percentile, and `moves.draw` picks a value from it.
  Change one only after measuring it again, and compare the result with a recording of the same round.
- **Nothing jolts.**
  The view is where a viewer notices it first: it stays on a point in the world while they move, drifts for a small change, turns in one movement for a big one, and keeps its height (`moves.views`, `_wish`).
  A view that hops a few degrees and stands still again has the right numbers on average and still looks broken, so also count the hops: a real view has few turns shorter than 200 ms.
  Whatever is filled in between two samples is a curve and not a line, in `film.js` and in `Recorded`, and the videos have 60 frames a second.
  The same goes for a burst: a gun's animation starts thrown back and is cut off by the next shot, so `hands.js` spreads each shot over a few frames, and the flash at the muzzle fades instead of going out.
- **What was recorded always wins over what looks natural**: at each kill everybody is where Riot says, and whoever shoots stands and aims at the victim.
  A victim only shoots back when the damage says they hit.
  Everything random comes from a seed of the round, so the same round always looks the same.
- **One clock**: a take runs at normal speed and the times of its events are round time, so there is no `Pace` here.
  Between takes there is a cut, and the kill feed, the score and the spike's beeps carry on as they were by then.
- **There is still no focus player**: whose eyes a take uses follows from the round, so one video serves the whole stack.
- **The game's axes are not three.js's.**
  (x, y, z) in centimetres is (y, z, -x) / 100 in metres, and yaw 0 looks along x.
  Only `film.js` and `actor.js` convert.
- An agent without a model gets a stand-in (`STANDIN` in `actor.js`), and a gun newer than the models looks like a rifle.
  Everybody has the same arms, and abilities aren't shown.
- `python3 stage_assets.py <commit>` lists the files of another version, for a new map or agent; a new map also needs an entry in `stage_maps.MAPS`.
- Look at a few rounds of a map when it is new: `Guessed` only knows its floor from the collision file.
  A part of the map that nobody can walk to in that file needs another spot in `starts`, and floor that it lacks goes into `ground`.
  Without that the camera ends up underneath the map.

### Replay Files

Only the game can download a match's replay, for the players of that match and for as long as Riot keeps it.
So a script on the computer somebody plays on watches the game's folder and sends new files over the home network, and the bot makes the match's videos again from what really happened.

- **`helper/send-replays.ps1`** - runs on the gaming PC with the PowerShell of Windows, and starts at sign-in.
- **`replay_inbox.py`** - the web server that takes the files, started by `handlers/replay_jobs.py`, and with `python3 replay_inbox.py` what to paste on the PC.
- **`stage_recording.py`** - runs `vrfkit` on a file and keeps what a video needs, 3 MB of about 60, in `DATA_DIR/recordings`.
- **`replay_renew.py`** - puts the new videos in the place of the old ones.
- **`deploy/build_vrfkit.sh`** - builds `vrfkit`, a program of somebody else's that knows the format, at a fixed commit.

To set it up, build `vrfkit` once (it needs Rust), set `REPLAY_INBOX_PORT`, restart the bot and run `python3 replay_inbox.py`.

Rules that are easy to break:

- **Only the home network gets an answer, and a file needs the secret** in `DATA_DIR/replay_inbox.token`.
  Never log or post it, and never forward the port.
- **A file is read in a process of its own**, so a bad one can't hurt the bot, and only a real match id becomes a file name.
- **The two clocks differ a little**: `Recorded` matches the kills of the file with those of the saved replay and takes the middle of the differences.
  A file with other players, or fewer rounds, is refused, and the match stays a guess.
- **Posted videos are swapped in place**, in the same messages, and nobody is notified.
  Only when the new ones don't fit are the thread's messages deleted and posted again.
  A match waits in `late_recordings` until that worked, for a day at most, so a restart costs nothing.
  Reels that are posted already stay as they are.
- **Rounds are in the galleries of a message, not in its `attachments`**, which Discord leaves empty for a layout.
- **After an update of the game `vrfkit` may not know the format.**
  The answer is then 422, the PC tries again the next day, and `deploy/build_vrfkit.sh <commit>` builds a newer one.
- The newest `MOST_KEPT` matches are kept.

### What Discord Shows of a Game

Riot documents little of what its presence contains, so `handlers/presence_recorder.py` writes down every kind of it that the bot gets to see, once: in the log ("New kind of Valorant presence") and in the `presence_notes` table.
Read it with `SELECT first_seen, people, example FROM presence_notes ORDER BY first_seen`.

- **The same game can be two activities at once** (`presence_notes.LINKED` and `DETECTED`).
  Riot's own has the details and only exists for players who linked their Riot account to Discord (Discord settings, Connections).
  The other is Discord noticing the program, and has nothing but the name.
- **A kind is everything but the numbers**, so a match is one line and not one per round.
  `people` is how many different people showed it between two restarts, the most so far.
- **Nobody is named**: a party is only "2 of 5", a member's own names are cut out, and of what other programs write only words of the game are kept.
- It stops for good at `MAX_NOTES` kinds.
- **`after` in `on_presence_update` is the live member**, so two changes at the same moment are seen as one.

### When a Match Starts

`handlers/live_matches.py` posts a map's brief (`map_brief`) when a match on it starts, unless `MAP_BRIEFS=0`.
What Riot's presence was really seen to say (December 2026): nothing but the party in the menu, then "Competitive (Lotus) 0 - 0" with the map and the score together.
The other shapes `live_game.read` understands, such as agent select, are guesses that were never seen so far (`presence_notes` would have them).

- **A start is seen in Discord's presence only** (`live_game.just_started`), as Henrik has nothing about a running match.
  It takes a score of 0 - 0, or without a score somebody who was seen in the menu before.
  The timer in the presence started over with each match that was seen, but nothing relies on it.
- **One linked player's presence speaks for the squad** (`live_game.squad`): the others in the same Valorant queue or voice channel count when they show the same map, or have the game open and show nothing about it.
  It takes `MIN_SQUAD` of them with a Riot account linked in the bot.
- **What a queue is for is asked in one place** (`_queues`), and where to post is up to `recap_posts.channels_for`.
- **There is one message per match**, silent, and its row in `live_matches` is written before it is sent, so a restart or a flickering presence never leads to a second one.
  The same map isn't briefed twice in an evening.
- **A match that starts while the bot is away** is looked for once it is back (`on_ready`), as Discord only reports what changes.
- **Late is worse than never**: after the first round nothing is posted any more.
- **When a match shows but not its map**, the message asks "Which map?" after `ASK_SECONDS`, with a button per map that came up in the last ranked matches.
  One tap by anybody, or the map showing after all, turns it into the brief.
  After the first round, or `QUESTION_SECONDS`, the question leaves and an answer isn't taken any more.
- **It leaves with the recap** (`match_recap`, an event `match_tracker` dispatches), or when the next match starts.
  A recap that comes late only takes messages from before its match ended.
  Unrated matches never get one, so `tidy` looks every minute for messages older than `MATCH_SECONDS`.
  A row stays until its message is gone, however old it is, because nothing else knows where that is.
- **Never add anything about the match itself**, like its score or who the opponents are.
  Riot's rules for third-party tools allow general advice and one's own past matches, but no scouting and nothing that uses live data to help.

### Coaching

The page **My goal** is one stat, twenty ranked games, one honest answer.
**My review** (`coach_view.ReviewButton(match_id)`) shows one match against the player's own usual: Form, what went best and worst, the goal so far, and up to three rounds to watch again.
`coach.py` is the pure maths, `coach_moments.py` picks the rounds, `coach_store.py` keeps goals, `coach_chart.py` draws, `coach_view.py` builds the cards and `coach_recap.py` writes the lines on a recap.
The measurements behind the rules are in `docs/coaching-design.md`.

- **Everyone is compared with themselves**, in competitive games of 13 rounds or more: their last 100 games, or those in the same role once there are 20 (`Assets.agent_role`).
  K/D, damage delta, KAST and survival are mostly the scoreline, so they are compared with what the player usually does when their team wins that share of the rounds, and can't be goals.
- **A stat is always `top / bottom` summed over games** (`coach.parts`), and luck is one number per player and stat, `Usual.spread`.
  `usual.error(bottom)` is how far a game or a block strays by luck alone.
  The stats page prints the same usual, and on every range in a picture the right is better, also for a stat where less is better.
- **Never call luck improvement.**
  A goal freezes the usual it started from, counts the next 20 games as one block and gives one verdict at the end, and one that wasn't reached can be extended once to 40.
  Nothing is said about a block before it is complete, because stopping on a good day brings the luck back.
  `tests/unit/test_coach.py` holds the rates to what players are told; change a bar only together with them.
- **Progress is worked out from the rows on every look** (`coach.progress`), so it doesn't matter how or when games arrive.
  Only a final verdict is stored, by whichever look comes first, and never while the match history couldn't be refreshed.
  A game waiting for its round analysis holds its place in the block for `GIVE_UP`.
- **Form is a percentile** of the last 100 analysed games and needs 60.
  Headshot %, ADR and assists per round need no analysis, so goals on those work from the first day.
- **What to work on is public, like what went well.**
  Say it as something to work on, never as a joke at someone's expense, and never call one game a trend.
  Cards are written so that anybody can read them: they name the player and never say "you".
- **A recap's lines** (`coach_recap.notes` for a match, `about` for a night; one `Note` each) are the stat furthest above usual, the one furthest below, and the goal.
  A stat needs `coach.STANDOUT` spreads both with and without allowing for the scoreline, whichever stat it is, so losing badly together gives nobody a line.
  That is two or three players of five once their games are analysed.
  How a goal stands is said under its newest game only, because it is about today.
  A verdict that is due is settled there, after checking for missing games.
  Up and down differ by shape, not only by colour.
- **A control changes the goal of whoever pressed it, never someone else's** (`coach_view._change`).
  Custom ids carry the Discord id of the player a card is about.
  Their press on a private card changes it in place; a press on a posted one, and anyone else's, opens a private one of their own.
- **Goals and reviews open privately only because five of them would flood the channel.**
  📣 **Post** shows them to everyone, whatever they say.
- `player_goals` is emptied from the public site state (`site_export._STATE_DROP`).
- `coach.finding` names one condition that goes with the goal's stat, and only if it beats 95% of shuffles of the same games.
  Say "goes with", never "because of".
- **A round plays inside the review** (`coach_view.WatchButton`), under the words about it, and one at a time.
  Never open another message for it.
  The review is not built again for that: `_as_it_is` sends its message back the way it is, with one more part (`PLAYING`).
  Its pictures stay the same uploads, which Discord only does when the edit lists each by id *and* file name and the gallery names it as `attachment://`; a new upload would make it load again.
  A card can offer rounds of several matches, so a round is always found by its match and its number.
  A posted review belongs to everyone, so a press there brings a private copy with the round in it.
- `coach_moments` reads the saved replay (`round_replay`), says what happened and asks one question.
  Of two rounds of the same kind it takes the one that moved the chance to win more (`win_chance`).
  It can't see aim or utility, so it never judges them.
- The practice cues are `coach_view.CUES`, one line per goal stat.
- Pictures are 300 points wide, about a card on a phone, with no text under 12.
  Use `tests/seasons.py` for made-up players whose luck behaves like the real ones'.

### Where a Player Keeps Dying

**My review** ends with it for the map just played, and the page **My maps** has it for any map: a picture with every death in the place and who it came from, the player's own best spot, and rounds to watch.
`death_spots.py` is the pure maths, `death_map.py` the picture on top of `map_scene.py` (a map cropped to what matters, and the marks on it), `death_view.py` what the two cards share, and `maps_view.py` the page.
The measurements are in `docs/coaching-design.md`.

- **A pile of deaths is not a habit.**
  Everybody dies most where most fights are, so a place only counts when the player dies there clearly more often than everybody else on the same map and side, and clearly more often than they get a kill from there.
- **Everybody else is every saved ranked game on the map**, also those the player wasn't in, for the average on the picture as well as for the made-up players.
  That was measured against taking only the player's own matches: it finds more habits, they come back more strongly, and strangers aren't given one more often.
  So a habit can go when others' games show that everybody dies there.
- **It has to beat luck.**
  Hundreds of places are looked at, so the most striking one always looks like something.
  It is compared with `MADE_UP` players put together from single games of the others at random, and at most `LUCK` of those may have a place as striking.
  A bar per place, like 95%, would find a "habit" in most people who have none.
  `tests/unit/test_death_spots.py` holds it to that.
- **Under `ENOUGH` games on a map nothing is said**, and neither about a habit that the last `LATELY` games don't have.
  In a review nothing at all is shown then; the page says why.
- **Counts, not verdicts.**
  How many of the fights in a place a player wins, or how many deaths are traded, doesn't repeat from one half of their games to the other, so it is only counted and never called good or bad.
- **Attack and defense are never mixed.**
  The habit and the player's own spot are about the same side, and the picture says which.
- All accounts of a person count as them, and only ranked matches with a saved replay do.
- A place is what can be reached on foot within `REACH` metres, so it never goes through a wall.
  Its name is that of the callout nearest to most of what happened there.
- The games of the last few maps stay in memory and are read again only after another game there.
  The review waits `coach_view.DEATHS_SECONDS` for it at most and comes without it after that.
- `tests/deaths.py` has a small map of its own and made-up games on it.

### What to Do on a Map

The page **Our maps** says for each side of a map where to plant, where to fight and where to be careful, as marks on it, with everybody's early deaths next to the squad's below.
**Map** on the match page looks back on one match: what came of the spike on each site next to how often everybody wins there, and who died early where.
`map_brief.build(map_name, members, bot)` is the same as one picture of three lines, small and quick enough for a loading screen, and None when there is nothing to say.

`vstats.py` reads and keeps what vstats.gg says, `map_facts.py` is the pure maths, `map_card.py` draws on top of `map_scene.py`, `map_brief.py` puts them together, and `our_maps_view.py` is the page.
`ability_use.py` is one line in **My review** for somebody who clearly uses fewer abilities on an agent than everybody else.

- **The site is a guest's house.**
  It has no public API, so `vstats.Everyone` asks for few files, one at a time, a second apart, and only about maps the squad plays: 48 on the first day, and then about ten a day at most, because a file is good for a week (`FRESH`) and at most `RENEWED` things are read anew in a go.
  What fails isn't asked for again that day, a refusal or `GIVE_UP` failures in a row leave the whole site alone for a day, and all of that is one line in the log.
  A map that isn't on the site's own list for the act is not asked about, or its missing files would use up those failures every day.
  Nothing we send says who we are.
- **Everything works without it.**
  The brief and the pages then speak of the squad's own games, and "vstats.gg" is only on a picture that uses its numbers.
  `VSTATS=0` stops the asking.
  A new kind of number needs a check that the file says what it used to (`_enough`, `ValueError`), because a page can change any day.
- **None of its data is in the repository.**
  It is read into `DATA_DIR/vstats.json`, and `tests/maps.py` has a made-up map with made-up files.
- **`build` never fetches.**
  `map_brief.warm(maps)` gets what is missing ahead of time and never raises, and `handlers/map_numbers.py` looks after the rest once a day.
- **A heat map is read by its colours** (`read_falls`, `read_holds`), with the minimap we have to take away what is under them.
  It ranks places and says nothing about how many percent die where, since that differs from our games on both teams alike.
- **Our numbers are small.**
  A few hundred rounds on a map are nothing next to a million, so "you do this differently" needs `APART` standard errors, widened for games that go well or badly as a whole, and that has yet to happen on any map.
  Everything else says what everybody's games say, and counts ours next to it without judging.
- **Fight where fights are won, not where they win rounds.**
  In 405 of our matches, winning the first fight was worth the same in every place as far as luck lets one tell, and so was holding a place early.
  Yet the spots from which everybody wins their early fights also held up in ours: 57% of 1,348 won.
  A spot our own games speak against is left out.
- **At most three things are on a map**, each with a shape, a colour and its name beside it, and no legend.
  The brief has two for attack and one for defense, because a spike is only planted on one side.
- **Abilities used are a habit and not a fault.**
  Using more isn't known to win rounds, since who lives longer uses more, so the line gives the numbers only.

### Stats Site (`site/`, `site_export.py`)

A static Svelte site on GitHub Pages that carries every stat the bot shows, for a fixed roster of Riot accounts.
It exists because the cards are a cramped interface, not because the bot was short of Henrik requests.

**Pipeline**

- `.github/workflows/site.yml` runs on a schedule (every 3 hours), on demand, and on pushes to main that touch the site, the exporter or the maths.
  It never runs on the bot's own machine.
- Each run restores the saved database, runs `site_export.py`, saves the database again, builds the site and deploys it.
- `site_export.py` syncs every roster account into the same SQLite tables the bot uses (`sync_light_matches`, `get_mmr`), then analyses full matches newest first until its time budget (`--minutes`) runs out.
  Progress is saved per match, so the next run carries on; `meta.json` reports how many are still pending.
- It writes `meta.json`, `players/<member>.json` (columnar, oldest first) and `formations.json` under `site/static/data/`, which is gitignored and must never be committed.
- The roster is `site/roster.json` if committed, otherwise the `SHOOTY_ROSTER` repository variable.
  It is a JSON list of `"name#tag"` strings or `{"name": ..., "accounts": [...]}` objects, at most 40 members.
- **Adding a player** goes through GitHub, because the static site holds no Henrik key.
  The squad page's "Add a player" form opens the `add-player.yml` issue form prefilled by field id (`riot_id`, `name`).
  `.github/workflows/roster.yml` acts only when someone with write access files the issue or adds the `approved` label to a stranger's.
  `site_roster.py` checks the Riot ID with Henrik (a Henrik outage is never read as "no such account"), appends it to `site/roster.json` one member per line, and the workflow commits it, starts the stats site workflow and closes the issue with a reply.
  The issue body is untrusted and only ever reaches the script through an environment variable.
  `site/src/lib/roster.ts` mirrors the script's checks so a typo is caught before GitHub opens; keep the two and the template's headings in step (`test_site_roster.py` checks the headings).
- **A pull that only changes the site, docs, tests or the exporters does not restart the bot** (`NO_RESTART_PATHS` in `run_python_script.sh`), so a roster commit never interrupts the Pi.
- State between runs is one gzip SQLite file, the `state.db.gz` asset of the `site-data` release.
  Raw Henrik payloads are dropped from it; everything else, including practice coverage, is kept.
  A damaged state file fails the run on purpose instead of rebuilding a site with most of its history missing; delete the release asset to start over from Henrik's stored history.
- Matches go through `ValorantClient.analyse_match`, like the bot's past games: one that cannot be analysed is retried after `RETRY_DAYS` and abandoned after `MAX_ATTEMPTS` (`match_failures.py`).
  A run stops asking when Henrik gives no answer three times in a row, and holds that against no match.

**Rules that are easy to break**

- **PUUIDs never leave the database.**
  Exported rows carry account keys (`<member id>.<index>`), and a possible lurk by someone off the roster becomes `"other"`.
  The saved state file does hold PUUIDs and is a public release asset on a public repository.
- **The exporter shares the bot's Henrik key.**
  It follows the server-reported limit and stops `api_clients.RATE_RESERVE` requests short of it, so the bot always has room.
- **The maths runs in the browser and is a port, not a rewrite.**
  `site/src/lib/stats/` mirrors `trends.py`, `insights.py`, `stack_insights.py` and `position_insights.py` function for function.
  After changing any of those, run `python3 site/parity/generate.py`, then fix the TypeScript until `pnpm exec vitest run` passes in `site/`.
  `tests/unit/test_site_parity.py` fails when the Python changed without the golden files, and `parity.test.ts` fails when the TypeScript disagrees with them.
- **"Now" on the site is `meta.generated_at`, never the visitor's clock**, and day and week buckets use `meta.timezone`, so everyone sees the same numbers.
- **Wording follows the cards**: association only ("tends to", "possible lurk"), sample sizes always shown, nothing concluded below the `MIN_*` thresholds, a dash where a stat was not measured.
  The site speaks in the third person with the player's name.
- **View state lives in the URL query string**, so every chart is linkable.
- **A site stack can have any number of members**, unlike the card's five slots: a game counts once two or more of them shared a team.
  With six or more selected nobody can all play together, so the formations' "all selected" filter is hidden.
  Member colours come from `memberSlots`: one fixed slot per member while the roster fits the eight-colour palette, otherwise slots in roster order among the selected, and a ninth selected member is drawn gray with a note rather than reusing a hue.
- SvelteKit 3 specifics: there is no `svelte.config.js` (configuration is in `vite.config.ts`), `#lib/...` imports need their file extension (`'#lib/data.js'`), and `resolve()` takes route ids without a trailing slash.
- `BarList.svelte` is a real table laid out as a CSS grid with explicit ARIA roles; keep both, since long labels must wrap and the table must stay a table to assistive technology.

### Configuration:
- `HENRIK_API_KEY` (required by Henrik), `VALORANT_REGION` (default `na`).
- `HENRIK_REQUESTS_PER_MINUTE`: leave it unset and the client follows the limit Henrik reports for the key (`x-ratelimit-limit`), starting from 30 until the first response; set it only to pin a lower cap.
- `DATA_DIR` (default `data`): where the database and cached geometry live.
- `TRENDS_TIMEZONE` (default `US/Pacific`), `TRENDS_SYNC_INTERVAL_HOURS` (default `3`, `0` disables the background sync and the analysis of past games).
- `VSTATS` (default `1`, `0` stops reading what everybody's games say about a map from vstats.gg).
- `RECAP_ROUNDS` (default `1`, `0` stops posting rounds under match recaps, their thread, and the reel of a night).
- `MAP_BRIEFS` (default `1`, `0` stops posting a map's brief when a match on it starts).
- `REPLAY_VIDEOS_GB` (default `2`, about 60 matches on the map or 21 in 3D): how much disk round videos may take.
  With `0` none are kept and past matches get none.
- `REPLAY_3D` (default `1`, `0` shows every round on the map).
- `REPLAY_INBOX_PORT` (default `0`, off): where replay files from the home network are taken in.

## How Our Stats Match tracker.gg

These definitions were checked against tracker.gg, player by player, on a real match.

- **KAST** counts a round with a kill, an official assist (`kill_events[].assistants`), survival, or a trade: a teammate kills your killer within 3 seconds.
- **Multi-kills** are rounds with three or more kills, however far apart. A round with two is not one there; we store those as `multikills_2k`.
- **First kill and first death** come from the kill timestamps, not from the order Henrik lists events in.

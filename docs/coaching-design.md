# Coaching: post-game reviews, goals and VOD pointers

Status: built, except for the parts under "Not built yet".
This is the measured design behind it.
"What was built differently" lists where the code departs from it and why, and `CLAUDE.md` ("Coaching") has the rules to keep when changing it.

## What it does

After each game, the recap says who was far above or below their own usual and how each goal stands.
A player can open a review that says how the game compared with their own usual, names one strength and one thing to work on, and lists the rounds worth rewatching.
They can turn any suggested stat into a goal, and the bot tracks it after every game and says when they have really improved.

Every number below marked "measured" comes from the six roster players on the stats site: 2,507 analysed competitive games, read on 2026-12-21.

## What was built differently

- **Luck rates, measured again on the finished code.**
  On resampled real games with the goal on the weakest recent stat (2,100 goals), "Improved" came up 7% of the time at 20 games and 7% at 40.
  A player who extends after a miss gets two tries, and 11% reach "Improved" at one of them.
  "Slipped" came up about 5% of the time, and at least "Looking better" 18%.
  Players are told that luck "rarely" gets that far, which stays true.
- **Things to work on are public.**
  The first design kept lows and goals private.
  The owner decided there is no need to shy away from showing them, so the recap shows both.
  A goal and a review open privately, because five of them would flood the channel, with a button to post them.
- **A line on the recap needs 1.64 spreads, not 1.28, both with and without allowing for the scoreline, whichever stat it is.**
  Otherwise the recap would call "0.9 K/D" a high because the game was a crushing loss, and give a whole team a low for losing badly together.
  Measured on 1,750 player-games: without allowing for the scoreline in every stat, 19% of games lost by eight rounds or more had a low, against 13% of close games.
  With it, 12% and 14%.
  On 47 real matches 37% of players have a line, 27% up and 13% down.
  Only five of the nine stats could be compared in 109 of those 150 games.
  For made-up players with all nine it is 49%, and for the 41 real games that had all nine it was 59%, so two or three players of five.
- **Only games of 13 rounds or more count**, so remakes and early forfeits don't.
  28 of about 2,900 competitive games were shorter.
- **A goal needs 40 games behind its baseline.**
  With fewer, the spread that sets the bars is a guess itself.
  Headshot %, ADR and assists per round need no round analysis, so almost everyone can start at once.
- **Verdicts compare the numbers as they are shown.**
  Nobody reads "11.2%, goal 11.2%" next to a no.
- **A game waiting for its round analysis holds its place in the block for seven days.**
  After that the next game takes it.
- **Rounds to rewatch are read from the saved replay, not from a table of moments.**
  The replays already hold every kill, time and place, so better rules apply to old matches as well.
- **The card says nothing when no condition stands out**, to keep the text short.
  Stack size, weekday, agent, role and map are checked.
  Game of the session, time of day and days since the last game are not, because they don't beat luck.
- **When an improvement mostly comes from playing another role, the verdict says so.**
- **The review shows the last eight Form scores, not five**, with the results under them.

## Not built yet

- What was different about a single outlier game.
- Thrown rounds, comebacks and upsets as rounds to rewatch.
  The replay cards name them.
- Trade stats, and a goals page on the site.

## Principles

1. **Compare players with themselves.**
   The reference is their own last 100 analysed competitive games, not the squad and not a rank average.
2. **Never call luck improvement.**
   Praise only works if it is earned, so a goal has to clear a bar that luck rarely clears.
3. **Say a low as something to work on.**
   It is shown like a high, never as a joke at someone's expense, and one game is never called a trend.
4. **One thing at a time.**
   One strength, one focus and one active goal.
5. **Say what goes with a stat, not what caused it.**
   This keeps the wording rule the insights cards already follow.
6. **Keep the recap small.**
   The boxed 3.0.0 queue was undone because it was too much, so a player gets at most three short lines and the review sits behind a button.

## Which stats are worth using

I tested 25 stats.
"20-game swing" is how much the stat moves between two honest 20-game samples through luck alone (one standard error).
"Real movement" compares how much 20-game blocks actually differ with how much they would differ if the games were shuffled: 1.0 means the changes are all luck.
"Decided by the result" is how much of the stat's game-to-game variation is explained by the share of rounds the team won.

| Stat | Typical level | 20-game swing | Real movement | Decided by the result | Use |
|---|---|---|---|---|---|
| Headshot % | 19.1% | 1.6 pts | 2.7 | 0% | Goal |
| First-death rate (share of rounds) | 10.3% | 1.6 pts | 1.5 | 5% | Goal |
| Rounds with 2+ kills | 17.7% | 2.0 pts | 1.4 | 8% | Goal |
| ADR | 135 | 7.8 | 1.6 | 7% | Goal |
| Assists per round | 0.28 | 0.03 | 1.6 | 5% | Goal |
| K/D | 0.97 | 0.09 | 1.3 | 35% | Review only |
| Damage delta per round | -4 | 9.4 | 1.4 | 28% | Review only |
| KAST | 70% | 2.6 pts | 1.1 | 30% | Review only |
| Survival | 27% | 2.8 pts | 1.0 | 54% | Review only |
| Ability casts per round | 2.2 | 0.13 | 2.6 | 2% | Context only: set mostly by agent, and easy to game |
| Opening duel win % | 48% | 5.6 pts | 1.0 | 7% | Not used: too noisy |
| Clutch % | 16% | 5.4 pts | 1.0 | 11% | Not used as a stat, but clutches make good VOD pointers |
| Pistol round win % | 51% | 7.7 pts | 0.7 | - | Not used: team stat, two rounds a game |

So there are **five goal stats** and **four review stats**.

Three things follow from the table.

- **Headshot % is an excellent goal but a poor explanation for losing.**
  It moves for real and the result does not distort it, but it barely differs between wins and losses (effect size 0.10, against 1.04 for K/D).
  The bot should track it gladly and never imply that raising it will win games.
- **KAST and survival mostly describe the scoreline.**
  They are only useful after allowing for how close the game was.
- **First-death rate is the best "play smarter" goal.**
  It is trackable, personal and points straight at rounds to rewatch.

Trade stats (trade kills, share of deaths traded) would be strong additions.
They exist, uncommitted, in the `claude/trade-stats` worktree, but that branch starts from pull request #80 while `main` is at #93, and it predates analysis version 3.
Port the trade detection rather than merging the branch, then run the same test before offering them as goals.

## The game score

The score is called **Form** and runs from 0 to 100.
**Form 72 means "better than 72% of your own last 100 games".**
It is a percentile, so it needs no explanation and no invented scale.

It ranks this weighted sum, where each part is the gap from the player's usual divided by that stat's normal game-to-game spread, capped at 3 either way:

| Part | Weight | Rewards |
|---|---|---|
| Damage delta | 35% | Winning fights |
| KAST | 25% | Contributing every round |
| First kills minus first deaths | 20% | Opening the round well |
| Rounds with 3+ kills | 10% | Taking over rounds |
| Assists per round | 10% | Playing with the team |

- **It tracks good games.**
  Measured: picking a random win and a random loss, the win has the higher raw score 78% of the time.
  ACS manages 64%, and K/D 79%.
- **It can disagree with the result.**
  Measured: 25% of losses still scored 60 or more, and 17% of wins scored 40 or less.
  "You played well in a loss" is one of the most useful things the bot can say.
- **The weights are a judgement, on purpose.**
  Weights tuned to predict wins put 62% on not dying, which would teach people to hide.
- **Headshot % is left out.**
  It barely differs between wins and losses, so it says little about whether a game went well.

Form always averages about 50, because the baseline moves with the player.
It answers "was that a good game for me?".
Goals and trends answer "am I getting better?".

A player needs 60 analysed competitive games for a score.
Below that, the review shows each stat against their usual and says how many games are left.

## The review

**In the channel**, a player's row on the recap gains a line for each of these, when there is one:

> ▲ 38% headshots, usually 24%
> ▼ To work on: first to die in 24% of rounds, usually 11%
> 🎯 Headshot %: 25.1% so far, goal 26.6% (8 of 20 games)

It also gains a **My review** button beside Advanced Stats.
Pressing it opens a private card for whoever pressed it, so one button serves the whole stack.

**The review** shows:

1. Form, the last five Form scores, and a line when Form and the result disagree.
2. One strength and one focus, each with this game's value and the usual value.
3. The active goal, if any.
4. Up to three rounds to rewatch.
5. Buttons: **Work on this**, **My goal**, **My trend** and **Post**, which shows the review to everyone.

A stat is named as a strength or focus only when it is at least 1.28 spreads from usual.
Measured, before the adjustments below: 43% of games have a strength at that level, 40% have a focus, and 27% have neither.
With neither, the card says "A normal game for you" and shows only the goal.

Two adjustments keep this fair.

- **Role.**
  Openings depend on agent.
  Measured: one player takes first kill in 15% of rounds on Neon and 9% on everything else.
  Compare with games in the same role when there are at least 20, otherwise with all games, and say which was used.
  Read roles from valorant-api.com, which the bot already uses for maps: a hard-coded list missed Hush.
- **Closeness.**
  K/D, damage delta, KAST and survival are compared with what the player usually does in games with that share of rounds won.

The recap of a session says the same about the whole night, one line up and one down for each player.
Its games are added up before they are compared, each role against its own usual, so several games have less room for luck than one.
Measured on real histories: 10% of a single game's comparisons reach the bar for a line, 12% for three games together and 14% for five.
In made-up histories without any form it stays between 10% and 12%, so the rise comes from neighbouring games being alike.

## Goals

### The problem to avoid

The obvious version is "your weakest stat lately is X, beat it over your next 20 games".
I ran it on shuffled games, where nothing real can change.
**It announced an improvement 80% of the time.**
A stat picked because it was unusually low tends to drift back up by itself.

### The rule

1. When a goal starts, freeze the baseline: the last 100 analysed competitive games.
2. Track the next 20 games as one block.
3. Give a verdict once, at game 20.
   The player can extend to 40 games.

| Verdict | Bar | Chance of passing by luck |
|---|---|---|
| **Improved** | 1.64 standard errors better than the baseline | 6% |
| **Looking better** | 1 standard error better | 17% |
| **No clear change yet** | Anything between | |
| **Slipped** | 1.64 standard errors worse | Not measured, expected to be similar |

Those luck rates held even when the goal was the player's weakest recent stat.
They are per verdict, so extending to 40 games gives luck a second try and raises the total a little.

How often a real improvement is recognised:

| Real change | Improved at 20 games | Improved at 40 games |
|---|---|---|
| Headshot % up 3 points | 56% | 74% |
| Headshot % up 5 points | 87% | 97% |
| First-death rate down 3 points | 55% | 75% |
| ADR up 12 | 42% | 58% |
| Rounds with 2+ kills up 4 points | 60% | 79% |

Twenty games is about two to three weeks at the roster's current pace.

### A real example

If one of the roster had set a first-death goal 20 competitive games ago:

- Baseline 14.5% of rounds, "Improved" at 11.2% or lower.
- Result 10.2%: 42 first deaths, where the old rate would have given about 60.
- It fell on both main agents (Neon 16% to 10%, Hush 15% to 9%), so it was not an agent swap.

That is the moment for real praise: "**Improved.** You were first to die in 10.2% of rounds, down from 14.5%. That is about 18 fewer first deaths in 20 games."

### Between checkpoints

After each game the card shows the game's value, whether it was inside the player's normal range, the block so far, and games left.
It gives no verdict early, because checking after every game and stopping on a good day would bring the luck back.

### Choosing a goal

- The bot suggests up to three stats, starting with those furthest below the player's usual.
- The player can pick any of the five goal stats instead.
- One goal is active at a time, since tracking several multiplies lucky passes.
- A goal is public.
  Every recap of a game that counts says how it stands, and celebrates one that was reached.
  Only its owner can change it.

### What each goal asks them to watch for

These cues are a first draft and need a player's eye.

| Goal | In the replay | Practice cue |
|---|---|---|
| Headshot % | Where was the crosshair before the enemy appeared? | Head height on every corner. Team Deathmatch counts toward tracking |
| First-death rate | Was a teammate close enough to trade? Was there utility left? | Let utility or a teammate go first |
| Rounds with 2+ kills | After the first kill, did you reposition or hold the same angle? | Move after every kill |
| ADR | Which rounds had no damage at all? Where were you? | Be in the first or second fight |
| Assists per round | Did your utility land when teammates were fighting? | Use utility for someone, not alone |

Free-for-all Deathmatch publishes no hit data (0 of 678 stored games), but Team Deathmatch does (63 of 63).
So a headshot goal can show Team Deathmatch as a separate practice line, never mixed into the verdict.

## Rounds to rewatch

Tested on one real match: Sunset, 21 December, lost 11-13.
The replay viewer can skip between rounds, so "round 24, 0:53" is enough to find a moment.
Riot says replays expire when the next patch ships, so pointers belong in the review on the night.

### What the data can and cannot time

| Moment | Available? |
|---|---|
| Kills and deaths | Yes. All 163 kills had a time in the round, a time in the match and the positions of the players still alive |
| Plants and defuses | Yes, with time and place |
| Who was near you when you died | Yes, as a straight line. It ignores walls and height |
| Who had the numbers advantage, second by second | Yes, worked out from the deaths |
| Loadout value per round | Yes |
| Headshots per round | Yes. 252 of 264 damage entries said where the hits landed |
| Assists | Yes, timed by the kill they helped with, but not which ability was used |
| **When utility was used** | **Not from match data.** Neither match endpoint has a time for it, and the per-round counts were empty for all 240 player-rounds in both. Only whole-match totals exist. A player's own replay file does hold it, see "Full replays" below |
| Aim, crosshair placement, movement, comms | No. That is what the replay is for |

So from match data alone the bot can never say "you flashed late".
It can say "you died first at 0:11 with nobody within 18 m", and ask whether utility was left.

### Team moments

- **Thrown rounds**: lost after being two or more players up.
- **Comebacks**: won after being two or more players down.
- **Upsets**: the result went against a loadout gap of 6,000 or more, which `_identify_swing_rounds` already finds for wins by the poorer team.

The Sunset match gave two thrown rounds in a game lost by two:

- Round 12, 0:14: up 5v3, lost.
- Round 24, 0:53: up 4v2, lost to a defuse. This was the last round.

It also gave three upset wins (rounds 4, 17 and 22).

### Personal moments

- **First deaths**, with the time, whether anyone traded within 3 seconds, and the nearest teammate.
- **Deaths while two or more players up**, in rounds that were then lost.
  In rounds that were won, these are mostly harmless and would drown the list.
- **Rounds with 3+ kills**, so players study what worked as well.
- **Clutches**, won and lost.

Real output for one player in that match:

- Round 20, 0:11: died first, not traded, nearest teammate 18 m away. Lost.
- Round 24, 0:48: 3 kills in 31 seconds, but the round was lost from 4v2.
- Round 7, 1:02: 3 kills in 5 seconds. Won.

Show at most three, choosing those that match the goal first, then the focus, then the strength.
Each comes with one question to answer, not a verdict: the bot knows what happened, not why.

### Rounds that did not go as expected

A loadout gap and a head count are simple rules, and they find the right kind of round.
The chance to win the round (`docs/win-chance.md`) decides between two rounds of the same kind, like two first deaths that nobody traded.
It takes the one that cost the most, where the later one used to win.
It doesn't decide between kinds, because most deaths cost about the same and the reasons to look at them differ more.

### Saving them

The raw payload is evicted later, so moments must be saved when the match is processed.

The newer v4 match endpoint also returned two useful things for this match: the real attacking and defending side of each round, which the bot now has to infer, and a per-player performance breakdown with trades and utility use.
I have seen it for one match only, so check that it is always there before relying on it.

## The round on a map

Prototyped on the same Sunset match, using the real minimap and agent icons from valorant-api.com.

### What the positions are

Every kill, plant and defuse records where each living player stood and which way they faced.
Checked on this match:

- All 1,225 recorded positions landed on the walkable part of the map.
- In 156 gun kills, the killer's recorded facing was within 15 degrees of the victim every time, and typically within half a degree.
- A round has about 8 of these snapshots.
  The typical gap between them is 5 seconds, but one in ten is longer than 15 seconds and the longest was 58.
- Nothing is recorded before the first kill, about 10 seconds in, or between snapshots.

So the snapshots are exact and everything between them is a guess.

### One video, shared by the whole stack

Every round of a match is a video in the thread on its recap.
It names everyone in the match and singles nobody out, so each round is drawn once, instead of once per player.

The video stops for a second on every kill, runs at normal speed around it and is sped up in between.
Each stop is a recorded snapshot, so pausing there shows exact positions.
It names the killer and the victim and draws an arrow in the killer's team colour, so it is plain who shot whom.
When people are bunched up a magnifier opens beside the fight, and the map stays whole so lurkers and the other site are never out of sight.
That makes a typical round about 30 seconds instead of over a minute.
Around the map it shows who is alive, what everyone bought, the kill feed with weapons and headshots, and the key moments.
Everyone starts at their own spawn and is where the first snapshot has them exactly on time.
When the first kill comes too early for that, the video starts a few seconds before the barriers drop, while people take up positions.
Between snapshots, players move along the shortest walkable route at a pace the game knows, never through walls, and wait out of the enemy's sight when there is time to spare.
Nothing in the picture needs a legend: a mark that can't say what it is by itself is a word instead.
Players used to be faded while their position was estimated, but that needed a note to explain it and pulsed at every kill, so it was dropped.

The thread stars the five rounds that say most about the match.
These are marked in words, with a shape and a colour:

- first blood and first death
- trades, with the seconds they took, and deaths nobody traded, with the distance to the nearest living teammate
- 1v1s and clutches, with who won
- 3+ kill rounds
- leads of two or more players that were lost, and deficits of two or more that were won

Where one player keeps dying across many games on one map is a picture of its own, see below.

### Rules

- Never describe an estimated path as what someone did.
- Prefer a believable faster move to a jump, since dashes and boosts exist.
  Only what nobody could do on foot is shown as a teleport, with one short blink right before the next snapshot.
- Never let a guess look like a fight: enemies don't wait face to face or brush past each other unless they were recorded that way.
- Name everyone in the stack and nobody else: strangers are only ever an agent, never a name.
- A personal review can still point at one player's moments, by opening that round.

### Cost

| | Measured on a Mac |
|---|---|
| A 1:17 round as a 40 second video | 1.6 MB, against Discord's 10 MB default for bots |
| The longest round in seven matches, 2:12 | 48 seconds, 2.1 MB |
| Memory while making it | About 60 MB in the bot and 75 MB in `ffmpeg` |
| Time to make it | About 3 seconds for either round |
| Saved replay for a whole match | 5 to 15 KB compressed |

The Pi will be several times slower and has not been measured.
Videos are made in processes of their own, after each match and in quiet times, and kept on disk.
Pillow does the drawing and already arrives with matplotlib.
Videos need the system's `ffmpeg`, which `setup_pi_env.sh` installs; without it there are none.
Every match processed from the first release on is saved, because raw payloads are evicted and this is what makes old rounds replayable.

### Where players can work on it

Discord can show pictures and buttons, but it cannot let someone drag players around.
A round page on the stats site could: a play and scrub bar, moving agents, drawing lines, and a link back to the Discord message.
The exact snapshots are small enough to publish as data.
Publishing them means rounds become public, so it needs a decision first, and strangers must stay unnamed.

## Where a player keeps dying

The question is whether a player dies in one place more than others do, and whether that is a habit or a few bad rounds.
It was measured on the seven linked players and seven maps, which is 45 pairs of a player and a map with 10 to 30 ranked games.

### What didn't hold up

- **The biggest pile of deaths** is where everybody fights, so it says more about the map than about the player.
- **A bar for each place**, like "more often than 95% of the others": with hundreds of places to choose from it finds a habit in 30 to 90% of made-up players who have none.
- **The named places of the map** as they are: they are of very different sizes, and circles of 8 metres on foot around any point find more that comes back.
- **How many of the fights there are won, and how many deaths are traded**: neither comes back in a player's other games, so both are only counted.
- **Guns**: no place had deaths that were clearly to one kind of gun.

### The rule

Take the place where a player fights the most in excess of what everybody else does there on the same side, among those where they die at least 1.5 times as often as they get a kill.
It counts if at most 2.5% of made-up players have a place as striking.
A made-up player is put together from single games of the others at random, as many as the player has, so they have no habits.
It also needs 5 deaths, in a third of the games, and one in the last 5 games.
Their own best spot is the same with kills instead of deaths, on the same side.

| Bar | Pairs with a habit | Again in the other half of the games | Deaths there, next to others | Strangers with a "habit" |
|---|---|---|---|---|
| 1% | 8 of 45 | 81% | 1.7 times | 1 to 3% |
| 2.5% | 12 of 45 | 77% | 1.6 times | 2 to 5% |
| 5% | 16 of 45 | 77% | 1.6 times | 5 to 8% |

The games of the 17 pairs with 20 or more were cut into two random halves, 40 times.
"Again" is a place found in one half where the player dies more often than others in the other half too.
By luck alone that would be half of them at most, with as many deaths as others.
Random halves show that it is more than luck, not that it lasts: the first half of a player's games against the second gave too few habits to say.
The strangers are put together from single games of people the bot doesn't know.
At the bar that was chosen every one of the seven players has a habit on at least one map, and one or two of the twelve will be luck.

With 5 or 6 games on a map a third of what was found was luck, so nothing is said before the tenth.

### Who everybody else is

Either every saved game on the map, or only the matches that the player was in, which leaves nine others a game and the same friends in most of them.

| | Every saved game | Only the player's matches |
|---|---|---|
| Pairs with a habit | 12 of 45 | 7 of 45, 6 of them the same |
| Found in half of the games | 15% | 10% |
| Again in the other half | 77% | 74% |
| Deaths there, next to others in the same matches | 1.6 times | 1.4 times |
| Strangers with a "habit" | 3.3% | 2.9% |
| A random teammate from each game with a "habit" | 4.8% | 1.0% |

Every saved game is better: it finds more, and what it finds comes back more strongly in 99% of the times that the pairs were drawn again.
That stays so when the other one gets a looser bar, with which strangers have more false habits than here.
For a player's own spot the two are about equal.
The price is the last line: when a whole team plays a map in its own way, that looks like a habit of its players a little more often.

### Limits

- A death counts where it happened and with whoever was near at that moment.
  Why the player was there, and what utility was used, is not in the data.
- "Others" are everyone in the saved games on the map, whatever agent they play, and every one of those games had somebody of the squad in it.
  A place that comes with an agent can look like a habit of the player.
- Seven players are few, so the rates above are rough.

## Showing the real VOD

The bot cannot post Valorant's own replay.
Riot says replays can only be played in the client, and only on the patch they were recorded on.

What can appear in Discord:

- **The map pictures above**, for every game, with no work from anyone.
- **A recording someone already made.**
  A player links a YouTube video once and gives the time the first round starts.
  The bot knows when every kill happened in the match, so it can link each moment to the right second.
  Reports on Discord's forum say its built-in player ignores the start time, so these links should open YouTube.
  Test the timing on a real recording: one offset may not hold if the recording was cut.

### Full replays, a later experiment

The game saves downloaded replays as `.vrf` files, and those hold far more than match data.
`vrfkit`, an open source reader (Apache-2.0), says it exports movement, when and where abilities were cast, and how long smokes and walls lasted.
OP.GG also offers a 2D replay built from replay data.

With one, the time lapse would be real movement instead of guesses, and utility timing would become possible.
The catches:

- A player on PC has to download the replay in the game and upload the file, within the same patch.
- The format changes with patches, so the reader needs updating each time.
  Its newest supported build had been checked on two replays, and one passed every check.
- It is written in Rust and must never be compiled on the Pi.
  A GitHub Actions job is the natural place to run it.
- It is unofficial, and I have not checked it against Riot's terms.
- File size is unknown, and Discord limits uploads.

Try it on one real file before planning around it.

## What goes with good and bad games

This is the easiest part to get wrong.
Checking eight kinds of condition across ten stats made 2,200 comparisons.
238 looked notable, but shuffled games produce 94 by luck alone.

| Condition | Beats luck? |
|---|---|
| Agent and role | Yes, clearly, for every group of stats |
| Stack size | Yes for fragging stats |
| Weekday or weekend | Yes for fragging stats |
| Map | Only for ability casts |
| Game of the session, time of day, days since last game | No |

Stack size and weekday may be the same effect, and fragging stats move together, so treat those two as weaker.

The rule:

- Look only at the player's goal stat.
- Shuffle the player's games within 50-game stretches and keep a finding only if it beats 95% of shuffles across every condition checked.
- Each side needs at least 8 games.
- Otherwise say "Nothing stands out yet".

Measured for headshot %, two of six players have a finding.
One hits 23% on Killjoy and 28% on everything else (36 and 164 games).
Another hits 15% on duelists and 18% otherwise.
The other four would see "Nothing stands out yet", which is the honest answer.

**Single outlier games** usually have no findable cause.
Weapon choice, the obvious suspect for headshot %, explains only 3% to 12% of it.
So for an outlier the card lists what was different (agent, weapons, stack, warm-up) as things to check in the replay, and claims nothing.

## How it fits the code

This was the plan.
`CLAUDE.md` describes what was built.

| Piece | Where |
|---|---|
| Form, strengths, goal verdicts, conditions | New `coach.py`: pure maths, no Discord, no numpy |
| Cards and buttons | New `coach_view.py`, with `DynamicItem` controls that survive restarts |
| `/shootycoach` | `commands/trend_commands.py` |
| New stats (first-death rate, assists per round, 2+ kill rounds) | `trends.STATS`, so trends, insights and the site get them too |
| Goals, round pointers and snapshots | New tables in `database.py` |
| Moment and time lapse | New `round_replay.py` (pure positions and routes) and `round_chart.py` (Pillow) |
| Where a player keeps dying | `death_spots.py` (pure), `death_map.py` (Pillow), `death_view.py` and `maps_view.py` |
| Recap line and button | `match_tracker.py` and `recap_view` in `replay_posts.py` |

```sql
CREATE TABLE player_goals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    discord_id INTEGER NOT NULL,
    stat TEXT NOT NULL,             -- trends.STATS key
    started_at TEXT NOT NULL,       -- only games after this count
    baseline_value REAL NOT NULL,   -- frozen at the start
    baseline_spread REAL NOT NULL,  -- per-game spread, sets the bars
    baseline_games INTEGER NOT NULL,
    block_games INTEGER NOT NULL,   -- 20, or 40 once extended
    status TEXT NOT NULL,           -- active / improved / better / flat / slipped / dropped
    closed_at TEXT
);

CREATE TABLE match_moments (
    puuid TEXT NOT NULL,
    match_id TEXT NOT NULL,
    round_number INTEGER NOT NULL,
    kind TEXT NOT NULL,             -- first_death / advantage_death / multikill / clutch / thrown / comeback / upset
    round_ms INTEGER,
    detail TEXT,                    -- JSON
    PRIMARY KEY (puuid, match_id, round_number, kind)
);
```

Things to watch:

- Changing `trends.py` means regenerating the site's parity files.
- Games played outside a stack arrive through the 3-hour sync and need round analysis before they count toward a goal.
  The card should say how many are pending.
- Moments cannot be rebuilt for old matches whose payload is gone, so pointers start from the release.
- No extra Henrik requests are needed for games the tracker already fetched.

## Build order

1. **Form and the review.**
   `coach.py`, `/shootycoach` and the My review button.
2. **Goals.**
   The table, the per-game line and the verdict.
3. **Rounds to rewatch.**
   Start saving moments and snapshots as early as step 1, so there is history to show.
4. **The round on a map.**
   Built: the moment and the round played back, for the whole stack, and where a player keeps dying.
5. **What goes with it.**
   Conditions for the goal stat.
6. **Trade stats**, then a round page and a goals page on the site.

Each step ships on its own.
The luck rates above should become tests: shuffle a fixture of real games and fail if a goal passes too often.

## Limits of the evidence

- Six players at Gold and Platinum, all from one friend group.
- The history reaches back to 2022, so some "real movement" is years of change rather than weeks.
- The closeness adjustment holds up on 2,216 real player-games: K/D and damage delta stray from what it expects by 1.08 and 1.04 of the spread it states, where 1 is exact.
  Survival strays by 1.16, measured on far fewer games.
- Round replays have been run on eight real matches on eight maps, 173 rounds in all, but not yet on the Pi or in a real Discord channel.
- `vrfkit` has not been run. What it can do is taken from its own README.

## Decided

Form stays in the review, which a player can post.
Showing it beside each name in every recap would add banter, but in the 21 December Sunset loss it would have posted a 5 next to someone's name.

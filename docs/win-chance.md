# The chance to win a round

`win_chance.py` says how likely a team is to win a round at every moment of it.
Every kill, plant and defuse moves that chance, and the play of our team that moved it most is the play of the match.
This page is about where its numbers come from, how far they can be trusted and what they must not be used for.

## The data

The numbers were fitted once, in December 2026, to 405 saved matches from October 2025 on.
All of them have halves of 12 rounds.
They have 8,549 rounds with 63,207 kills, and it is known who attacked in 8,479 of them.
The matches themselves aren't in the repository, only the numbers are.

A round is one event, not two: a chance of 70% for one team is 30% for the other.
So every round went in once, from the side of the attackers.

## The formula

While both sides have somebody left, the log-odds that the attackers win are a sum of seven terms.

| Term | Before the plant | After it |
| --- | --- | --- |
| Always | 0.14 | 0.25 |
| Attackers alive | 0.46 | 0.55 |
| Defenders alive | -0.55 | -0.67 |
| Logarithm of the attackers alive | 1.94 | 2.02 |
| Logarithm of the defenders alive | -1.72 | -1.57 |
| Share of the time that is gone, to the third power | -0.91 | 3.04 |
| Logarithm of the attackers' gear over the defenders', times a tenth of the players alive | 1.65 | 1.5 |

The time is 100 seconds before the plant and 45 after it.
Gear is the average value of what those who are alive bought, plus 500 credits.

Three things are added to that:

- Whoever just got a kill can still be traded.
  That is worth 0.42 of log-odds, divided by the players on the smaller side, and fades within about 5 seconds.
- When all attackers are dead and the spike is down, the defenders win half of the rounds with 6.9 seconds left and nearly all of them with 15.
  The slope is 0.6 a second.
- Without a plant the attackers run out of time.
  Their chance is halved 99.5 seconds into the round, with a step of 2 seconds.

A round is decided once the attackers are gone without a plant, once the defenders are gone, with a defuse, or when the time is up.
What happens after that changes nothing.

A defuse is valued from when it began, 7 seconds before it was done.
Otherwise half of its worth would be the clock running down while somebody was already on the spike.

## How well it holds

The check left whole matches out: ten times, a tenth of the matches was predicted from the rest.

| | Log loss | Brier score |
| --- | --- | --- |
| Always the same chance | 0.691 | 0.249 |
| How many players a team is up | 0.474 | 0.157 |
| A smoothed table of players alive and spike | 0.466 | 0.154 |
| The formula without gear | 0.462 | 0.152 |
| The formula | 0.444 | 0.146 |

What it calls 70% happens about 70% of the time.
The last column is one standard error, counting each match as one.

| Predicted | Happened | Give or take |
| --- | --- | --- |
| 4% | 4% | 1 |
| 15% | 15% | 1 |
| 25% | 25% | 2 |
| 35% | 35% | 2 |
| 46% | 46% | 2 |
| 55% | 53% | 2 |
| 65% | 64% | 2 |
| 75% | 74% | 2 |
| 85% | 84% | 1 |
| 96% | 96% | 1 |

It was also compared at every second of every round, not only right after a kill.
It holds there too, before and after the plant, except for the last 4 seconds without one.
There the attackers still had 15% with the time already up, which is what the third addition is for.
It was fitted after the check above, and it changes next to nothing in it, because so few kills come that late.

Drawing the matches anew 200 times gives the range of a few chances:

| Moment | Chance | 95% range |
| --- | --- | --- |
| Attackers, five against five at the start | 51% | 49 to 52 |
| Attackers, five against four after 20 seconds | 71% | 70 to 73 |
| Attackers, one against one, 10 seconds after the plant | 54% | 50 to 59 |
| Defender alone against three, spike down | 3.5% | 3 to 4 |
| Attackers with pistols against rifles | 12% | 10 to 14 |

## Where it is weak

- **Long odds are rough.**
  Someone alone against four was given 2.0% and won 0.9% of 2,345 rounds.
  Against five it was 0.7% and 0.4% of 1,118.
  So the pictures never say less than 1%.
- **The last seconds without a plant rest on about 200 rounds.**
  The halfway point could be anywhere from 97 to 103 seconds.
- **It is about players of this group's level**, because every match had some of them in it.
- **It knows nothing about places, aim, health, abilities or ultimates.**
  It says what teams make of such a moment on average, never what a team should have done.

## The whole match

`match_chance` treats every round that is left as a coin toss.
Weighing in the score so far made predictions on unseen matches worse, whatever the weight, so it doesn't.
A round's stakes are the difference that winning it instead of losing it makes to the match.

## Plays

A play is one stretch of a round that one player did the most in, so a clutch or a chain of kills counts once.
What teammates added meanwhile is theirs.
Once somebody is the last one alive, everything is theirs, waiting for the spike or the clock included.
Only rounds that were won have plays, because a great play in a lost round turned nothing.
In words a player has all the kills they made in the round, also those from before the stretch, or an ace would be called four kills.

Its worth is the change in the chance to win the round, times one plus the stakes of the round.
A plant hardly moves the chance by itself, so it never makes a play of its own.
A defuse with enemies alive does, and one on an empty site doesn't.

The play of the match is always one of our own team, and is left out when none of them had one worth at least 0.5.
They had one in 384 of the 405 matches: in 106 somebody won alone against two, in 61 against three and in 8 against four.
What an opponent did shows up with the rounds that mattered, from three kills, a clutch or a defuse up.

The two rounds under a recap are the play of the match and the lost round that turned the most (`round_picks.py`).
Going by the most striking thing in a round instead, as before, showed the play of the match in 215 of those 384 matches.

As an accolade it is given when it stands out from the best plays of other matches, which came to 83 of the 405.

## Not a stat of a player

Added up over a match, the changes a player made say little that is new.
76% of it is explained by ACS, K/D and the score of the match, and it goes 0.87 with kills minus deaths.
It is also less steady than ACS: 14% of the differences are between players and not between their games, against 19%.
Over blocks of 20 matches a player's number moves hardly more than luck alone would make it.

So it is used for single plays and rounds, and never as a rating.

## Fitting it again

Do it when there are many more matches, or when Riot changes the timers, and change every number at once.
Leave whole matches out for the check, not rounds, and compare with the tables above.
`test_win_chance.py` makes sure that this page has the numbers the code has.

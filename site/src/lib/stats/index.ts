// The bot's statistics maths, ported to plain TypeScript (no Svelte, no DOM,
// no dependencies). parity.test.ts proves each function returns the same
// numbers as its Python original.

export * from './trends';
export * from './insights';
export * from './stack';
export * from './formations';
export { pyFormat, pyRound } from './round';
export { PyRandom } from './pyrandom';
export { localDay, parseStartedAt, weekdayOf, weekStart } from './time';

// insights and stack each have their own minimum group size, as in the bot.
export { MIN_GROUP_GAMES } from './insights';
export { MIN_GROUP_GAMES as MIN_STACK_GROUP_GAMES } from './stack';

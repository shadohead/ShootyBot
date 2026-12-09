// What every chart on the site says in words, built from the same numbers it draws.

export type Finding = {
  /** The finding itself, with its numbers. Becomes the chart title. */
  title: string;
  /** Who, which mode, which range, how many games. */
  subtitle: string;
  /** Sentences under the chart: what the numbers say, in plain words. */
  body: string[];
  /** Caveats and method notes. */
  notes: string[];
  /** Set when there is too little data to draw: what is missing and what would fix it. */
  empty?: string;
};

/** Every association on the site carries this, as on the bot's cards. */
export const CAVEAT =
  'These are patterns in past games, not proof of cause, and small samples are noisy.';

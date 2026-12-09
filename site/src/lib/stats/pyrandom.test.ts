import { describe, expect, it } from 'vitest';
import { PyRandom } from './pyrandom';

// Expected values come from CPython: random.Random(seed).getrandbits(32),
// .getrandbits(k) and .choice(...).

function words(seed: number, count: number): number[] {
  const rng = new PyRandom(seed);
  return Array.from({ length: count }, () => rng.uint32());
}

describe('PyRandom', () => {
  it('produces the Mersenne Twister words of random.Random(783)', () => {
    expect(words(783, 5)).toEqual([2360109503, 2563763192, 3746323389, 923818759, 841274320]);
  });

  it('stays in step across a refill of the 624-word state', () => {
    const all = words(783, 1000);
    expect([all[623], all[624], all[999]]).toEqual([2518265970, 4244512125, 1409331652]);
  });

  it('seeds like CPython for zero, for seeds wider than 32 bits and for negatives', () => {
    expect(words(0, 3)).toEqual([3626764237, 1654615998, 3255389356]);
    expect(words(2 ** 32 + 5, 3)).toEqual([675479763, 2085189291, 1213270837]);
    // CPython seeds from the absolute value.
    expect(words(-783, 3)).toEqual(words(783, 3));
  });

  it('takes the top bits of a word for getrandbits', () => {
    const rng = new PyRandom(783);
    expect([1, 7, 31, 32].map((k) => rng.getrandbits(k))).toEqual([1, 76, 1873161694, 923818759]);
  });

  it('picks like random.choice, redrawing words that fall outside the range', () => {
    const rng = new PyRandom(783);
    expect(Array.from({ length: 12 }, () => rng.choice([0, 1, 2, 3, 4, 5, 6]))).toEqual([
      4, 4, 6, 1, 1, 3, 3, 2, 5, 1, 0, 4
    ]);
    const letters = new PyRandom(783);
    expect(Array.from({ length: 10 }, () => letters.choice([...'abcde'])).join('')).toBe(
      'eebbddcbae'
    );
  });

  it('draws below a bound just over 2^31 from whole words', () => {
    const rng = new PyRandom(783);
    expect([0, 0, 0].map(() => rng.randbelow(2 ** 31 + 1))).toEqual([
      923818759, 841274320, 1947898141
    ]);
  });

  it('still consumes a word when there is only one thing to pick', () => {
    // getrandbits(1) is redrawn until it is 0, as in CPython, so the stream
    // after three picks from a one-item list is no longer at its start.
    const rng = new PyRandom(783);
    expect([0, 0, 0].map(() => rng.choice(['only']))).toEqual(['only', 'only', 'only']);
    expect(rng.uint32()).toBe(1733463218);
  });
});

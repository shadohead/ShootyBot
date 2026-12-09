// Python-compatible rounding and fixed-point formatting.
//
// Python's `round(x, d)` and `f"{x:.{d}f}"` round the exact binary value of
// the float, and an exact tie goes to the even digit: round(62.5) == 62 and
// round(0.125, 2) == 0.12. JavaScript's `toFixed` sends exact ties up, and
// exact ties do happen in real data (5 wins of 8 is exactly 62.5%), so the
// display rules that depend on rounding go through these helpers instead.

const bits = new DataView(new ArrayBuffer(8));

/** A finite, non-negative double as an exact fraction: mantissa * 2^exponent. */
function decompose(x: number): { mantissa: bigint; exponent: number } {
  bits.setFloat64(0, x);
  const high = bits.getUint32(0);
  const low = bits.getUint32(4);
  const biased = (high >>> 20) & 0x7ff;
  const fraction = (BigInt(high & 0xfffff) << 32n) | BigInt(low);
  // Subnormals have no implicit leading bit.
  return biased === 0
    ? { mantissa: fraction, exponent: -1074 }
    : { mantissa: fraction | (1n << 52n), exponent: biased - 1075 };
}

/** round_half_even(x * 10^decimals) for finite x >= 0, in exact arithmetic. */
function scaledHalfEven(x: number, decimals: number): bigint {
  const { mantissa, exponent } = decompose(x);
  const scaled = mantissa * 10n ** BigInt(decimals);
  if (exponent >= 0) return scaled << BigInt(exponent);
  const shift = BigInt(-exponent);
  const quotient = scaled >> shift;
  const remainder = scaled - (quotient << shift);
  const half = 1n << (shift - 1n);
  const up = remainder > half || (remainder === half && (quotient & 1n) === 1n);
  return up ? quotient + 1n : quotient;
}

function checkDecimals(decimals: number): void {
  if (!Number.isInteger(decimals) || decimals < 0 || decimals > 100) {
    throw new RangeError(`decimals must be an integer from 0 to 100, got ${decimals}`);
  }
}

/**
 * Python's `f"{x:.{decimals}f}"`, or `f"{x:+.{decimals}f}"` with `sign`.
 *
 * Like Python, a negative value that rounds to zero keeps its sign ("-0.0").
 */
export function pyFormat(x: number, decimals: number, sign = false): string {
  checkDecimals(decimals);
  const prefix = x < 0 || Object.is(x, -0) ? '-' : sign ? '+' : '';
  if (Number.isNaN(x)) return `${sign ? '+' : ''}nan`;
  if (!Number.isFinite(x)) return `${prefix}inf`;
  const digits = scaledHalfEven(Math.abs(x), decimals).toString().padStart(decimals + 1, '0');
  const body = decimals
    ? `${digits.slice(0, -decimals)}.${digits.slice(-decimals)}`
    : digits;
  return prefix + body;
}

/** Python's `round(x, decimals)` for a float: correctly rounded, ties to even. */
export function pyRound(x: number, decimals: number): number {
  checkDecimals(decimals);
  if (!Number.isFinite(x)) return x;
  // Parsing a decimal string is correctly rounded, as Python's own round is.
  return Number(pyFormat(x, decimals));
}

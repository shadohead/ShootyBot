import { describe, expect, it } from 'vitest';
import { pyFormat, pyRound } from './round';

// Expected values are what CPython prints for round(x, n) and f"{x:.nf}".

describe('pyRound', () => {
  it('rounds exact ties to the even digit, where Math.round rounds up', () => {
    expect(pyRound(62.5, 0)).toBe(62);
    expect(pyRound(63.5, 0)).toBe(64);
    expect(pyRound(2.5, 0)).toBe(2);
    expect(pyRound(0.125, 2)).toBe(0.12);
    expect(pyRound(0.25, 1)).toBe(0.2);
  });

  it('rounds the stored double, not the decimal it was typed as', () => {
    // 2.675 is stored a hair below 2.675 and 0.15 a hair below 0.15.
    expect(pyRound(2.675, 2)).toBe(2.67);
    expect(pyRound(1.005, 2)).toBe(1);
    expect(pyRound(0.15, 1)).toBe(0.1);
    expect(pyRound(0.35, 1)).toBe(0.3);
    expect(pyRound(123.456, 1)).toBe(123.5);
  });

  it('keeps the sign of a negative that rounds to zero', () => {
    expect(Object.is(pyRound(-0.5, 0), -0)).toBe(true);
    expect(Object.is(pyRound(-0.04, 1), -0)).toBe(true);
    expect(Object.is(pyRound(0.04, 1), 0)).toBe(true);
  });

  it('passes huge and non-finite values through', () => {
    expect(pyRound(1e21, 2)).toBe(1e21);
    expect(pyRound(Infinity, 1)).toBe(Infinity);
    expect(pyRound(-Infinity, 1)).toBe(-Infinity);
    expect(pyRound(NaN, 1)).toBeNaN();
  });
});

describe('pyFormat', () => {
  it('formats like a Python fixed-point f-string', () => {
    expect(pyFormat(2.675, 2)).toBe('2.67');
    expect(pyFormat(0.125, 2)).toBe('0.12');
    expect(pyFormat(12.5, 0)).toBe('12');
    expect(pyFormat(1234567.891, 2)).toBe('1234567.89');
    expect(pyFormat(1e21, 2)).toBe('1000000000000000000000.00');
    expect(pyFormat(5e-324, 3)).toBe('0.000');
  });

  it('keeps the minus sign of a negative that rounds to zero', () => {
    expect(pyFormat(-0.04, 1)).toBe('-0.0');
    expect(pyFormat(-0, 1, true)).toBe('-0.0');
  });

  it('adds a plus sign only when asked', () => {
    expect(pyFormat(0.5, 0, true)).toBe('+0');
    expect(pyFormat(1.5, 0, true)).toBe('+2');
    expect(pyFormat(-1.5, 0, true)).toBe('-2');
    expect(pyFormat(0, 1, true)).toBe('+0.0');
    expect(pyFormat(1.5, 1)).toBe('1.5');
  });

  it('spells non-finite values as Python does', () => {
    expect(pyFormat(Infinity, 1)).toBe('inf');
    expect(pyFormat(Infinity, 1, true)).toBe('+inf');
    expect(pyFormat(-Infinity, 1, true)).toBe('-inf');
    expect(pyFormat(NaN, 1)).toBe('nan');
  });
});

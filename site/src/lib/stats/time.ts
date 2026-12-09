// Time zone helpers: the site has no pytz, so local calendar days come from
// Intl.DateTimeFormat. Instants are UTC epoch milliseconds, local days are
// 'YYYY-MM-DD' strings (which sort in date order) and weekdays are 0 = Monday,
// as Python's `datetime.weekday()`.

const DAY_MS = 86_400_000;

const formatters = new Map<string, Intl.DateTimeFormat>();

function formatterFor(timeZone: string): Intl.DateTimeFormat {
  let formatter = formatters.get(timeZone);
  if (!formatter) {
    // Building a formatter is slow, so there is one per zone for the page's life.
    formatter = new Intl.DateTimeFormat('en-US', {
      timeZone,
      calendar: 'gregory',
      numberingSystem: 'latn',
      year: 'numeric',
      month: '2-digit',
      day: '2-digit'
    });
    formatters.set(timeZone, formatter);
  }
  return formatter;
}

function pad(value: number, width: number): string {
  return String(value).padStart(width, '0');
}

function dayString(year: number, month: number, day: number): string {
  return `${pad(year, 4)}-${pad(month, 2)}-${pad(day, 2)}`;
}

/** The calendar day ('YYYY-MM-DD') the instant `ms` falls on in `timeZone`. */
export function localDay(ms: number, timeZone: string): string {
  let year = 0;
  let month = 0;
  let day = 0;
  for (const part of formatterFor(timeZone).formatToParts(ms)) {
    if (part.type === 'year') year = Number(part.value);
    else if (part.type === 'month') month = Number(part.value);
    else if (part.type === 'day') day = Number(part.value);
  }
  return dayString(year, month, day);
}

/** A 'YYYY-MM-DD' day as the UTC midnight of that date. */
function dayToUtc(day: string): number {
  const [year, month, date] = day.split('-').map(Number);
  return Date.UTC(year, month - 1, date);
}

function utcToDay(ms: number): string {
  const date = new Date(ms);
  return dayString(date.getUTCFullYear(), date.getUTCMonth() + 1, date.getUTCDate());
}

/** Weekday of a 'YYYY-MM-DD' day, 0 = Monday to 6 = Sunday. */
export function weekdayOf(day: string): number {
  return (new Date(dayToUtc(day)).getUTCDay() + 6) % 7;
}

/** The Monday ('YYYY-MM-DD') of the week a 'YYYY-MM-DD' day falls in. */
export function weekStart(day: string): string {
  return utcToDay(dayToUtc(day) - weekdayOf(day) * DAY_MS);
}

// The ISO-8601 shapes Python's `datetime.fromisoformat` reads on every
// supported Python version: a date, optionally followed by any one separator
// character and a time (hours, then optional minutes, seconds and fraction),
// optionally followed by Z or a +HH:MM[:SS] offset.
const ISO = new RegExp(
  '^(\\d{4})-(\\d{2})-(\\d{2})' +
    '(?:.(\\d{2})(?::(\\d{2})(?::(\\d{2})(?:\\.(\\d{1,9}))?)?)?' +
    '(Z|[+-]\\d{2}:\\d{2}(?::\\d{2})?)?)?$',
  's'
);

/**
 * Parse a stored ISO-8601 timestamp into UTC epoch milliseconds.
 *
 * Mirrors `trends.parse_started_at`: a timestamp without an offset is UTC,
 * and anything empty or unparseable is null. Microseconds are kept as a
 * fraction of a millisecond.
 */
export function parseStartedAt(value: unknown): number | null {
  if (!value) return null;
  const match = ISO.exec(String(value));
  if (!match) return null;
  const [year, month, day] = [Number(match[1]), Number(match[2]), Number(match[3])];
  const [hour, minute, second] = [
    Number(match[4] ?? 0),
    Number(match[5] ?? 0),
    Number(match[6] ?? 0)
  ];
  if (year < 1 || month < 1 || month > 12 || day < 1) return null;
  if (hour > 23 || minute > 59 || second > 59) return null;
  // Date.UTC reads years 0-99 as 1900-1999, so the year is set separately.
  const date = new Date(Date.UTC(2000, month - 1, day, hour, minute, second));
  date.setUTCFullYear(year);
  // An overflowing day (February 30th) rolls into the next month: invalid.
  if (date.getUTCMonth() !== month - 1 || date.getUTCDate() !== day) return null;
  const micros = Number((match[7] ?? '').padEnd(6, '0').slice(0, 6));
  let offsetMs = 0;
  const zone = match[8];
  if (zone && zone !== 'Z') {
    const [hours, minutes, seconds = 0] = zone.slice(1).split(':').map(Number);
    if (hours > 23 || minutes > 59 || seconds > 59) return null;
    offsetMs = (zone[0] === '-' ? -1 : 1) * ((hours * 60 + minutes) * 60 + seconds) * 1000;
  }
  return date.getTime() + micros / 1000 - offsetMs;
}

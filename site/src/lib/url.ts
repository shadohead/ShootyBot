// View state lives in the address bar, so every chart has a link.
import { goto } from '$app/navigation';
import { page } from '$app/state';

/** Read a query parameter, falling back when it is absent or not allowed. */
export function param<T extends string>(name: string, allowed: readonly T[], fallback: T): T {
  const value = page.url.searchParams.get(name);
  return value !== null && (allowed as readonly string[]).includes(value) ? (value as T) : fallback;
}

/** Change query parameters in place, keeping scroll and focus where they are. */
export function setParams(changes: Record<string, string | null>): Promise<void> {
  const url = new URL(page.url.href);
  for (const [key, value] of Object.entries(changes)) {
    if (value === null || value === '') url.searchParams.delete(key);
    else url.searchParams.set(key, value);
  }
  return goto(url, { replace: true, reset: false });
}

/** A link to another page that carries the given query parameters. */
export function href(path: string, params: Record<string, string | undefined> = {}): string {
  const query = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) if (value) query.set(key, value);
  const text = query.toString();
  return text ? `${path}?${text}` : path;
}

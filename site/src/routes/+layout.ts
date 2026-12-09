import { loadMeta, type Meta } from '#lib/data.js';

// A static site: every page is prerendered to a shell and reads its JSON in the browser.
export const prerender = true;
export const ssr = false;
export const trailingSlash = 'always';

export async function load({ fetch }): Promise<{ meta: Meta | null; metaError: string | null }> {
  try {
    return { meta: await loadMeta(fetch), metaError: null };
  } catch (error) {
    return { meta: null, metaError: error instanceof Error ? error.message : String(error) };
  }
}

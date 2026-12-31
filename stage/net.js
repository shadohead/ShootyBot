// Requests to the bot's own web server. Several workers fetching a map of a hundred
// megabytes at once can use up what the system has for connections, and then one breaks.
const WAITS = [50, 200, 500, 1000, 2000];

// What `work` gives, which is tried again a few times when it fails.
export async function again(work) {
  for (const wait of WAITS) {
    try {
      return await work();
    } catch {
      await new Promise((go) => setTimeout(go, wait));
    }
  }
  return work();
}

async function answer(url, options) {
  const got = await fetch(url, options);
  if (!got.ok) throw new Error(`${got.status} for ${url.split("/").slice(4).join("/")}`);
  return got;
}

// `as` is "json", "arrayBuffer" or "blob".
export const load = (url, as) => again(async () => (await answer(url))[as]());
export const post = (url, body) => again(() => answer(url, { method: "POST", body }));

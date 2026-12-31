// Draws what the bot asks for. It fetches one job after another from the bot's own
// little web server, and sends the pictures back as they are encoded.
import * as THREE from "three";
import { Actor, Wardrobe } from "./actor.js";
import { Film, shoot } from "./film.js";
import { Hands } from "./hands.js";
import { loadMap, sky } from "./map.js";
import { again, post } from "./net.js";

const base = new URL("./", location.href).href, assets = new URL("../assets/", base).href;
const api = new URL("../", base).href;
const say = (text) => post(`${api}log`, String(text)).catch(() => {});
addEventListener("error", (e) => say(`${e.message} at ${e.filename}:${e.lineno}`));
addEventListener("unhandledrejection", (e) => say(e.reason?.stack ?? e.reason));

const canvas = new OffscreenCanvas(1280, 720);
const renderer = new THREE.WebGLRenderer({ canvas, antialias: true, powerPreference: "high-performance" });
renderer.autoClear = false;
const maps = new Map(), wardrobe = new Wardrobe(assets);
let doing = 0, sent = 0;                        // which job, and how many pieces of its answer went out

// Numbered, as one that is sent again may have arrived the first time.
const send = (blob) => post(`${api}part?job=${doing}&n=${sent++}`, blob);
const alive = (where) => post(`${api}alive`, where).catch(() => {});

async function map(id) {
  if (!maps.has(id)) {
    maps.clear();
    maps.set(id, await loadMap(renderer, base, assets, id));
  }
  return maps.get(id);
}

async function still(job) {
  const began = performance.now(), { group, triangles, batches } = await map(job.map);
  const loaded = performance.now(), scene = new THREE.Scene();
  scene.add(group, sky());
  renderer.setSize(job.width, job.height, false);
  const camera = new THREE.PerspectiveCamera(70.53, job.width / job.height, 0.05, 1500);
  camera.rotation.order = "YXZ";
  await wardrobe.open();
  scene.add(new THREE.HemisphereLight(0xdfeaf5, 0x7d7468, 2.1));
  const sun = new THREE.DirectionalLight(0xfff1dd, 1.7), hands = new Hands(wardrobe);
  sun.position.set(-.6, 1, .5);
  scene.add(sun);
  await hands.load(job.views.flatMap((v) => v.hands ? [v.hands.gun] : []));
  for (const is of job.actors ?? []) {
    const actor = await Actor.make(wardrobe, is.agent, [is.gun], is.edge);
    actor.pose({ ...is, at: new THREE.Vector3(...is.at) });
    scene.add(actor.root);
  }
  const out = [];
  for (const view of job.views) {
    camera.position.set(...view.at);
    camera.rotation.set(view.pitch, view.turn, 0);
    renderer.clear();
    renderer.render(scene, camera);
    if (view.hands) {
      hands.pose(view.hands, job.width / job.height);
      renderer.clearDepth();
      renderer.render(hands.scene, hands.camera);
    }
    out.push(await canvas.convertToBlob({ type: "image/png" }));
  }
  const n = 120, start = performance.now(), gl = renderer.getContext(), one = new Uint8Array(4);
  for (let k = 0; k < n; k++) {
    camera.rotation.y += 2 * Math.PI / n;
    renderer.clear();
    renderer.render(scene, camera);
    gl.readPixels(0, 0, 1, 1, gl.RGBA, gl.UNSIGNED_BYTE, one);
  }
  const ms = (performance.now() - start) / n;
  for (const blob of out) await send(blob);
  return { triangles, batches, load: Math.round(loaded - began), frame: +ms.toFixed(2), calls: renderer.info.render.calls };
}

async function film(job) {
  const began = performance.now(), loaded = await map(job.map);
  renderer.setSize(job.width, job.height, false);
  const made = new Film(renderer, canvas, wardrobe, loaded, job);
  try {
    await made.open();
    const ready = performance.now();
    const { frames, stills } = await shoot(made, job, send, alive);
    for (const blob of stills) await send(blob);
    return { frames, stills: stills.length, load: Math.round(ready - began), draw: Math.round(performance.now() - ready),
      ...renderer.info.memory };              // geometries and textures: about the same for every round of a map
  } finally {
    made.close();
  }
}

while (true) {
  const answer = await again(() => fetch(`${api}next`)).catch(() => null);
  if (!answer) break;                           // the bot is gone
  if (answer.status !== 200) continue;
  let done;
  try {
    const job = await answer.json();
    [doing, sent] = [job.id, 0];
    done = { ok: true, ...await { film, still }[job.kind](job) };
  } catch (e) {
    done = { ok: false, error: String(e?.stack ?? e) };
  }
  await post(`${api}done`, JSON.stringify({ ...done, id: doing }));
}

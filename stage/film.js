// Plays a round through the eyes the bot chose, and encodes it frame by frame.
//
// The bot sends where everybody is every `step` ms of each take, in the game's own
// centimetres. What happens at a time only depends on that time, so a take can go back.
import * as THREE from "three";
import { Actor, ease, key } from "./actor.js";
import { Hands } from "./hands.js";
import { Hud, pieces } from "./hud.js";
import { sky } from "./map.js";
import { between } from "./pose.js";

const EYE = 1.76, LOW = 1.4;                    // metres: standing and crouched
const FOV = 70.53;                              // up and down, which is 103 across
const FLASH_MS = 70, TRACE_MS = 85, SWITCH_MS = 150, CARD_FADE_MS = 200;
const FAR = 170;                                // cm in a step: a teleport, not a run
const JUMPS = 400;                              // and in the time that a speed is taken over
const LAG = [20, 40, 60, 80, 100, 130, 160, 200], LAG_MS = 55;      // how the gun trails behind the view
const RECENT_MS = 2500, KICK = .007, KICK_MS = 45;      // no shot is felt for longer; radians, and when it is highest
const INSIDE = 110;                             // cm: a teammate this close isn't seen, as in the game
const WIDE = 6;                                 // numbers per sample
const three = (x, y, z) => new THREE.Vector3(y / 100, z / 100, -x / 100);
const short = (a) => ((a + Math.PI) % (2 * Math.PI) + 2 * Math.PI) % (2 * Math.PI) - Math.PI;

function glow(draw) {
  const canvas = new OffscreenCanvas(128, 128), c = canvas.getContext("2d");
  draw(c);
  const texture = new THREE.CanvasTexture(canvas);
  texture.colorSpace = THREE.SRGBColorSpace;
  return texture;
}

const spark = () => glow((c) => {
  c.translate(64, 64);
  const round = c.createRadialGradient(0, 0, 0, 0, 0, 60);
  round.addColorStop(0, "rgba(255,250,225,1)");
  round.addColorStop(.25, "rgba(255,205,110,.85)");
  round.addColorStop(1, "rgba(255,120,30,0)");
  c.fillStyle = round;
  for (let k = 0; k < 5; k++) {
    c.rotate(2 * Math.PI / 5);
    c.beginPath();
    c.moveTo(-13, 0); c.lineTo(0, -62); c.lineTo(13, 0);
    c.fill();
  }
  c.beginPath(); c.arc(0, 0, 18, 0, 7); c.fill();
});

// Give back what the graphics card holds for everything in a scene. It would keep that for
// as long as the page lives. Pictures stay, as the wardrobe has them for the next round.
function free(scene) {
  const skeletons = new Set();
  scene.traverse((o) => {
    if (o.isMesh) o.geometry.dispose();
    if (o.isMesh || o.isSprite) o.material.dispose();
    if (o.skeleton) skeletons.add(o.skeleton);
  });
  skeletons.forEach((s) => s.dispose());
}

export class Film {
  constructor(renderer, canvas, wardrobe, map, job) {
    Object.assign(this, { renderer, canvas, wardrobe, map, job });
    this.scene = new THREE.Scene();
    this.scene.add(map.group, sky(), new THREE.HemisphereLight(0xdfeaf5, 0x7d7468, 2.1));
    const sun = new THREE.DirectionalLight(0xfff1dd, 1.7);
    sun.position.set(-.6, 1, .5);
    this.scene.add(sun);
    this.camera = new THREE.PerspectiveCamera(FOV, job.width / job.height, .05, 1500);
    this.camera.rotation.order = "YXZ";
    this.hands = new Hands(wardrobe);
    this.gone = job.players.map(() => 0);
    this.takeOf = -1;
  }

  async open() {
    const { job } = this;
    await this.wardrobe.open();
    this.actors = await Promise.all(job.players.map((p) =>
      Actor.make(this.wardrobe, p.agent, p.guns, p.ours ? null : job.edge)));
    this.actors.forEach((a) => this.scene.add(a.root));
    await this.hands.load(job.takes.flatMap((take) => job.players[take.who].guns));
    this.out = new OffscreenCanvas(job.width, job.height);
    this.c = this.out.getContext("2d", { alpha: false });
    this.last = new OffscreenCanvas(job.width, job.height);
    this.hud = new Hud(this.c, await pieces(job.hud), job.width, job.height);
    this.card = job.card && (await pieces({ image: job.card.image })).image;
    this.spark = spark();
    const flash = new THREE.SpriteMaterial({ map: this.spark, blending: THREE.AdditiveBlending, depthWrite: false, transparent: true });
    this.flashes = Array.from({ length: 10 }, () => new THREE.Sprite(flash.clone()));
    this.own = new THREE.Sprite(flash.clone());
    this.own.material.depthTest = false;
    this.hands.scene.add(this.own);
    const line = new THREE.MeshBasicMaterial({ color: 0xffe2a8, transparent: true, opacity: .85,
      blending: THREE.AdditiveBlending, depthWrite: false, side: THREE.DoubleSide });
    this.lines = Array.from({ length: 24 }, () => {
      const shape = new THREE.BufferGeometry();
      shape.setAttribute("position", new THREE.BufferAttribute(new Float32Array(12), 3));
      shape.setIndex([0, 1, 2, 2, 1, 3]);
      const mesh = new THREE.Mesh(shape, line);
      mesh.frustumCulled = false;
      return mesh;
    });
    this.scene.add(...this.flashes, ...this.lines);
    if (job.spike) this.scene.add(this.spike = this.#spike());
  }

  #spike() {
    const group = new THREE.Group(), dark = new THREE.MeshLambertMaterial({ color: 0x30363e });
    const body = new THREE.Mesh(new THREE.CylinderGeometry(.1, .16, .5, 6), dark);
    const cap = new THREE.Mesh(new THREE.ConeGeometry(.12, .2, 6), dark);
    this.core = new THREE.MeshBasicMaterial({ color: 0xfab219 });
    const core = new THREE.Mesh(new THREE.CylinderGeometry(.115, .15, .16, 6), this.core);
    body.position.y = .27; cap.position.y = .62; core.position.y = .34;
    group.add(body, cap, core);
    group.position.copy(three(...this.job.spike.at));
    return group;
  }

  // Where a player is at a time of a take, or null when they are nowhere.
  at(take, i, t) {
    const k = (t - take.start) / this.job.step;
    const run = take.runs.find((r) => r.i === i && k >= r.from - .5 && k <= r.from + r.s.length / WIDE - .5);
    if (!run) return null;
    const n = run.s.length / WIDE, at = Math.min(Math.max(k - run.from, 0), n - 1);
    const a = Math.floor(at), w = at - a, s = run.s;
    const get = (index, f) => s[Math.min(Math.max(index, 0), n - 1) * WIDE + f];
    const far = Math.hypot(get(a + 1, 0) - get(a, 0), get(a + 1, 1) - get(a, 1)) > FAR;
    // Through the samples in a curve, as a corner in it can be seen as a jolt.
    const curve = (p0, p1, p2, p3) =>
      p1 + .5 * w * (p2 - p0 + w * (2 * p0 - 5 * p1 + 4 * p2 - p3 + w * (3 * (p1 - p2) + p3 - p0)));
    const line = (f) => {
      if (far) return get(w < .5 ? a : a + 1, f);
      const p0 = get(a - 1, f), p1 = get(a, f), p2 = get(a + 1, f), p3 = get(a + 2, f);
      if (Math.abs(p1 - p0) > FAR || Math.abs(p3 - p2) > FAR) return p1 + (p2 - p1) * w;
      return curve(p0, p1, p2, p3);
    };
    const angle = (f) => {
      const p1 = get(a, f), p0 = p1 + short(get(a - 1, f) - p1), p2 = p1 + short(get(a + 1, f) - p1);
      return curve(p0, p1, p2, p2 + short(get(a + 2, f) - p2));
    };
    const stance = get(a, 5) + (get(a + 1, 5) - get(a, 5)) * w;
    return { x: line(0), y: line(1), z: line(2), yaw: angle(3), pitch: angle(4),
      crouch: Math.max(0, stance), air: Math.max(0, -stance) };
  }

  #moves(take, i, t, now) {
    const a = this.at(take, i, t - 75) ?? now, b = this.at(take, i, t + 75) ?? now;
    const dx = b.x - a.x, dy = b.y - a.y, far = Math.hypot(dx, dy);
    return { speed: far > JUMPS ? 0 : far / 100 / .15, way: Math.atan2(dy, dx) - now.yaw };
  }

  // How far the view has turned away from where it was a moment ago, on average.
  #lag(take, t, own) {
    let all = 0, yaw = 0, pitch = 0;
    for (const ms of LAG) {
      const then = this.at(take, take.who, t - ms) ?? own, w = Math.exp(-ms / LAG_MS);
      all += w; yaw += w * short(own.yaw - then.yaw); pitch += w * (own.pitch - then.pitch);
    }
    return { yaw: yaw / all, pitch: pitch / all };
  }

  #inside(take, i, now, me) {
    const { players } = this.job;
    return me && players[i].ours === players[take.who].ours && Math.hypot(now.x - me.x, now.y - me.y, now.z - me.z) < INSIDE;
  }

  #gun(take, i, t) {
    const list = take.guns[i];
    let found = list?.[0];
    for (const one of list ?? []) if (one[0] <= t) found = one;
    return { name: found?.[1] ?? "", since: found && found[0] > take.start ? t - found[0] : null };
  }

  // With a card, the first `job.card.ms` are its picture, and the film comes out of it.
  frame(ms) {
    const { job, c } = this, video = ms - (this.card ? job.card.ms : 0);
    if (video >= 0) this.#play(video);
    if (!this.card || video >= CARD_FADE_MS) return;
    c.globalAlpha = video < 0 ? 1 : 1 - video / CARD_FADE_MS;
    c.drawImage(this.card, 0, 0, job.width, job.height);
    c.globalAlpha = 1;
  }

  #play(video) {
    const { job } = this;
    let n = 0;
    while (n + 1 < job.takes.length && job.takes[n + 1].at <= video) n++;
    const take = job.takes[n], t = take.start + video - take.at, over = Math.max(0, video - job.result);
    if (n !== this.takeOf) {
      if (this.takeOf >= 0) this.last.getContext("2d").drawImage(this.canvas, 0, 0);
      this.takeOf = n;
    }
    const seen = [], heads = new Map(), me = this.at(take, take.who, t);
    for (const [i, actor] of this.actors.entries()) {
      const now = this.at(take, i, t), death = job.deaths.findLast((d) => d.who === i && d.t <= t);
      const fell = death && (!now || t - death.t < job.step);
      actor.root.visible = Boolean(now || fell);
      if (!actor.root.visible) continue;
      if (fell) {
        const by = death.by !== null && this.at(take, death.by, death.t);
        const from = by ? Math.atan2(by.y - death.y, by.x - death.x) : death.yaw + Math.PI;
        actor.pose({ at: three(death.x, death.y, death.z), yaw: death.yaw, pitch: 0, speed: 0, way: 0, gone: 0,
          crouch: 0, air: 0, gun: this.#gun(take, i, death.t).name, dead: (t - death.t) / 1000, from });
        actor.root.visible = i !== take.who;
        continue;
      }
      const { speed, way } = this.#moves(take, i, t, now);
      this.gone[i] += speed / job.fps;
      seen.push({ i, ...now });
      heads.set(i, { ...now, speed });
      actor.root.visible = i !== take.who && !this.#inside(take, i, now, me);
      if (actor.root.visible) {
        actor.pose({ ...now, at: three(now.x, now.y, now.z), speed, way, gone: this.gone[i],
          gun: this.#gun(take, i, t).name, dead: null });
      }
    }
    const lost = this.#look(take, t, heads);
    this.#shots(take, t, heads, lost);
    if (this.spike) {
      this.spike.visible = t >= job.spike.t;
      const since = t - job.spike.t, gap = since > 35000 ? 250 : since > 20000 ? 500 : 1000;
      this.core.color.setHex(since % gap < gap * .45 ? 0xffd873 : 0x8a5a08);
    }
    this.#paint(take, t, video, over, seen, heads.get(take.who), lost);
  }

  // Put the camera in somebody's eyes, or on the floor next to them.
  #look(take, t, heads) {
    const { camera, job } = this, is = heads.get(take.who);
    if (is) {
      camera.position.copy(three(is.x, is.y, is.z));
      camera.position.y += EYE + (LOW - EYE) * is.crouch;
      camera.rotation.set(is.pitch + this.#kick(take.who, t), -is.yaw, 0);
      camera.updateMatrixWorld();
      return 0;
    }
    const death = job.deaths.findLast((d) => d.who === take.who && d.t <= t);
    if (!death) return 0;
    const age = (t - death.t) / 1000, down = ease(age / .55), turn = ease((age - .1) / .5);
    camera.position.copy(three(death.x, death.y, death.z));
    camera.position.y += EYE + (.38 - EYE) * down;
    let yaw = death.yaw, pitch = death.pitch;
    const by = death.by !== null && (heads.get(death.by) ?? null);
    if (by) {
      const dx = by.x - death.x, dy = by.y - death.y;
      yaw += short(Math.atan2(dy, dx) - yaw) * turn;
      pitch += (Math.atan2(by.z + 130 - death.z - 38, Math.hypot(dx, dy)) - pitch) * turn;
    }
    camera.rotation.set(pitch, -yaw, .22 * down);
    camera.updateMatrixWorld();
    return Math.max(age, .001);
  }

  // Ms since each of somebody's latest shots.
  #since(who, t) {
    return this.job.fires.filter((f) => f.who === who && f.t <= t && t - f.t < RECENT_MS).map((f) => t - f.t);
  }

  // How far up the shots push the view: each rises and falls, and one goes over into the next.
  #kick(who, t) {
    return KICK * Math.tanh(this.#since(who, t).reduce((all, ms) => all + ms / KICK_MS * Math.exp(1 - ms / KICK_MS), 0));
  }

  #shots(take, t, heads, lost) {
    const { job, camera } = this, own = !lost && heads.get(take.who);
    this.flashes.forEach((f) => { f.visible = false; });
    this.lines.forEach((l) => { l.visible = false; });
    this.own.visible = false;
    if (own) {
      const gun = this.#gun(take, take.who, t), shots = this.#since(take.who, t);
      const reload = job.reloads?.findLast((r) => r.who === take.who && r.t <= t);
      this.hands.pose({ gun: gun.name, shots: shots.map((ms) => ms / 1000), reload: reload ? (t - reload.t) / 1000 : null,
        drawn: gun.since === null ? null : gun.since / 1000, gone: this.gone[take.who], speed: own.speed, aims: 0,
        lag: this.#lag(take, t, own) }, job.width / job.height);
    }
    let f = 0, l = 0;
    for (const fire of job.fires) {
      const age = t - fire.t;
      if (age < 0 || age > TRACE_MS) continue;
      const is = heads.get(fire.who);
      if (!is) continue;
      const mine = fire.who === take.who, from = new THREE.Vector3();
      if (mine) from.copy(this.hands.muzzle(camera) ?? camera.position);
      else {
        from.copy(three(is.x + Math.cos(is.yaw) * 75, is.y + Math.sin(is.yaw) * 75, is.z));
        from.y += EYE - .22 + (LOW - EYE) * is.crouch + Math.sin(is.pitch) * .7;
      }
      const to = fire.to ? three(...fire.to) : (mine ? camera.position : from).clone().addScaledVector(
        three(Math.cos(fire.yaw) * Math.cos(fire.pitch), Math.sin(fire.yaw) * Math.cos(fire.pitch), Math.sin(fire.pitch)), 8000);
      if (age < FLASH_MS && fire.gun) {
        // It flares up and fades. One that is only there or not flickers in a burst.
        const gone = age / FLASH_MS, size = (.9 + .2 * Math.abs(Math.sin(fire.t * 7.3))) * (.75 + .4 * gone);
        const turn = .35 * Math.sin(fire.t * 2.1), glow = (1 - gone) ** 1.4;
        if (mine) {
          this.own.visible = true;
          this.own.position.copy(from).project(camera);
          this.own.position.z = .5;
          this.own.position.unproject(this.hands.camera);
          this.own.position.sub(this.hands.camera.position).setLength(.55).add(this.hands.camera.position);
          this.own.scale.setScalar(.11 * size);
          this.own.material.rotation = turn;
          this.own.material.opacity = glow;
        } else if (f < this.flashes.length) {
          const flash = this.flashes[f++];
          flash.visible = true;
          flash.position.copy(from);
          flash.scale.setScalar(.34 * size);
          flash.material.rotation = turn;
          flash.material.opacity = glow;
        }
      }
      if (l < this.lines.length) this.#line(this.lines[l++], from, to, age / TRACE_MS);
    }
  }

  // A streak that flies from one point to the other, as wide as a pixel or two.
  #line(mesh, from, to, part) {
    const way = to.clone().sub(from), near = to.distanceTo(this.camera.position);
    if (near < 2) way.multiplyScalar(Math.max(0, 1 - 3 / way.length()));     // not right into the lens
    const length = way.length();
    const a = from.clone().addScaledVector(way, Math.max(0, part * 1.25 - .25));
    const b = from.clone().addScaledVector(way, Math.min(1, part * 1.25 + .15));
    if (length < 1) return;
    const { position } = mesh.geometry.attributes;
    [a, b].forEach((p, k) => {
      const toward = this.camera.position.clone().sub(p), off = way.clone().cross(toward).normalize()
        .multiplyScalar(Math.max(.006, toward.length() * .0012));
      position.setXYZ(2 * k, p.x + off.x, p.y + off.y, p.z + off.z);
      position.setXYZ(2 * k + 1, p.x - off.x, p.y - off.y, p.z - off.z);
    });
    position.needsUpdate = true;
    mesh.visible = true;
  }

  #paint(take, t, video, over, seen, own, lost) {
    const { renderer, c, job } = this;
    renderer.clear();
    renderer.render(this.scene, this.camera);
    if (own && !lost) {
      renderer.clearDepth();
      renderer.render(this.hands.scene, this.hands.camera);
    }
    c.globalAlpha = 1;
    c.drawImage(this.canvas, 0, 0);
    const since = video - take.at;
    if (take.at > 0 && since < SWITCH_MS) {     // out of the eyes before, quickly
      c.globalAlpha = 1 - since / SWITCH_MS;
      c.drawImage(this.last, 0, 0);
      c.globalAlpha = 1;
    }
    if (lost) {
      const red = c.createRadialGradient(job.width / 2, job.height / 2, job.height * .3, job.width / 2, job.height / 2, job.width * .62);
      red.addColorStop(0, "rgba(120,16,24,0)");
      red.addColorStop(1, `rgba(120,16,24,${.75 * ease(lost / .25)})`);
      c.fillStyle = red;
      c.fillRect(0, 0, job.width, job.height);
    }
    if (over) {
      c.fillStyle = `rgba(15,25,35,${.35 * ease(over / 300)})`;
      c.fillRect(0, 0, job.width, job.height);
    }
    this.hud.draw({ t, who: take.who, players: seen, over, scoped: Boolean(lost),
      health: take.health && this.#health(take, t) });
  }

  #health(take, t) {
    const found = take.health.findLast((h) => h[0] <= t);
    return found && [found[1], found[2]];
  }

  close() {
    this.scene.remove(this.map.group);          // these two are used again
    for (const actor of this.actors ?? []) {
      this.scene.remove(actor.root);
      actor.close();
    }
    free(this.scene);
    free(this.hands.scene);
    this.spark?.dispose();
  }
}

// Encode what `film` shows and give the pieces to `send` in order. `alive` hears how far it
// is every second, as long as it gets anywhere.
export async function shoot(film, job, send, alive) {
  const parts = [], count = Math.round((job.length + (job.card?.ms ?? 0)) * job.fps / 1000);
  let failed = null, sending = Promise.resolve(), size = 0, told = performance.now();
  const flush = () => {
    const blob = new Blob(parts.splice(0));
    size = 0;
    sending = sending.then(() => send(blob));
  };
  const encoder = new VideoEncoder({
    output: (chunk) => {
      const data = new Uint8Array(chunk.byteLength);
      chunk.copyTo(data);
      parts.push(data);
      size += data.length;
      if (size > 4e6) flush();
    },
    error: (e) => { failed = e; },
  });
  encoder.configure({ codec: "avc1.640028", width: job.width, height: job.height, framerate: job.fps,
    bitrate: job.bitrate, avc: { format: "annexb" }, latencyMode: "quality" });
  const stills = [];
  for (let k = 0; k < count && !failed; k++) {
    film.frame(k * 1000 / job.fps);
    if (job.stills?.includes(k)) stills.push(await film.out.convertToBlob({ type: "image/png" }));
    const frame = new VideoFrame(film.out, { timestamp: Math.round(k * 1e6 / job.fps), duration: Math.round(1e6 / job.fps) });
    encoder.encode(frame, { keyFrame: k % (job.fps * 2) === 0 });
    frame.close();
    while (encoder.encodeQueueSize > 6 && !failed) await new Promise((go) => setTimeout(go, 1));
    if (performance.now() > told + 1000) {
      told = performance.now();
      alive(`frame ${k} of ${count}`);
    }
  }
  if (!failed) await encoder.flush();
  if (encoder.state !== "closed") encoder.close();
  if (failed) throw failed;
  if (parts.length) flush();
  await sending;
  return { frames: count, stills };
}

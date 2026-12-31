// How an agent's bones stand at a moment: the game's own standing, crouching, walking
// and running, mixed by how fast and which way the player goes.
import * as THREE from "three";

const UP = [[3, .12], [4, .14], [5, .17], [6, .17], [7, .2], [8, .2], [22, .4], [48, .4]];
const WAYS = { walk: ["", "NE", "E", "SE", "S", "SW", "W", "NW"], run: ["", "E", "S", "W"],
  crouchWalk: ["", "E", "S", "W"] };
// Metres a player covers in one turn of each, so that feet stay where they step.
const STRIDE = { walk: 2.6, run: 3.3, crouchWalk: 2.4 };
const RUN = [3.4, 4.4];                         // metres a second: below walks, above runs
const STILL = [.15, 1.1];

const bytes = (text) => Uint8Array.from(atob(text), (c) => c.charCodeAt(0));
const shorts = (text, by) => Float32Array.from(new Int16Array(bytes(text).buffer), (n) => n / by);
export const between = (x, [low, high]) => THREE.MathUtils.clamp((x - low) / (high - low), 0, 1);

export class Poses {
  constructor(motion) {
    Object.assign(this, { parents: motion.parents, bones: motion.bones, posed: motion.posed, clips: motion.clips });
    this.bind = { t: shorts(motion.bind.t, 1), q: shorts(motion.bind.q, 32767) };
    this.base = {};
    for (const [k, v] of Object.entries(motion.poses)) this.base[k] = { t: shorts(v.t, 1), q: shorts(v.q, 32767) };
    this.tracks = {};
    for (const [k, v] of Object.entries(motion.tracks)) {
      this.tracks[k] = { moving: v.moving, t: shorts(v.t, 1), q: shorts(v.q, 32767) };
    }
    this.pool = [];
  }

  blank() {
    return this.pool.pop() ?? { t: new Float32Array(this.posed.length * 3), q: new Float32Array(this.posed.length * 4) };
  }

  // One clip at `turn`, which counts whole times through it.
  sample(name, turn, into) {
    const clip = this.clips[name], base = this.base[clip.base];
    into.t.set(base.t.subarray(0, into.t.length));
    into.q.set(base.q.subarray(0, into.q.length));
    if (!clip.track || clip.frames <= 1) return into;
    const { moving, t, q } = this.tracks[clip.track], n = moving.length;
    const loops = /^(walk|run|crouchWalk)/.test(clip.track), count = clip.frames - 1;
    const at = (loops ? turn - Math.floor(turn) : THREE.MathUtils.clamp(turn, 0, 1)) * count;
    const a = Math.min(Math.floor(at), count - 1), b = a + 1, w = at - a;
    for (let s = 0; s < n; s++) {
      const bone = moving[s], ta = (a * n + s) * 3, tb = (b * n + s) * 3, qa = (a * n + s) * 4, qb = (b * n + s) * 4;
      for (let k = 0; k < 3; k++) into.t[bone * 3 + k] = t[ta + k] + (t[tb + k] - t[ta + k]) * w;
      nlerp(into.q, bone * 4, q, qa, q, qb, w);
    }
    return into;
  }

  mix(a, b, w) {
    if (w <= 0) return a;
    for (let k = 0; k < a.t.length; k++) a.t[k] += (b.t[k] - a.t[k]) * w;
    for (let k = 0; k < a.q.length; k += 4) nlerp(a.q, k, a.q, k, b.q, k, w);
    return a;
  }

  // A way of walking, between the two directions nearest to the one gone.
  going(kind, way, turn, hold) {
    const ways = WAYS[kind], at = ((way / (2 * Math.PI)) % 1 + 1) % 1 * ways.length;
    const first = Math.floor(at) % ways.length, second = (first + 1) % ways.length;
    const pose = this.sample(`${kind}${ways[first]}${hold}`, turn, this.blank()), other = this.blank();
    this.mix(pose, this.sample(`${kind}${ways[second]}${hold}`, turn, other), at - Math.floor(at));
    this.pool.push(other);
    return pose;
  }

  // `way` is where the player goes, clockwise from where they look; `gone` how far in all.
  body({ speed, way, gone, crouch, air, armed, aims }) {
    const hold = armed ? (aims ? ":vandal:ads" : ":vandal") : "";
    const layer = (pose, other, w) => { this.mix(pose, other, w); this.pool.push(other); return pose; };
    const moves = between(speed, STILL);
    const pose = this.sample(`stand${hold}`, 0, this.blank());
    if (moves) {
      const run = between(speed, RUN), kind = run < 1 ? "walk" : "run";
      const going = this.going(kind, way, gone / STRIDE[kind], hold);
      if (run > 0 && run < 1) layer(going, this.going("run", way, gone / STRIDE.run, hold), run);
      layer(pose, going, moves);
    }
    if (crouch > 0) {
      const low = this.sample(`crouch${hold}`, 0, this.blank());
      if (moves) layer(low, this.going("crouchWalk", way, gone / STRIDE.crouchWalk, hold), moves);
      layer(pose, low, crouch);
    }
    if (air > 0) layer(pose, this.sample(`fall${hold}`, 0, this.blank()), air);
    return pose;
  }

  give(pose) { this.pool.push(pose); }

  skeleton(inverses) {
    const bones = this.parents.map((_, k) => {
      const bone = new THREE.Bone();
      bone.name = this.bones[k];
      bone.position.fromArray(this.bind.t, k * 3);
      bone.quaternion.fromArray(this.bind.q, k * 4);
      return bone;
    });
    this.parents.forEach((up, k) => up >= 0 && bones[up].add(bones[k]));
    return new THREE.Skeleton(bones, bones.map((_, k) => new THREE.Matrix4().fromArray(inverses, k * 16)));
  }

  put(pose, bones, pitch) {
    this.posed.forEach((bone, k) => {
      bones[bone].position.fromArray(pose.t, k * 3);
      bones[bone].quaternion.fromArray(pose.q, k * 4);
    });
    // Looking up or down bends the back, the neck and the arms, each by a part of it.
    const up = new THREE.Quaternion(), side = new THREE.Vector3(), turn = new THREE.Quaternion();
    for (const [k, part] of UP) {
      up.identity();
      for (let n = bones[k].parent; n?.isBone; n = n.parent) up.premultiply(n.quaternion);
      side.set(0, 1, 0).applyQuaternion(up.invert());
      bones[k].quaternion.premultiply(turn.setFromAxisAngle(side, -pitch * part));
    }
  }
}

function nlerp(into, at, a, i, b, j, w) {
  const sign = a[i] * b[j] + a[i + 1] * b[j + 1] + a[i + 2] * b[j + 2] + a[i + 3] * b[j + 3] < 0 ? -1 : 1;
  let sum = 0;
  for (let k = 0; k < 4; k++) {
    const v = a[i + k] + (sign * b[j + k] - a[i + k]) * w;
    into[at + k] = v;
    sum += v * v;
  }
  sum = Math.sqrt(sum) || 1;
  for (let k = 0; k < 4; k++) into[at + k] /= sum;
}

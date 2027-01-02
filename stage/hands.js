// What a player sees of themself: their arms and the gun in them, drawn over the world.
//
// These models look along x with z up, in centimetres, and `camera` is where the eye is.
import * as THREE from "three";
import { geometry, key, picture, skin } from "./actor.js";
import { load } from "./net.js";
import { between } from "./pose.js";

const FOV = 70;                                 // degrees across, as in the game
// Guns with no model of their own from this side: whose hands to use, with the gun as others see it.
const BORROWS = { vandal: "vandal", frenzy: "classic" };
const NONE = "knife";
const DRAWS = .45;                              // seconds to bring a gun up
// A shot's animation starts with the gun thrown back already, and the next shot cuts it off.
// So each is spread over some time, or the gun jumps. The Frenzy does in a burst what its
// borrowed animation has for single shots, so it takes longer over it.
const SPREAD = .08, SPREADS = { frenzy: .12 };  // seconds
const TAPS = Array.from({ length: 12 }, (_, k) => [(k + .5) / 12, (1 - Math.cos(2 * Math.PI * (k + .5) / 12)) / 12]);
const flat = (hor, aspect) => 2 * Math.atan(Math.tan(hor * Math.PI / 360) / aspect) * 180 / Math.PI;

class Clip {
  constructor(is, floats, at) {
    Object.assign(this, is);
    this.floats = floats;
    this.at = at;
    this.wide = is.stride;
  }

  put(bones, map, seconds, add, weight = 1) {
    const at = Math.min(Math.max(seconds / (this.duration || 1), 0), 1) * (this.frames - 1);
    const a = Math.min(Math.floor(at), Math.max(0, this.frames - 2)), b = Math.min(a + 1, this.frames - 1), w = at - a;
    for (let k = 0; k < this.count; k++) {
      const bone = bones[map[k]];
      if (!bone) continue;
      const i = this.at + (a * this.count + k) * this.wide, j = this.at + (b * this.count + k) * this.wide;
      T.fromArray(this.floats, i).lerp(T2.fromArray(this.floats, j), w);
      Q.fromArray(this.floats, i + 3).slerp(Q2.fromArray(this.floats, j + 3), w);
      if (add) {                                // what this clip changes, on top of what is there
        T2.fromArray(this.floats, this.at + k * this.wide);
        Q2.fromArray(this.floats, this.at + k * this.wide + 3);
        bone.position.addScaledVector(T.sub(T2), weight);
        Q.premultiply(Q2.invert());
        bone.quaternion.multiply(Q3.identity().slerp(Q, weight));
      } else if (weight < 1) {
        bone.position.lerp(T, weight);
        bone.quaternion.slerp(Q, weight);
      } else {
        bone.position.copy(T);
        bone.quaternion.copy(Q);
      }
    }
  }
}

// Move bones at rest by the shots fired so many seconds ago.
function kick(clip, bones, shots, spread) {
  const add = /Add$/.test(clip.source), fired = [];
  let still = 0;
  for (const [back, w] of TAPS) {
    const since = Math.min(...shots.map((s) => s - back * spread).filter((s) => s >= 0));
    if (since < clip.duration) fired.push([since, w]); else still += w;
  }
  for (const [since, w] of fired) clip.put(bones, clip.map, since, add, add ? w : w / (still += w));
}

const T = new THREE.Vector3(), T2 = new THREE.Vector3();
const Q = new THREE.Quaternion(), Q2 = new THREE.Quaternion(), Q3 = new THREE.Quaternion();

function meshPart(is, data, at) {
  const n = is.verts;
  const bones = new Uint8Array(data, at + n * 32, n * 4), weights = new Uint8Array(data, at + n * 36, n * 4);
  return { position: [new Float32Array(data, at, n * 3), 3], normal: [new Float32Array(data, at + n * 12, n * 3), 3],
    uv: [new Float32Array(data, at + n * 24, n * 2), 2], skinIndex: [bones, 4], skinWeight: [weights, 4, true],
    index: new Uint16Array(data, at + n * 40, is.tris * 3) };
}

const shape = ({ index, ...parts }) => geometry(parts, index, false);

function rig(is) {
  const { names, parents, t, q, inverses } = is;
  const bones = names.map((name, k) => {
    const bone = new THREE.Bone();
    bone.name = name;
    if (t) bone.position.fromArray(t, k * 3);
    if (q) bone.quaternion.fromArray(q, k * 4);
    return bone;
  });
  parents.forEach((up, k) => up >= 0 && bones[up].add(bones[k]));
  bones[0].updateMatrixWorld(true);
  return new THREE.Skeleton(bones, inverses && bones.map((_, k) => new THREE.Matrix4().fromArray(inverses, k * 16)));
}

// The front end of a gun or a silencer that points along x, where no bone says where that is.
function tip(parts) {
  const at = new THREE.Vector3(), sum = new THREE.Vector3();
  const each = (go) => parts.forEach(({ geometry: { attributes: { position } } }) => {
    for (let k = 0; k < position.count; k++) go(at.fromBufferAttribute(position, k));
  });
  let front = -Infinity, n = 0;
  each((p) => { front = Math.max(front, p.x); });
  each((p) => { if (p.x > front - 1) { sum.add(p); n++; } });
  return sum.divideScalar(n);
}

export class Hands {
  constructor(wardrobe) {
    this.wardrobe = wardrobe;
    this.sets = new Map();
    this.scene = new THREE.Scene();
    this.scene.add(new THREE.HemisphereLight(0xdfeaf5, 0x7d7468, 2.1));
    const sun = new THREE.DirectionalLight(0xfff1dd, 1.7);
    sun.position.set(-.6, 1, .5);
    this.scene.add(sun);
    this.camera = new THREE.PerspectiveCamera(50, 1, .01, 10);
  }

  async load(guns) {
    for (const name of new Set([...guns.map(key), NONE])) {
      if (!this.sets.has(name)) this.sets.set(name, await this.#set(name).catch((e) => { reportError(e); return null; }));
    }
  }

  async #set(name) {
    const at = `${this.wardrobe.assets}hands/${BORROWS[name] ?? name}`;
    const [is, data] = await Promise.all([load(`${at}.json`, "json"),
      load(`${at}.bin`, "arrayBuffer")]);
    const floats = new Float32Array(data, 0, data.byteLength >> 2);
    const root = new THREE.Group(), arms = rig(is.arms.skeleton);
    const armsMesh = new THREE.SkinnedMesh(shape(meshPart(is.arms, data, is.offsets["arms.mesh"][0])),
      skin(await this.wardrobe.picture("guns/arms.png")));
    armsMesh.bind(arms, new THREE.Matrix4());
    const space = new THREE.Group();            // from the models' space to what the camera sees
    space.quaternion.fromArray(is.toViewQuat);
    space.scale.setScalar(.01);
    const inner = new THREE.Group();
    inner.position.fromArray(is.camera).negate();
    inner.add(arms.bones[0], armsMesh);
    space.add(inner);
    root.add(space);
    root.visible = false;
    this.scene.add(root);

    const held = new THREE.Group(), hand = arms.bones.find((b) => b.name === is.attach.bone);
    held.quaternion.fromArray(is.attach.q);
    hand.add(held);
    let gun = null, muzzle = null;
    if (BORROWS[name]) {                        // modelled the other way round
      const seen = await this.wardrobe.gun(name);
      const mirrored = new THREE.Group();
      mirrored.scale.y = -1;
      seen.parts.forEach((p) => mirrored.add(new THREE.Mesh(p.geometry, skin(p.map))));
      held.add(mirrored);
      muzzle = new THREE.Object3D();
      muzzle.position.copy(tip(seen.parts));
      mirrored.add(muzzle);
    } else {
      gun = rig(is.gun.skeleton);
      const file = is.gun.texture, map = file && await this.wardrobe.picture(`guns/${file}`).catch(() => null);
      const look = map ? skin(map) : new THREE.MeshLambertMaterial({ color: 0x22262c });
      const mesh = new THREE.SkinnedMesh(shape(meshPart(is.gun, data, is.offsets["gun.mesh"][0])), look);
      mesh.bind(gun, new THREE.Matrix4());
      held.add(gun.bones[0], mesh);
      for (const [part, place, extra] of [["magazine", "Magazine_Main", look], ["silencer", "Barrel"], ["scope", "Reflex"]]) {
        if (!is.offsets[`${part}.mesh`]) continue;
        const own = extra ?? await this.wardrobe.picture(`guns/${name}.${part}.png`).then(skin, () => look);
        const { skinIndex, skinWeight, ...solid } = meshPart(is[part], data, is.offsets[`${part}.mesh`][0]);
        const piece = new THREE.Mesh(shape(solid), own);
        const at = Math.max(0, gun.bones.findIndex((b) => b.name === place));
        piece.applyMatrix4(gun.boneInverses[at]);       // it is modelled where it sits at rest
        gun.bones[at].add(piece);
        if (part === "silencer") {              // the gun's own bone is where it would end without
          muzzle = new THREE.Object3D();
          muzzle.position.copy(tip([piece]));
          piece.add(muzzle);
        }
      }
      muzzle ??= gun.bones.find((b) => b.name === "Muzzle");
    }
    root.traverse((o) => { o.frustumCulled = false; });
    const clips = {};
    for (const [k, v] of Object.entries(is.anims)) {
      const [start, size] = is.offsets[`${k}.anim`], count = v.bones.length;
      const names = (v.rig === "gun" ? is.gun : is.arms).skeleton.names;
      const stride = size / 4 / v.frames / count;
      const clip = new Clip({ ...v, count, stride: Math.floor(stride) }, floats, start / 4);
      clip.map = v.bones.map((b) => typeof b === "number" ? b : names.indexOf(b));
      clips[k] = clip;
    }
    return { root, arms, gun, muzzle, held, clips, is };
  }

  // `is`: gun, shots (seconds since each of the latest), reload and drawn (seconds since, or null),
  // gone (metres), speed, aims (0 to 1), lag (yaw and pitch the view has just turned by)
  pose(is, aspect) {
    this.camera.aspect = aspect;
    this.camera.fov = flat(FOV, aspect);
    this.camera.updateProjectionMatrix();
    const name = key(is.gun), set = name ? this.sets.get(name) ?? this.sets.get(NONE) : null;
    for (const each of this.sets.values()) if (each) each.root.visible = each === set;
    this.set = set;
    if (!set) return;
    const { clips, arms, gun } = set;
    clips.armsIdle.put(arms.bones, clips.armsIdle.map, 0);
    if (is.aims && clips.armsAds) clips.armsAds.put(arms.bones, clips.armsAds.map, 0, false, is.aims);
    if (gun) gun.pose();
    const reloads = is.reload !== null && is.reload !== undefined && clips.armsReload && is.reload < clips.armsReload.duration;
    if (reloads) {
      const w = Math.min(1, is.reload / .12, (clips.armsReload.duration - is.reload) / .15);
      clips.armsReload.put(arms.bones, clips.armsReload.map, is.reload, false, w);
      clips.gunReload?.put(gun?.bones ?? [], clips.gunReload.map, is.reload);
    } else {
      const shots = is.shots ?? [], spread = SPREADS[is.gun] ?? SPREAD;
      kick(clips.armsFire, arms.bones, shots, spread);
      if (gun && clips.gunFire) kick(clips.gunFire, gun.bones, shots, spread);
    }
    const walks = between(is.speed, [.4, 3]) * (1 - .8 * (is.aims ?? 0));
    if (walks && clips.armsWalk) {
      const turn = is.gone / 4.4;
      clips.armsWalk.put(arms.bones, clips.armsWalk.map, (turn - Math.floor(turn)) * clips.armsWalk.duration, true, walks);
    }
    // The gun trails a little behind a turn, and comes up from below when it is drawn.
    const lag = (v, most) => most * Math.tanh(v / most);
    const up = is.drawn !== null && is.drawn !== undefined ? 1 - between(is.drawn, [0, DRAWS]) : 0;
    set.root.rotation.set(lag((is.lag?.pitch ?? 0) * -.15, .03) - up * up * .9, lag((is.lag?.yaw ?? 0) * .15, .05), 0);
    set.root.position.set(0, -.12 * up * up, 0);
    set.root.updateMatrixWorld(true);
  }

  // Where the gun ends, in what the world's camera sees.
  muzzle(world) {
    if (!this.set) return null;
    const at = new THREE.Vector3();
    (this.set.muzzle ?? this.set.held).getWorldPosition(at);
    at.project(this.camera);
    return at.set(at.x, at.y, .9).unproject(world);
  }
}

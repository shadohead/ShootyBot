// The players: an agent's body with a gun in its hands.
//
// Agents are modelled in centimetres, looking along x, with y to their right and z up.
// That is the game's own way round, and STAGE turns it into three.js's.
import * as THREE from "three";
import { again, load } from "./net.js";
import { Poses } from "./pose.js";

const STAGE = new THREE.Matrix4().set(0, .01, 0, 0, 0, 0, .01, 0, -.01, 0, 0, 0, 0, 0, 0, 1);
const HAND = "R_WeaponPoint";
const FALLS = .62;                              // seconds from the shot to the floor
const STANDIN = { phoenix: "yoru" };            // agents there is no model of
const FALLBACK = "sova";
const AXIS = new THREE.Vector3();
const GUNS = { bandit: "ghost" };               // the same for guns in others' hands

export const ease = (x) => { x = THREE.MathUtils.clamp(x, 0, 1); return x * x * (3 - 2 * x); };
export const key = (name) => String(name ?? "").toLowerCase().replace(/[^a-z]/g, "");

export async function picture(url) {
  const texture = await again(() => new THREE.TextureLoader().loadAsync(url))
    .catch(() => { throw new Error(`no picture at ${url.split("/").pop()}`); });
  texture.flipY = false;
  texture.colorSpace = THREE.SRGBColorSpace;
  texture.wrapS = texture.wrapT = THREE.RepeatWrapping;
  texture.anisotropy = 8;
  return texture;
}

export function geometry(parts, index, turn = true) {
  const made = new THREE.BufferGeometry();
  for (const [name, [array, size, whole]] of Object.entries(parts)) {
    made.setAttribute(name, new THREE.BufferAttribute(array, size, Boolean(whole)));
  }
  const order = new Uint16Array(index);
  if (turn) for (let k = 1; k < order.length; k += 3) [order[k], order[k + 1]] = [order[k + 1], order[k]];
  made.setIndex(new THREE.BufferAttribute(order, 1));
  return made;
}

const over = (from, by) => Float32Array.from(from, (n) => n / by);

// Everybody against us has a red edge, as in the game.
export function skin(map, edge) {
  const material = new THREE.MeshLambertMaterial({ map });
  if (!edge) return material;
  material.onBeforeCompile = (shader) => {
    shader.uniforms.edge = { value: new THREE.Color(edge) };
    shader.fragmentShader = `uniform vec3 edge;\n${shader.fragmentShader.replace("#include <opaque_fragment>", `
      float rim = 1.0 - abs(dot(normalize(vNormal), normalize(vViewPosition)));
      outgoingLight = mix(outgoingLight, edge, smoothstep(0.45, 0.95, rim) * 0.9);
      #include <opaque_fragment>`)}`;
  };
  material.customProgramCacheKey = () => `edge${edge}`;
  return material;
}

export class Wardrobe {
  constructor(assets) {
    this.assets = assets;
    this.bodies = new Map();
    this.guns = new Map();
    this.pictures = new Map();
  }

  async open() {
    this.motion ??= await load(`${this.assets}motion.json`, "json");
    this.poses ??= new Poses(this.motion);
    return this;
  }

  picture(name) {
    if (!this.pictures.has(name)) this.pictures.set(name, picture(`${this.assets}${name}`));
    return this.pictures.get(name);
  }

  body(agent) {
    const look = this.motion.agents[agent] ? agent : STANDIN[agent] ?? FALLBACK;
    if (!this.bodies.has(look)) this.bodies.set(look, this.#body(this.motion.agents[look]));
    return this.bodies.get(look);
  }

  async #body(is) {
    const [data, map] = await Promise.all([
      load(`${this.assets}agents/${is.bin}`, "arrayBuffer"), this.picture(`agents/${is.albedo}`)]);
    const [position, normal, uv, bone, weight, index, inverses] = is.layout, n = is.verts;
    return { map, inverses: new Float32Array(data.slice(inverses, inverses + this.motion.bones.length * 64)),
      geometry: geometry({
        position: [over(new Int16Array(data, position, n * 3), 10), 3],
        normal: [over(new Int8Array(data, normal, n * 3), 127), 3],
        uv: [over(new Uint16Array(data, uv, n * 2), 65535), 2],
        skinIndex: [new Uint8Array(data, bone, n * 4), 4],
        skinWeight: [new Uint8Array(data, weight, n * 4), 4, true],
      }, new Uint16Array(data, index, is.tris * 3)) };
  }

  // A gun as others see it, or null for one there is no model of, such as a knife.
  gun(name) {
    const look = GUNS[name] ?? name;
    if (!this.guns.has(look)) {
      this.guns.set(look, (look === "vandal" ? this.#vandal() : this.#gun(look)).catch(() => null));
    }
    return this.guns.get(look);
  }

  async #vandal() {
    const is = this.motion.vandal;
    const read = (text, Kind) => new Kind(Uint8Array.from(atob(text), (c) => c.charCodeAt(0)).buffer);
    return { attach: is.attach, parts: [{ map: await this.picture("guns/gun.png"), geometry: geometry({
      position: [over(read(is.pos, Int16Array), 10), 3], normal: [over(read(is.nrm, Int16Array), 32767), 3],
      uv: [over(read(is.uv, Uint16Array), 65535), 2] }, read(is.idx, Uint16Array)) }] };
  }

  async #gun(name) {
    const [is, data] = await Promise.all([
      load(`${this.assets}guns/${name}.json`, "json"), load(`${this.assets}guns/${name}.bin`, "arrayBuffer")]);
    const parts = is.parts.map(async (p) => ({
      map: p.texture && await this.picture(`guns/${p.texture}`),
      geometry: geometry({
        position: [over(new Int16Array(data, p.pos, p.verts * 3), is.posScale), 3],
        normal: [over(new Int16Array(data, p.nrm, p.verts * 3), 32767), 3],
        uv: [Float32Array.from(new Uint16Array(data, p.uv, p.verts * 2), (n) => n / 65535 * is.uvMax), 2],
      }, new Uint16Array(data, p.idx, p.tris * 3)) }));
    return { attach: is.attach, parts: await Promise.all(parts) };
  }
}

export class Actor {
  static async make(wardrobe, agent, guns, edge) {
    const actor = new Actor(), body = await wardrobe.body(key(agent));
    actor.poses = wardrobe.poses;
    actor.skeleton = actor.poses.skeleton(body.inverses);
    actor.root = new THREE.Group();             // stands on the floor, turned to where it looks
    actor.falls = new THREE.Group();            // tips over when shot
    const stage = new THREE.Group();
    stage.matrixAutoUpdate = false;
    stage.matrix.copy(STAGE);
    actor.mesh = new THREE.SkinnedMesh(body.geometry, skin(body.map, edge));
    actor.mesh.frustumCulled = false;
    actor.mesh.bind(actor.skeleton, new THREE.Matrix4());
    stage.add(actor.skeleton.bones[0], actor.mesh);
    actor.falls.add(stage);
    actor.root.add(actor.falls);
    actor.guns = new Map();
    const hand = actor.skeleton.bones.find((b) => b.name === HAND);
    for (const name of new Set(guns.map(key))) {
      const gun = await wardrobe.gun(name);
      if (!gun) continue;
      const held = new THREE.Group();
      held.position.fromArray(gun.attach.t);
      held.quaternion.fromArray(gun.attach.q);
      for (const part of gun.parts) {
        held.add(new THREE.Mesh(part.geometry, part.map ? skin(part.map, edge)
          : new THREE.MeshLambertMaterial({ color: 0x0b1016 })));
      }
      held.visible = false;
      hand.add(held);
      actor.guns.set(name, held);
    }
    return actor;
  }

  close() {
    this.root.traverse((o) => o.isMesh && o.material.dispose());
    this.skeleton.dispose();
  }

  // `is`: at (floor), yaw, pitch, speed, way, gone, crouch, air, gun, aims, dead (seconds
  // since, or null) and from (where the shot came from, as a yaw)
  pose(is) {
    const gun = this.guns.get(key(is.gun)), dead = is.dead !== null && is.dead !== undefined;
    for (const held of this.guns.values()) held.visible = held === gun && !(dead && is.dead > .25);
    const down = dead ? ease(is.dead / FALLS) : 0;
    this.root.position.copy(is.at);
    this.root.rotation.y = -is.yaw;
    const pose = this.poses.body({ ...is, armed: Boolean(gun), crouch: Math.max(is.crouch ?? 0, dead ? ease(is.dead / .3) * .55 : 0),
      speed: is.speed * (1 - down) });
    this.poses.put(pose, this.skeleton.bones, is.pitch * (1 - down));
    this.poses.give(pose);
    // Away from the shot, and flat on the floor a little above it.
    const away = (is.from ?? is.yaw) + Math.PI - is.yaw;
    this.falls.quaternion.setFromAxisAngle(AXIS.set(-Math.cos(away), 0, -Math.sin(away)), down * down * 1.5);
    this.falls.position.y = .12 * down;
  }
}

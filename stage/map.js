// One of Valorant's maps, ready to draw: its shapes merged by material, lit by the
// light that was baked into it.
//
// Distances are metres. The game's (x, y, z) in centimetres is (y, z, -x) / 100 here,
// which the files have applied already.
import * as THREE from "three";
import { GLTFLoader } from "three/addons/loaders/GLTFLoader.js";
import { KTX2Loader } from "three/addons/loaders/KTX2Loader.js";
import { MeshoptDecoder } from "three/addons/libs/meshopt_decoder.module.js";
import { again, load } from "./net.js";

const HIDDEN = /^(CollOnly_|VLayer_)/;          // shapes that only stop bullets or feet
const DECAL = /decal|blueprint|graffiti|sticker|mural|puddle/i;
const WORN = /EdgeDestruction/, WARMER = 3.5;     // broken plaster, which the files have as good as black
const TILE = 48;                                // metres; what is out of sight is skipped by tile
const L0 = 0.28209479;                          // the constant of the first light band

const LIGHT_HEAD = `
uniform sampler2D lmIrr; uniform sampler2D lmSH;
uniform float lmK; uniform float lmRange; uniform float lmScale; uniform vec3 lmMin;
uniform float lmCrystal;
varying vec2 vLm; varying vec3 vLmN; varying vec3 vLmAt;`;
const LIGHT = `{
  vec4 e = texture2D(lmIrr, vLm);
  vec3 lit = e.rgb * lmK * exp2(floor(e.a * 255.0 + 0.5) - 255.0);
  vec3 n = normalize(vLmN);
  if (!gl_FrontFacing) n = -n;
  vec3 sh = texture2D(lmSH, vLm).rgb * (2.0 * lmRange) - lmRange;
  float toward = max(0.0, dot(sh, vec3(n.x, n.y, -n.z)) + ${L0}) / ${L0};
  #ifdef USE_ALPHATEST
  toward = 1.0;                 // leaves are thin, and lit from wherever the light is
  #endif
  reflectedLight.indirectDiffuse = (lit * toward * lmScale) * RECIPROCAL_PI;
  #ifdef USE_ALPHATEST
  reflectedLight.indirectDiffuse = max(reflectedLight.indirectDiffuse, vec3(0.3));    // what is baked for some is none
  #endif
}
#include <aomap_fragment>
{
  // Radianite has no picture of its own. Its faces catch the light by how they are turned.
  vec3 n = normalize(cross(dFdx(vLmAt), dFdy(vLmAt)));
  float edge = 1.0 - abs(dot(n, normalize(cameraPosition - vLmAt)));
  float facet = 0.22 + 0.55 * edge * edge + 0.25 * max(0.0, n.y);
  reflectedLight.indirectDiffuse += lmMin * mix(1.0, facet, lmCrystal);
}`;

function loader(renderer, base) {
  const ktx2 = new KTX2Loader().setTranscoderPath(`${base}vendor/jsm/libs/basis/`)
    .setWorkerLimit(6).detectSupport(renderer);
  return [new GLTFLoader().setKTX2Loader(ktx2).setMeshoptDecoder(MeshoptDecoder), ktx2];
}

async function lightTexture(url, srgb) {
  const texture = await again(() => new THREE.TextureLoader().loadAsync(url))
    .catch(() => { throw new Error(`no picture at ${url.split("/").pop()}`); });
  texture.flipY = false;
  texture.colorSpace = srgb ? THREE.SRGBColorSpace : THREE.NoColorSpace;
  texture.generateMipmaps = false;
  texture.minFilter = texture.magFilter = THREE.LinearFilter;
  return texture;
}

// The number behind the # in a shape's name says which piece of the light is its own.
function lightOf(object, instances) {
  for (let o = object; o; o = o.parent) {
    const found = /#(\d+)$/.exec(o.name ?? "");
    if (found) return instances[found[1]];
  }
}

function lit(source, light) {
  const material = new THREE.MeshBasicMaterial({
    name: source.name, color: source.color, map: source.map, alphaMap: source.alphaMap,
    aoMap: source.aoMap, aoMapIntensity: source.aoMapIntensity, alphaTest: source.alphaTest,
    transparent: source.transparent, opacity: source.opacity, depthWrite: source.depthWrite,
    vertexColors: source.vertexColors, side: THREE.DoubleSide,
  });
  if (material.map) material.map.anisotropy = 8;
  material.alphaToCoverage = source.alphaTest > 0;      // leaves without ragged edges
  if (DECAL.test(source.name)) {
    Object.assign(material, { polygonOffset: true, polygonOffsetFactor: -4, polygonOffsetUnits: -16 });
  }
  if (WORN.test(source.name)) material.color.multiplyScalar(WARMER);
  const glow = source.emissive ?? new THREE.Color(0);
  if (!light) {                                 // nothing baked for it: an even, dim light
    material.color = material.color.clone().multiplyScalar(0.55).add(glow);
    return material;
  }
  material.onBeforeCompile = (shader) => {
    Object.assign(shader.uniforms, {
      lmIrr: { value: light.irr }, lmSH: { value: light.sh }, lmK: { value: light.K },
      lmRange: { value: light.range }, lmScale: { value: light.scale }, lmMin: { value: glow },
      lmCrystal: { value: source.map ? 0 : 1 },
    });
    shader.vertexShader = `attribute vec2 lmUv; varying vec2 vLm; varying vec3 vLmN; varying vec3 vLmAt;\n${
      shader.vertexShader.replace("#include <begin_vertex>",
        "vLm = lmUv; vLmN = normal; vLmAt = position;\n#include <begin_vertex>")}`;
    shader.fragmentShader = LIGHT_HEAD + shader.fragmentShader.replace("#include <aomap_fragment>", LIGHT);
  };
  material.customProgramCacheKey = () => "baked";
  return material;
}

// Pale at the horizon and blue above, behind everything.
export function sky() {
  const mesh = new THREE.Mesh(new THREE.SphereGeometry(900, 32, 24), new THREE.ShaderMaterial({
    side: THREE.BackSide, depthWrite: false,
    vertexShader: "varying vec3 way; void main() { way = position; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0); }",
    fragmentShader: `varying vec3 way;
      void main() {
        float up = normalize(way).y;
        vec3 low = vec3(0.56, 0.68, 0.77), high = vec3(0.11, 0.30, 0.56);
        gl_FragColor = vec4(mix(low, high, smoothstep(-0.05, 0.75, up)), 1.0);
        #include <colorspace_fragment>
      }`,
  }));
  mesh.renderOrder = -1;
  mesh.onBeforeRender = (_, __, camera) => mesh.matrixWorld.setPosition(camera.position) && mesh.modelViewMatrix.multiplyMatrices(camera.matrixWorldInverse, mesh.matrixWorld);
  mesh.frustumCulled = false;
  return mesh;
}

// Many small shapes become one per material and tile, in place, so a frame takes
// hundreds of draw calls and not thousands.
class Batch {
  constructor(material, colours) {
    this.material = material;
    this.colours = colours;
    this.parts = [];
    this.vertices = this.indices = 0;
  }

  add(geometry, matrix, light, group) {
    const index = geometry.index;
    const range = group ?? { start: 0, count: index ? index.count : geometry.attributes.position.count };
    this.parts.push({ geometry, matrix, light, range });
    this.vertices += geometry.attributes.position.count;
    this.indices += range.count;
  }

  mesh() {
    const position = new Float32Array(this.vertices * 3), normal = new Float32Array(this.vertices * 3);
    const uv = new Float32Array(this.vertices * 2), uv1 = new Float32Array(this.vertices * 2);
    const lmUv = new Float32Array(this.vertices * 2);
    const colour = this.colours ? new Float32Array(this.vertices * 4).fill(1) : null;
    const indices = new Uint32Array(this.indices);
    const p = new THREE.Vector3(), turn = new THREE.Matrix3();
    let v = 0, i = 0;
    for (const { geometry, matrix, light, range } of this.parts) {
      const a = geometry.attributes, index = geometry.index, first = v;
      turn.getNormalMatrix(matrix);
      for (let k = 0; k < a.position.count; k++, v++) {
        p.fromBufferAttribute(a.position, k).applyMatrix4(matrix).toArray(position, v * 3);
        if (a.normal) p.fromBufferAttribute(a.normal, k).applyMatrix3(turn).normalize().toArray(normal, v * 3);
        if (a.uv) { uv[v * 2] = a.uv.getX(k); uv[v * 2 + 1] = a.uv.getY(k); }
        if (a.uv1) {
          uv1[v * 2] = a.uv1.getX(k); uv1[v * 2 + 1] = a.uv1.getY(k);
          if (light) {
            lmUv[v * 2] = uv1[v * 2] * light.cs[0] + light.cb[0];
            lmUv[v * 2 + 1] = uv1[v * 2 + 1] * light.cs[1] + light.cb[1];
          }
        }
        if (colour && a.color) {
          colour.set([a.color.getX(k), a.color.getY(k), a.color.getZ(k),
            a.color.itemSize > 3 ? a.color.getW(k) : 1], v * 4);
        }
      }
      const mirrored = matrix.determinant() < 0;
      for (let k = 0; k < range.count; k += 3) {
        const at = (n) => first + (index ? index.getX(range.start + k + n) : range.start + k + n);
        indices[i++] = at(0); indices[i++] = at(mirrored ? 2 : 1); indices[i++] = at(mirrored ? 1 : 2);
      }
    }
    const merged = new THREE.BufferGeometry();
    merged.setAttribute("position", new THREE.BufferAttribute(position, 3));
    merged.setAttribute("normal", new THREE.BufferAttribute(normal, 3));
    merged.setAttribute("uv", new THREE.BufferAttribute(uv, 2));
    merged.setAttribute("uv1", new THREE.BufferAttribute(uv1, 2));
    merged.setAttribute("lmUv", new THREE.BufferAttribute(lmUv, 2));
    if (colour) merged.setAttribute("color", new THREE.BufferAttribute(colour, 4));
    merged.setIndex(new THREE.BufferAttribute(indices, 1));
    merged.computeBoundingSphere();
    const mesh = new THREE.Mesh(merged, this.material);
    mesh.matrixAutoUpdate = false;
    return mesh;
  }
}

export async function loadMap(renderer, base, assets, id) {
  const at = `${assets}maps/${id}`;
  const [gltf, ktx2] = loader(renderer, base);
  const [file, baked] = await Promise.all([again(() => gltf.loadAsync(`${at}.glb`)),
    load(`${at}.lightmaps.json`, "json")]);
  ktx2.dispose();
  const lights = Object.fromEntries(await Promise.all(Object.entries(baked.atlases).map(
    async ([key, atlas]) => [key, {
      irr: await lightTexture(`${assets}maps/${(atlas.avif ?? atlas).irr}`, true),
      sh: await lightTexture(`${assets}maps/${(atlas.avif ?? atlas).sh}`, false),
      K: atlas.K ?? baked.K, range: baked.shRange, scale: baked.displayScale ?? 1,
    }])));

  const batches = new Map(), materials = new Map(), group = new THREE.Group();
  const middle = new THREE.Vector3();
  file.scene.updateMatrixWorld(true);
  file.scene.traverse((o) => {
    if (!o.isMesh) return;
    for (let up = o; up; up = up.parent) if (HIDDEN.test(up.name)) return;
    const found = o.geometry.attributes.uv1 && lightOf(o, baked.inst), light = found && lights[found.a];
    if (!o.geometry.boundingSphere) o.geometry.computeBoundingSphere();
    middle.copy(o.geometry.boundingSphere.center).applyMatrix4(o.matrixWorld);
    const tile = `${Math.floor(middle.x / TILE)},${Math.floor(middle.z / TILE)}`;
    const add = (source, part) => {
      const look = `${source.uuid}|${light ? found.a : "-"}`;
      if (!materials.has(look)) materials.set(look, lit(source, light));
      // What can be seen through is sorted by distance, which needs it in smaller pieces.
      const key = `${look}|${source.transparent ? o.uuid : tile}`;
      if (!batches.has(key)) batches.set(key, new Batch(materials.get(look), source.vertexColors));
      batches.get(key).add(o.geometry, o.matrixWorld, light && found, part);
    };
    if (Array.isArray(o.material)) o.geometry.groups.forEach((g) => add(o.material[g.materialIndex], g));
    else add(o.material);
  });
  let triangles = 0;
  for (const batch of batches.values()) {
    group.add(batch.mesh());
    triangles += batch.indices / 3;
  }
  file.scene.traverse((o) => o.isMesh && o.geometry.dispose());
  return { group, triangles, batches: batches.size };
}

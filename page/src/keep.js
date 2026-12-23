// The keep: the machine in the middle. A bastioned citadel of lacquer, gold and gunmetal (art/keep.py) under a
// studio of soft lights, its eight shields closed over a glowing core; when a voice speaks they open.

import * as THREE from 'three';
import keepUrl from './keep.bin' with { type: 'file' };

export const MOODS = {
  dark: { color: [0.2, 0.38, 0.55], open: 0, glow: 0.35, windows: 0, breathe: 0.12, fps: 6 },
  asleep: { color: [1.0, 0.4, 0.1], open: 0, glow: 1.0, windows: 0.08, breathe: 0.22, fps: 12 },
  awake: { color: [0.36, 0.86, 1.0], open: 0.3, glow: 1.0, windows: 0.8, breathe: 0.14, fps: 30 },
  citadel: { color: [0.14, 1.0, 0.78], open: 0.78, glow: 1.5, windows: 1, breathe: 0, fps: 60 },
  you: { color: [1.0, 0.66, 0.12], open: 0.55, glow: 1.35, windows: 1, breathe: 0, fps: 60 },
};

/** Which mood the keep is in, from the call as the page knows it. */
export function moodOf({ muted, awake, voice = 0, user = 0 }) {
  if (muted) return 'asleep';
  if (voice > 0.06 && voice >= user) return 'citadel';
  if (user > 0.06) return 'you';
  return awake ? 'awake' : 'dark';
}

const ELEVATION = (44 * Math.PI) / 180;
const FOV = 16;
const WIDE = 3.5; // the canvas in keep radii
const TALL = 3.0;
const LIFT = 0.15; // the height that lands in the canvas' middle
const FLOOR = -0.17; // the height of the ground the keep stands on
const RIDE = { out: 0.085, up: 0.078 }; // how far the armour leaves ride when fully open
const BARS = 96;
export const POSED = ['slit', 'bastion_lamp', 'petal', 'petal_rise', 'petal_gold', 'petal_steel', 'petal_plate']; // the pieces pose() moves or lights
const D2R = Math.PI / 180;

const QUAD = `varying vec2 vUv; void main(){ vUv = uv; gl_Position = vec4(position.xy, 0.0, 1.0); }`;
const DOWN = `uniform sampler2D map; uniform vec2 texel; uniform float threshold; varying vec2 vUv;
vec3 take(vec2 o){ vec3 v = texture2D(map, vUv + o * texel).rgb; return any(isnan(v)) || any(isinf(v)) ? vec3(0.0) : clamp(v, 0.0, 16.0); }
void main(){
  vec3 c = take(vec2(0.)) * 0.25
    + (take(vec2(-1.,-1.)) + take(vec2(1.,-1.)) + take(vec2(-1.,1.)) + take(vec2(1.,1.))) * 0.125
    + (take(vec2(-2.,0.)) + take(vec2(2.,0.)) + take(vec2(0.,-2.)) + take(vec2(0.,2.))) * 0.0625;
  if (threshold > 0.0) { float l = max(c.r, max(c.g, c.b)); c *= max(0.0, l - threshold) / max(l, 1e-4); c = min(c, vec3(12.0)); }
  gl_FragColor = vec4(c, 1.0);
}`;
const UP = `uniform sampler2D map; uniform vec2 texel; varying vec2 vUv;
vec3 take(vec2 o){ return texture2D(map, vUv + o * texel).rgb; }
void main(){
  vec3 c = take(vec2(0.)) * 0.25
    + (take(vec2(-1.,0.)) + take(vec2(1.,0.)) + take(vec2(0.,-1.)) + take(vec2(0.,1.))) * 0.125
    + (take(vec2(-1.,-1.)) + take(vec2(1.,-1.)) + take(vec2(-1.,1.)) + take(vec2(1.,1.))) * 0.0625;
  gl_FragColor = vec4(c, 1.0);
}`;
const OUT = `uniform sampler2D scene; uniform sampler2D bloom; uniform float strength; uniform float exposure; varying vec2 vUv;
vec3 aces(vec3 x){ return clamp((x * (2.51 * x + 0.03)) / (x * (2.43 * x + 0.59) + 0.14), 0.0, 1.0); }
void main(){
  vec4 s = texture2D(scene, vUv);
  if (any(isnan(s)) || any(isinf(s))) s = vec4(0.0);
  s.rgb = clamp(s.rgb, 0.0, 16.0); // a glint that overflows never reaches the screen as a coloured speck
  vec3 b = texture2D(bloom, vUv).rgb * strength;
  vec2 d = (vUv - 0.5) * 2.0;
  float edge = 1.0 - smoothstep(0.62, 1.0, max(abs(d.x), abs(d.y)));
  vec3 c = aces((s.rgb + b * edge) * exposure);
  c = mix(c * 12.92, 1.055 * pow(c, vec3(1.0 / 2.4)) - 0.055, step(0.0031308, c));
  float n = fract(sin(dot(gl_FragCoord.xy, vec2(12.9898, 78.233))) * 43758.5453) - 0.5;
  c = max(c + n / 255.0 * step(0.002, c), 0.0);
  gl_FragColor = vec4(c, s.a);
}`;

const basic = (r = 1, g = 1, b = 1, extra = {}) => new THREE.MeshBasicMaterial({ color: new THREE.Color().setRGB(r, g, b), ...extra });

// a metal that also loses its reflections where the bake says no light reaches, and that can be drawn a second
// time, mirrored under the floor, as its own faint reflection
const MIRROR = { value: 0 };
function metal(params, shade = 1) {
  const m = new THREE.MeshPhysicalMaterial({ vertexColors: true, ...params });
  m.onBeforeCompile = (shader) => {
    shader.uniforms.mirrored = MIRROR;
    shader.vertexShader = shader.vertexShader
      .replace('#include <common>', '#include <common>\nvarying float vUp;')
      .replace('#include <project_vertex>', `#include <project_vertex>
  vec4 standing = vec4(transformed, 1.0);
  #ifdef USE_INSTANCING
  standing = instanceMatrix * standing;
  #endif
  vUp = (modelMatrix * standing).y;`);
    shader.fragmentShader = shader.fragmentShader
      .replace('#include <common>', '#include <common>\nuniform float mirrored; varying float vUp;')
      .replace('#include <color_fragment>', 'diffuseColor.rgb *= mix(vec3(1.0), vColor.rgb, 0.55);')
      .replace('#include <opaque_fragment>', `outgoingLight *= mix(1.0, pow(max(vColor.r, 0.0), 1.5), ${shade.toFixed(2)}); // multisampling can carry the bake below 0 at an edge: pow of that is not a number
  outgoingLight *= mix(1.0, 0.5 * clamp(1.0 + (vUp - (${FLOOR.toFixed(3)})) / 0.36, 0.0, 1.0), mirrored);
  if (min(outgoingLight.r, min(outgoingLight.g, outgoingLight.b)) < 0.0) outgoingLight = vec3(0.0); // light is never negative: such a pixel is an extrapolated edge, and would show as a coloured speck\n#include <opaque_fragment>`);
  };
  m.customProgramCacheKey = () => `ao${shade}`;
  return m;
}

// the ground under the keep: the slits' light falling on it, the lines ruled into it that catch that light,
// and the dark seam where the plinth touches
const FLOOR_VERTEX = 'varying vec2 vP; void main(){ vec4 w = modelMatrix * vec4(position, 1.0); vP = w.xz; gl_Position = projectionMatrix * viewMatrix * w; }';
const FLOOR_FRAGMENT = `uniform vec3 tone; uniform float power; varying vec2 vP;
void main(){
  float light = 0.0; float oct = 0.0; float side = 0.0;
  for (int i = 0; i < 8; i++) {
    float a = float(i) * 0.7853981634;
    vec2 n = vec2(cos(a), sin(a));
    float u = dot(vP, n), v = dot(vP, vec2(-n.y, n.x));
    oct = max(oct, u);
    float du = u - 1.064, dv = max(abs(v) - 0.30, 0.0);
    float out_ = smoothstep(-0.012, 0.02, du);
    light += out_ * (0.62 / (1.0 + (du * du + dv * dv) / 0.0055) + 0.2 / (1.0 + (du * du + dv * dv) / 0.07));
  }
  oct /= 0.9238795;
  float r = length(vP);
  float fade = 1.0 - smoothstep(1.34, 1.72, r);
  // concentric octagons and the eight seams between them
  float aa = fwidth(oct) * 1.2;
  float line = 0.0;
  line = max(line, 1.0 - smoothstep(0.0, aa, abs(oct - 1.215)));
  line = max(line, 0.8 * (1.0 - smoothstep(0.0, aa, abs(oct - 1.345))));
  line = max(line, 0.65 * (1.0 - smoothstep(0.0, aa, abs(oct - 1.50))));
  line = max(line, 0.45 * (1.0 - smoothstep(0.0, aa, abs(oct - 1.66))));
  float ang = atan(vP.y, vP.x) - 0.3926991;
  float seam = abs(ang - 0.7853981634 * floor(ang / 0.7853981634 + 0.5)) * r;
  line = max(line, 0.7 * (1.0 - smoothstep(0.0, aa, seam)) * step(1.15, oct) * step(oct, 1.66));
  float touch = exp(-max(oct - 1.147, 0.0) / 0.028);
  vec3 lit = tone * power * (light * 0.5 + line * (0.05 + light * 1.5)) * fade;
  lit += vec3(0.045, 0.2, 0.26) * line * 0.45 * fade;
  float dark = clamp(0.5 * (1.0 - smoothstep(1.2, 1.72, r)) + 0.42 * touch, 0.0, 0.93);
  lit *= 1.0 - 0.85 * touch;
  gl_FragColor = vec4(lit + vec3(0.0015, 0.0045, 0.007) * dark, dark);
}`;

function panel(scene, az, el, w, h, color, power, round = false) {
  const geo = round ? new THREE.CircleGeometry(w / 2, 24) : new THREE.PlaneGeometry(w, h);
  const mesh = new THREE.Mesh(geo, basic(color[0] * power, color[1] * power, color[2] * power, { side: THREE.DoubleSide }));
  const a = az * D2R;
  const e = el * D2R;
  mesh.position.set(Math.cos(a) * Math.cos(e) * 8, Math.sin(e) * 8, Math.sin(a) * Math.cos(e) * 8);
  mesh.lookAt(0, 0, 0);
  scene.add(mesh);
}

// The room the metal reflects: dark teal walls, a few soft boxes, two thin strips that draw lines on the lacquer.
function studio(renderer) {
  const scene = new THREE.Scene();
  const dome = new THREE.SphereGeometry(20, 32, 16);
  const colors = [];
  const p = dome.attributes.position;
  for (let i = 0; i < p.count; i += 1) {
    const y = p.getY(i) / 20;
    const sky = y > 0 ? [0.016 + 0.05 * y, 0.05 + 0.09 * y, 0.075 + 0.13 * y] : [0.006, 0.014, 0.02];
    colors.push(...sky);
  }
  dome.setAttribute('color', new THREE.Float32BufferAttribute(colors, 3));
  scene.add(new THREE.Mesh(dome, new THREE.MeshBasicMaterial({ vertexColors: true, side: THREE.BackSide })));
  panel(scene, 135, 48, 5.2, 3.4, [1.0, 0.82, 0.62], 4.2); // the key, warm, front left
  panel(scene, -55, 24, 1.1, 6.5, [0.3, 0.82, 1.0], 6.5); // the rim, back right
  panel(scene, -140, 20, 0.8, 5.5, [0.35, 0.75, 1.0], 3.2);
  panel(scene, 90, 14, 11, 0.32, [0.9, 0.95, 1.0], 2.6); // the line along every front face
  panel(scene, 40, 34, 0.45, 4.6, [1.0, 0.93, 0.86], 4.5);
  panel(scene, 0, 88, 6, 6, [0.55, 0.72, 0.9], 0.4);
  panel(scene, 90, 66, 9, 0.22, [0.85, 0.94, 1.0], 4.0); // the two lines across every top face
  panel(scene, -90, 40, 7, 0.2, [0.55, 0.85, 1.0], 4.2);
  panel(scene, 178, 30, 0.22, 6, [0.8, 0.9, 1.0], 4.0);
  panel(scene, 2, 38, 0.2, 5, [1.0, 0.86, 0.7], 3.6);
  panel(scene, 160, 6, 0.5, 0.5, [1.0, 0.6, 0.3], 14, true);
  panel(scene, 25, 8, 0.4, 0.4, [0.7, 0.9, 1.0], 12, true);
  panel(scene, -95, 52, 0.7, 0.7, [1.0, 0.95, 0.9], 9, true);
  const pmrem = new THREE.PMREMGenerator(renderer);
  const env = pmrem.fromScene(scene, 0.015, 0.1, 60).texture;
  pmrem.dispose();
  scene.traverse((o) => {
    o.geometry?.dispose();
    o.material?.dispose();
  });
  return env;
}

export function decode(buffer) {
  const size = new DataView(buffer).getUint32(0, true);
  const parts = JSON.parse(new TextDecoder().decode(new Uint8Array(buffer, 4, size)));
  const base = 4 + size;
  return parts.map((part) => {
    const at = (Type, from, n) => new Type(buffer.slice(base + from, base + from + n * Type.BYTES_PER_ELEMENT));
    const pos = at(Int16Array, part.pos, part.nv * 3);
    const nor = at(Int8Array, part.nor, part.nv * 3);
    const ao = at(Uint8Array, part.ao, part.nv);
    const position = new Float32Array(part.nv * 3);
    const color = new Float32Array(part.nv * 3);
    for (let i = 0; i < part.nv * 3; i += 1) position[i] = (pos[i] / 32767) * part.scale;
    for (let i = 0; i < part.nv; i += 1) {
      color.fill(ao[i] / 255, i * 3, i * 3 + 3);
      // a sliver of a triangle bakes no direction; a zero normal would light its pixels as not-a-number
      if (!nor[i * 3] && !nor[i * 3 + 1] && !nor[i * 3 + 2]) nor[i * 3 + 1] = 127;
    }
    return { name: part.name, count: part.count, step: part.step, position, normal: nor, color, index: at(Uint16Array, part.idx, part.ni) };
  });
}

// white at the middle, falling outward, each facet of the jewel catching it differently
function shine(part, color) {
  const { position, normal } = part;
  for (let i = 0; i < color.count; i += 1) {
    const r = Math.hypot(position[i * 3], position[i * 3 + 2]);
    let k;
    if (part.name === 'jewel') {
      const facet = (normal[i * 3] * -0.45 + normal[i * 3 + 1] * 0.74 + normal[i * 3 + 2] * 0.5) / 127;
      k = (0.42 + 1.5 * Math.max(0, 1 - r / 0.14) ** 1.6) * (0.35 + 0.95 * Math.max(0, facet));
    } else k = 0.12 + 1.1 * Math.max(0, 1 - (r - 0.12) / 0.19) ** 2;
    color.setXYZ(i, k, k, k);
  }
}

export class Keep {
  constructor(canvas, { calm = false, onFault = () => {} } = {}) {
    Object.assign(this, { canvas, calm, onFault });
    const gl = canvas.getContext('webgl2', { alpha: true, premultipliedAlpha: true, antialias: false, powerPreference: 'high-performance' });
    if (!gl) throw new Error('no WebGL2');
    this.renderer = new THREE.WebGLRenderer({ canvas, context: gl });
    this.renderer.setClearColor(0x000000, 0);
    this.scene = new THREE.Scene();
    this.camera = new THREE.PerspectiveCamera(FOV, WIDE / TALL, 1, 40);
    const far = TALL / 2 / Math.tan((FOV / 2) * D2R);
    this.camera.position.set(0, LIFT + Math.sin(ELEVATION) * far, Math.cos(ELEVATION) * far);
    this.camera.lookAt(0, LIFT, 0);
    this.scene.environment = studio(this.renderer);
    this.lights();
    this.input = { mood: 'dark', spectrum: null, share: null };
    this.mood = 'dark';
    this.tone = new THREE.Color().setRGB(...MOODS.dark.color);
    this.open = 0;
    this.lit = { glow: MOODS.dark.glow, windows: 0 };
    this.bars = new Float32Array(BARS);
    this.level = 0;
    this.clock = 0;
    this.waited = 1;
    this.flashes = [];
    this.stage();
    this.fx();
    this.post();
    this.ready = this.load().catch((err) => {
      console.warn('the keep could not be read:', err);
      onFault(`The middle could not be drawn: ${err.message}.`);
    });
  }

  lights() {
    const key = new THREE.DirectionalLight(new THREE.Color().setRGB(1.0, 0.82, 0.62), 1.6);
    key.position.set(-3.2, 4.2, 3);
    const rim = new THREE.DirectionalLight(new THREE.Color().setRGB(0.22, 0.72, 1.0), 2.8);
    rim.position.set(3.4, 1.8, -3.4);
    const side = new THREE.DirectionalLight(new THREE.Color().setRGB(0.3, 0.55, 1.0), 0.9);
    side.position.set(4, 1.2, 2.2);
    this.heart = new THREE.PointLight(0xffffff, 0.6, 2.2, 1.6);
    this.heart.position.set(0, 0.36, 0);
    this.spill = new THREE.PointLight(0xffffff, 0.3, 1.8, 1.4);
    this.spill.position.set(0, 0.95, 0);
    this.scene.add(key, rim, side, this.heart, this.spill);
  }

  // what is not metal: the floor, the glare round the core, the light it throws up, the voice's bars
  stage() {
    const add = (mesh) => (this.scene.add(mesh), mesh);
    const additive = { blending: THREE.CustomBlending, blendSrc: THREE.OneFactor, blendDst: THREE.OneFactor, blendSrcAlpha: THREE.ZeroFactor, blendDstAlpha: THREE.OneFactor, transparent: true, depthWrite: false };
    const uniforms = () => ({ tone: { value: new THREE.Color() }, power: { value: 0 } });
    this.floor = add(new THREE.Mesh(new THREE.PlaneGeometry(3.6, 3.6), new THREE.ShaderMaterial({
      uniforms: uniforms(), vertexShader: FLOOR_VERTEX, fragmentShader: FLOOR_FRAGMENT, transparent: true, depthWrite: false,
      blending: THREE.CustomBlending, blendSrc: THREE.OneFactor, blendDst: THREE.OneMinusSrcAlphaFactor,
    })));
    this.floor.rotation.x = -Math.PI / 2;
    this.floor.position.y = FLOOR - 0.001;
    this.halo = add(new THREE.Mesh(new THREE.PlaneGeometry(1.5, 1.5), new THREE.ShaderMaterial({
      uniforms: uniforms(),
      vertexShader: 'varying vec2 vP; void main(){ vP = position.xy / 0.75; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0); }',
      fragmentShader: 'uniform vec3 tone; uniform float power; varying vec2 vP; void main(){ float r = length(vP); float g = exp(-r * r * 26.0) * 0.55 + exp(-r * r * 5.0) * 0.13; gl_FragColor = vec4(tone * g * power * (1.0 - smoothstep(0.75, 1.0, r)), 0.0); }',
      depthTest: false, ...additive,
    })));
    this.halo.position.set(0, 0.27, 0);
    this.halo.quaternion.copy(this.camera.quaternion);
    this.halo.renderOrder = 3;
    this.beam = add(new THREE.Mesh(new THREE.CylinderGeometry(0.34, 0.16, 1.0, 48, 1, true), new THREE.ShaderMaterial({
      uniforms: uniforms(),
      vertexShader: 'varying float vH; varying vec3 vN; varying vec3 vV; void main(){ vH = position.y + 0.5; vec4 mv = modelViewMatrix * vec4(position,1.0); vN = normalMatrix * normal; vV = -mv.xyz; gl_Position = projectionMatrix * mv; }',
      fragmentShader: 'uniform vec3 tone; uniform float power; varying float vH; varying vec3 vN; varying vec3 vV; void main(){ float f = pow(abs(dot(normalize(vN), normalize(vV))), 2.5); gl_FragColor = vec4(tone * power * f * pow(1.0 - vH, 1.6), 0.0); }',
      side: THREE.DoubleSide, ...additive,
    })));
    this.beam.position.y = 0.76;

    const bar = new THREE.BoxGeometry(0.026, 1, 0.014).translate(0, 0.5, 0);
    this.spectrum = add(new THREE.InstancedMesh(bar, basic(1, 1, 1, { toneMapped: false }), BARS));
    this.spectrum.setColorAt(0, new THREE.Color());
    this.spectrum.frustumCulled = false;
    this.dummy = new THREE.Object3D();
  }

  fx() {
    this.lamp = { slit: basic(), windows: basic(), mast_lamp: basic(), bastion_lamp: basic(), under_glow: basic(), hot_ring: basic(), core_floor: basic(1, 1, 1, { vertexColors: true }), jewel: basic(1, 1, 1, { vertexColors: true }) };
    this.crownLit = basic();
  }

  async load() {
    const response = await fetch(keepUrl);
    if (!response.ok) throw new Error(`keep.bin answered ${response.status}`);
    const parts = decode(await response.arrayBuffer());
    const lost = POSED.filter((name) => !parts.some((part) => part.name === name));
    if (lost.length) throw new Error(`keep.bin lacks ${lost.join(', ')}`);
    const rgb = (r, g, b) => new THREE.Color().setRGB(r, g, b);
    const crimson = metal({ color: rgb(0.36, 0.007, 0.018), metalness: 0.74, roughness: 0.25, clearcoat: 1, clearcoatRoughness: 0.045, envMapIntensity: 1.7 });
    const gold = metal({ color: rgb(0.95, 0.6, 0.2), metalness: 1, roughness: 0.2, envMapIntensity: 1.35 }, 0.8);
    const gun = metal({ color: rgb(0.13, 0.165, 0.2), metalness: 1, roughness: 0.29, clearcoat: 0.3, clearcoatRoughness: 0.15, envMapIntensity: 1.7 });
    const deck = metal({ color: rgb(0.07, 0.095, 0.12), metalness: 0.95, roughness: 0.38, envMapIntensity: 1.5 });
    const dark = metal({ color: rgb(0.02, 0.03, 0.04), metalness: 0.8, roughness: 0.36, envMapIntensity: 1.3 });
    const steel = metal({ color: rgb(0.56, 0.62, 0.68), metalness: 1, roughness: 0.2, envMapIntensity: 1.5 }, 0.8);
    const copper = metal({ color: rgb(0.9, 0.4, 0.17), metalness: 1, roughness: 0.27, envMapIntensity: 1.3 }, 0.6);
    const wear = {
      plinth_low: dark, plinth: gun, studs: gold, deck, deck_steel: steel, deck_dark: dark,
      bastion_body: gun, bastion: crimson, bastion_gold: gold, bastion_steel: steel, bastion_vents: dark,
      mast: gun, mast_gold: gold,
      curtain: deck, curtain_cap: crimson, conduit: steel, curtain_gold: gold, drum: gun, drum_gold: gold, fins: dark,
      petal: crimson, petal_plate: gun, petal_rise: crimson, petal_gold: gold, petal_steel: steel,
      underfloor: dark, under_ribs: gun, core_ring: gun, core_lip: gold, core_steel: steel,
      coil_former: dark, coil_wire: copper, spoke: gun, spoke_gold: gold, seat_out: gun, seat_in: gun, crown: dark,
    };
    this.meshes = {};
    const body = new THREE.Group();
    for (const part of parts) {
      const geo = new THREE.BufferGeometry();
      geo.setAttribute('position', new THREE.BufferAttribute(part.position, 3));
      geo.setAttribute('normal', new THREE.BufferAttribute(part.normal, 3, true));
      geo.setAttribute('color', new THREE.BufferAttribute(part.color, 3));
      geo.setIndex(new THREE.BufferAttribute(part.index, 1));
      const material = wear[part.name] ?? this.lamp[part.name];
      if (!material) {
        console.warn('the keep has a piece nobody dresses:', part.name);
        continue;
      }
      if (part.name === 'jewel' || part.name === 'core_floor') shine(part, geo.attributes.color);
      const mesh = new THREE.InstancedMesh(geo, material, part.count);
      for (let i = 0; i < part.count; i += 1) mesh.setMatrixAt(i, this.dummy.matrix.makeRotationY(-i * part.step * D2R));
      mesh.frustumCulled = false;
      if (part.name === 'crown') mesh.rotation.y = Math.PI / 2; // the dial fills clockwise from the top
      this.meshes[part.name] = mesh;
      body.add(mesh);
      if (part.name === 'crown') {
        this.crownData = new THREE.InstancedMesh(geo, this.crownLit, part.count);
        this.crownData.instanceMatrix = mesh.instanceMatrix.clone();
        this.crownData.position.y = 0.002;
        this.crownData.rotation.y = Math.PI / 2;
        this.crownData.frustumCulled = false;
        this.crownData.count = 0;
        this.scene.add(this.crownData);
      }
    }
    this.scene.add(body);
    this.body = body; // drawn from here on
    this.opened = -1;
    this.waited = 1;
  }

  post() {
    const geo = new THREE.BufferGeometry();
    geo.setAttribute('position', new THREE.Float32BufferAttribute([-1, -1, 0, 3, -1, 0, -1, 3, 0], 3));
    geo.setAttribute('uv', new THREE.Float32BufferAttribute([0, 0, 2, 0, 0, 2], 2));
    this.quad = new THREE.Mesh(geo);
    this.quad.frustumCulled = false;
    this.flat = new THREE.Scene();
    this.flat.add(this.quad);
    this.ortho = new THREE.OrthographicCamera(-1, 1, 1, -1, 0, 1);
    const pass = (fragment, uniforms, extra = {}) => new THREE.ShaderMaterial({ vertexShader: QUAD, fragmentShader: fragment, uniforms, depthTest: false, depthWrite: false, ...extra });
    this.down = pass(DOWN, { map: { value: null }, texel: { value: new THREE.Vector2() }, threshold: { value: 0 } });
    this.up = pass(UP, { map: { value: null }, texel: { value: new THREE.Vector2() } }, { transparent: true, blending: THREE.CustomBlending, blendSrc: THREE.OneFactor, blendDst: THREE.OneFactor });
    this.out = pass(OUT, { scene: { value: null }, bloom: { value: null }, strength: { value: 0.16 }, exposure: { value: 1.0 } }, { blending: THREE.NoBlending });
    const target = (samples = 0) => new THREE.WebGLRenderTarget(4, 4, { type: THREE.HalfFloatType, samples, depthBuffer: samples > 0 });
    this.main = target(4);
    this.mips = [target(), target(), target(), target(), target(), target()];
  }

  /** Stands the keep with its middle at (x, y) css px, `r` its radius there, `k` the view's zoom. */
  place(x, y, r, k = 1) {
    const w = Math.round(r * WIDE);
    const h = Math.round(r * TALL);
    const style = this.canvas.style;
    style.width = `${w}px`;
    style.height = `${h}px`;
    style.transform = `translate(${(x - (w * k) / 2).toFixed(1)}px, ${(y - (h * k) / 2).toFixed(1)}px) scale(${k})`;
    // in half steps, so a zoom does not make every buffer anew on every frame
    const ratio = Math.min(2, devicePixelRatio * Math.ceil(Math.min(k, 2) * 2) / 2);
    const pw = Math.min(2400, Math.round(w * ratio));
    const ph = Math.round((pw * h) / w);
    this.at = { x, y, r, k };
    if (pw === this.pw && ph === this.ph) return;
    this.pw = pw;
    this.ph = ph;
    this.renderer.setSize(pw, ph, false);
    this.main.setSize(pw, ph);
    let [mw, mh] = [pw, ph];
    for (const mip of this.mips) {
      mw = Math.max(2, mw >> 1);
      mh = Math.max(2, mh >> 1);
      mip.setSize(mw, mh);
    }
    this.waited = 1;
  }

  /** After a lost context came back: three uploads meshes and shaders again, but the reflections lived on the GPU alone. */
  revive() {
    this.scene.environment = studio(this.renderer);
    this.pw = 0;
    this.waited = 1;
  }

  set(input) {
    Object.assign(this.input, input);
  }

  /** A message leaves or arrives: the pylon facing `degrees` flares. */
  flash(degrees) {
    const i = ((Math.round((degrees - 22.5) / 45) % 8) + 8) % 8; // the bastion that faces it
    this.flashes.push({ i, age: 0 });
    this.waited = 1;
  }

  draw(dt) {
    if (!this.at || !this.body) return false;
    const mood = MOODS[this.input.mood] ?? MOODS.dark;
    if (this.input.mood !== this.mood) {
      this.mood = this.input.mood;
      this.waited = 1;
    }
    const spectrum = this.input.spectrum;
    const level = this.input.mood === 'you' || this.input.mood === 'citadel' ? this.input.level ?? 0 : 0;
    const moving = Math.abs(this.open - (mood.open + level * 0.22)) > 0.004 || level > 0.01 || this.flashes.length > 0 || this.bars.some((b) => b > 0.012);
    this.waited += dt;
    const fps = this.calm ? (moving ? 20 : 2) : moving ? 60 : mood.fps;
    if (this.waited < 1 / fps - 0.004) return false;
    const step = Math.min(0.1, this.waited);
    this.waited = 0;
    this.clock += step;
    this.pose(step, mood, level, spectrum);
    this.render();
    return true;
  }

  pose(dt, mood, level, spectrum) {
    const ease = (rate) => (this.calm ? 1 : 1 - Math.exp(-dt * rate));
    this.level += (level - this.level) * ease(level > this.level ? 22 : 7);
    this.tone.lerp(new THREE.Color().setRGB(...mood.color), ease(8));
    this.open += (Math.min(1, mood.open + this.level * 0.3) - this.open) * ease(7);
    this.lit.glow += (mood.glow - this.lit.glow) * ease(5);
    this.lit.windows += (mood.windows - this.lit.windows) * ease(3);
    const t = this.clock;
    const breath = this.calm ? 1 : 1 - mood.breathe + mood.breathe * (0.5 + 0.5 * Math.sin((t * Math.PI * 2) / 5.5)) * 2;
    const glow = this.lit.glow * breath;
    const tone = this.tone;
    const lit = (material, k, white = 0) => material.color.copy(tone).lerp(new THREE.Color(1, 1, 1), white).multiplyScalar(k);

    const open = this.open;
    const voice = this.level;
    lit(this.lamp.jewel, glow * 2.3 + open * 1.4 + voice * 3, 0.42);
    lit(this.lamp.hot_ring, glow * 2.6 + open * 1.6 + voice * 4, 0.3);
    lit(this.lamp.core_floor, glow * 0.62 + open * 0.55 + voice * 1.5, 0.0);
    lit(this.lamp.under_glow, glow * 1.3 + open * 2.2 + voice * 3.5, 0.1);
    this.halo.material.uniforms.tone.value.copy(tone);
    this.halo.material.uniforms.power.value = glow * 0.4 + open * 0.06 + voice * 0.6;
    this.beam.material.uniforms.tone.value.copy(tone);
    this.beam.material.uniforms.power.value = open * (0.1 + voice * 0.75);
    this.beam.visible = open > 0.05;
    this.heart.color.copy(tone);
    this.heart.intensity = glow * 0.42 + open * 0.2 + voice * 0.7;
    this.spill.color.copy(tone);
    this.spill.intensity = glow * 0.16 + voice * 1.0;
    this.floor.material.uniforms.tone.value.copy(tone);
    this.floor.material.uniforms.power.value = 0.62 * glow + voice * 1.0;

    lit(this.lamp.slit, 0.5 + glow * 2.0 + voice * 2, 0.12);
    this.lamp.windows.color.setRGB(1.0, 0.62, 0.22).multiplyScalar(0.04 + this.lit.windows * 1.7);
    lit(this.lamp.mast_lamp, 0.55 + glow * 1.2 + voice * 2.2, 0.1);
    lit(this.lamp.bastion_lamp, 0.4 + glow * 1.6 + voice * 2, 0.1);
    lit(this.crownLit, 0.9 + voice * 1.2 + glow * 0.3, 0.35);

    if (this.crownData) {
      const share = this.input.share;
      this.crownData.count = share == null ? 0 : Math.max(share > 0 ? 1 : 0, Math.round(share * 24));
    }

    // the armour leaves ride out and up off the core; their lips a little further
    if (Math.abs(open - this.opened) > 0.0008) {
      this.opened = open;
      const th = 22.5 * D2R;
      const turn = new THREE.Matrix4();
      const slide = new THREE.Matrix4();
      for (const [name, far, high] of [['petal', 1, 1], ['petal_rise', 0.75, 1.3], ['petal_gold', 1, 1], ['petal_steel', 1, 1], ['petal_plate', 1.45, 0.55]]) {
        const mesh = this.meshes[name];
        const out = open * RIDE.out * far;
        slide.makeTranslation(Math.cos(th) * out, open * RIDE.up * high, Math.sin(th) * out);
        for (let i = 0; i < 8; i += 1) mesh.setMatrixAt(i, turn.makeRotationY(-i * 45 * D2R).multiply(slide));
        mesh.instanceMatrix.needsUpdate = true;
      }
    }

    // a flare runs round the feet when a message goes or comes
    for (const f of this.flashes) f.age += dt;
    this.flashes = this.flashes.filter((f) => f.age < 1.4);
    const color = new THREE.Color();
    for (let i = 0; i < 8; i += 1) {
      const hot = this.flashes.filter((f) => f.i === i).reduce((s, f) => s + Math.exp(-f.age * 3.2), 0);
      color.setRGB(1 + hot * 5, 1 + hot * 5, 1 + hot * 5);
      this.meshes.bastion_lamp.setColorAt(i, color);
      this.meshes.slit.setColorAt(i, color);
    }
    this.meshes.bastion_lamp.instanceColor.needsUpdate = true;
    this.meshes.slit.instanceColor.needsUpdate = true;

    // the voice's sound, round the foot: the two halves mirror each other from the front
    const quiet = new THREE.Color().setRGB(0.1, 0.34, 0.44);
    for (let i = 0; i < BARS; i += 1) {
      const a = (i + 0.5) / BARS;
      const from = Math.abs(((a * 360 - 90 + 540) % 360) - 180) / 180; // 0 at the front, 1 at the back
      const bin = Math.floor(from * 44);
      const heard = spectrum && (this.input.mood === 'you' || this.input.mood === 'citadel') ? spectrum[bin] / 255 : 0;
      const goal = 0.008 + Math.pow(heard, 1.15) * 0.62; // his voice and Citadel's: a ring of its sound, standing round the keep
      this.bars[i] += (goal - this.bars[i]) * ease(goal > this.bars[i] ? 30 : 9);
      const deg = a * 360;
      this.dummy.position.set(Math.cos(deg * D2R) * 1.405, FLOOR, Math.sin(deg * D2R) * 1.405);
      this.dummy.rotation.set(0, -deg * D2R, 0);
      this.dummy.scale.set(1, this.bars[i], 1);
      this.dummy.updateMatrix();
      this.spectrum.setMatrixAt(i, this.dummy.matrix);
      const big = Math.min(1, this.bars[i] / 0.14);
      color.copy(quiet).lerp(tone, big).multiplyScalar(1 + big * 2.4);
      this.spectrum.setColorAt(i, color);
    }
    this.spectrum.instanceMatrix.needsUpdate = true;
    this.spectrum.instanceColor.needsUpdate = true;
  }

  render() {
    const r = this.renderer;
    r.setRenderTarget(this.main);
    r.clear();
    r.autoClear = false;
    // the reflection: the keep mirrored under the floor, the floor drawn over it, then everything above
    const above = this.scene.children.filter((o) => o !== this.body && o !== this.floor && !o.isLight && o.visible);
    for (const o of above) o.visible = false;
    this.body.scale.y = -1;
    this.body.position.y = 2 * FLOOR;
    MIRROR.value = 1;
    r.render(this.scene, this.camera);
    MIRROR.value = 0;
    this.body.scale.y = 1;
    this.body.position.y = 0;
    r.clearDepth();
    for (const o of above) o.visible = true;
    this.floor.visible = false;
    r.render(this.scene, this.camera);
    this.floor.visible = true;
    r.autoClear = true;
    let from = this.main;
    this.quad.material = this.down;
    this.mips.forEach((mip, i) => {
      this.down.uniforms.map.value = from.texture;
      this.down.uniforms.texel.value.set(1 / from.width, 1 / from.height);
      this.down.uniforms.threshold.value = i === 0 ? 1.05 : 0;
      r.setRenderTarget(mip);
      r.render(this.flat, this.ortho);
      from = mip;
    });
    this.quad.material = this.up;
    r.autoClear = false;
    for (let i = this.mips.length - 1; i > 0; i -= 1) {
      this.up.uniforms.map.value = this.mips[i].texture;
      this.up.uniforms.texel.value.set(1 / this.mips[i].width, 1 / this.mips[i].height);
      r.setRenderTarget(this.mips[i - 1]);
      r.render(this.flat, this.ortho);
    }
    r.autoClear = true;
    this.quad.material = this.out;
    this.out.uniforms.scene.value = this.main.texture;
    this.out.uniforms.bloom.value = this.mips[0].texture;
    r.setRenderTarget(null);
    r.clear();
    r.render(this.flat, this.ortho);
  }
}

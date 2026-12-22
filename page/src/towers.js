// The fleet: one tower per chat, standing on its machine's stretch of the wall.
//
// - radiusOf(row, clock): how far from the Keep a chat stands, by how long ago it last did anything.
// - arrange(rows, clock): where every chat stands (pure: the test's subject).
// - Towers: the towers, their beacons, their rings and their name tags.
//
// What a tower says: height = the chat's transcript size (hatched when the size cannot be read);
// lit windows and a teal beacon = working; an amber pulsing beacon = waits on the owner;
// a dim teal steady beacon = gone quiet at work; a pale steady beacon = idle; a grey stub on the outer wall = dead, lost or killed.
// distance from the Keep = time since its last activity: working stands nearest, a week-old chat farthest;
// RINGS are the marks on the ground that say so.

import * as THREE from 'three';
import { gone } from './store.js';

export const R_NEAR = 4.2;
export const R_OUT = 27;
// The ground's marks: seconds since the last activity, the distance they stand at, their words.
export const RINGS = [
  { quiet: 600, r: 9, label: '10 min ago' },
  { quiet: 3600, r: 16, label: '1 hour ago' },
  { quiet: 86400, r: 22, label: '1 day ago' },
];
const SCALE = [{ quiet: 30, r: R_NEAR }, ...RINGS, { quiet: 604800, r: 25 }];
const GATE = (56 * Math.PI) / 180; // the open stretch facing the owner
const CAP = 256;

const WAITING = new Set(['waiting', 'blocked']);
export const kindOf = (state) => (gone(state) ? 3 : state === 'working' ? 1 : WAITING.has(state) ? 2 : state === 'quiet' ? 4 : 0);
const COLORS = [
  [0.55, 0.68, 0.82], // idle
  [0.18, 0.95, 0.84], // working
  [1.0, 0.66, 0.22], // waiting
  [0.25, 0.29, 0.35], // gone
  [0.36, 0.62, 0.66], // quiet
];

// Between two marks the distance grows with the logarithm of the time, so minutes stay apart as days do.
export function radiusOf(row, clock) {
  if (gone(row.state)) return R_OUT;
  const quiet = row.state === 'working' ? 0 : clock - row.since;
  if (!(quiet > SCALE[0].quiet)) return R_NEAR;
  const k = SCALE.findIndex((mark) => quiet <= mark.quiet);
  if (k === -1) return SCALE.at(-1).r;
  const [a, b] = [SCALE[k - 1], SCALE[k]];
  return a.r + ((b.r - a.r) * Math.log(quiet / a.quiet)) / Math.log(b.quiet / a.quiet);
}

// How long a chat has sat quiet, 0 to 1: 0 within the last ten minutes, 1 at a day or more (log scale), so old
// sessions fade toward the gone grey while working and fresh ones stay bright. Working and gone chats never fade.
const FRESH = 600;
const OLD = 86400;
export function staleOf(row, clock) {
  if (row.state === 'working' || gone(row.state)) return 0;
  const quiet = clock - row.since;
  if (!(quiet > FRESH)) return 0;
  return Math.min(1, Math.log(quiet / FRESH) / Math.log(OLD / FRESH));
}

export function heightOf(row) {
  if (row.state === 'killed') return 0.22;
  const full = row.work == null ? 1.7 : 1 + 3.4 * Math.min(1, Math.max(0, Math.log(row.work / 3e4) / Math.log(1e3)));
  return gone(row.state) ? full * 0.4 : full;
}

// Every chat's place: {id -> {a, r, machine}} and each machine's stretch {name, a0, a1, rows}.
// The machine whose transcripts can be read (this one) stands first, to the owner's left.
export function arrange(rows, clock) {
  const by = new Map();
  for (const row of rows) {
    if (!by.has(row.machine)) by.set(row.machine, []);
    by.get(row.machine).push(row);
  }
  const local = (list) => (list.some((r) => r.work != null) ? 0 : 1);
  const machines = [...by.entries()].sort((a, b) => local(a[1]) - local(b[1]) || a[0].localeCompare(b[0]));
  const live = (list) => list.filter((r) => !gone(r.state));
  const span = Math.PI * 2 - GATE;
  const pad = machines.length > 1 ? 0.12 : 0;
  const weights = machines.map(([, list]) => live(list).length + 2);
  const total = weights.reduce((a, b) => a + b, 0);
  const places = new Map();
  const stretches = [];
  let a = Math.PI / 2 + GATE / 2;
  machines.forEach(([name, list], i) => {
    const width = (span * weights[i]) / total;
    const a0 = a + pad / 2;
    const a1 = a + width - pad / 2;
    a += width;
    // A chat keeps its bearing (by name) while its distance follows its last activity.
    const spread = (items) => {
      items.sort((x, y) => x.name.localeCompare(y.name));
      items.forEach((row, k) => places.set(row.id, { a: a0 + ((a1 - a0) * (k + 0.5)) / items.length, r: radiusOf(row, clock), machine: name }));
    };
    spread(live(list));
    spread(list.filter((r) => gone(r.state)));
    stretches.push({ name, a0, a1, rows: list });
  });
  return { places, stretches };
}

const TOWER_VERT = /* glsl */ `
attribute vec3 aCol; attribute vec4 aA; attribute vec4 aB;
varying vec3 vCol; varying vec4 vA; varying vec4 vB; varying vec2 vUv; varying float vTop; varying float vY;
void main() {
  vUv = uv; vY = position.y; vTop = step(0.5, normal.y); vCol = aCol; vA = aA; vB = aB;
  gl_Position = projectionMatrix * modelViewMatrix * instanceMatrix * vec4(position, 1.0);
}`;

const TOWER_FRAG = /* glsl */ `
uniform float uTime;
varying vec3 vCol; varying vec4 vA; varying vec4 vB; varying vec2 vUv; varying float vTop; varying float vY;
float hash(vec2 p) { return fract(sin(dot(p, vec2(127.1, 311.7))) * 43758.5453); }
void main() {
  float height = vA.x, lit = vA.y, phase = vA.z, kind = vA.w;
  float hollow = vB.x, pointed = vB.y;
  float flash = vB.z < 0.0 ? 0.0 : exp(-max(uTime - vB.z, 0.0) * 1.3);
  vec3 col = vec3(0.018, 0.035, 0.055);
  if (vTop > 0.5) {
    col = vCol * (kind > 2.5 ? 0.25 : kind < 0.5 ? 0.4 : 0.8);
  } else {
    float face = fract(vUv.x * 6.0);
    float edge = smoothstep(0.07, 0.0, min(face, 1.0 - face));
    vec2 g = vec2(vUv.x * 18.0, vY * height * 4.0);
    vec2 cell = floor(g), f = fract(g);
    float win = step(0.2, f.x) * step(f.x, 0.8) * step(0.22, f.y) * step(f.y, 0.7);
    float rnd = hash(cell + phase * 31.0);
    float on = step(1.0 - lit, rnd);
    float tw = 0.75 + 0.25 * sin(uTime * (1.0 + rnd * 3.0) + rnd * 40.0);
    float working = step(0.5, kind) * step(kind, 1.5);
    float streak = working * pow(max(0.0, sin(vY * height * 1.4 - uTime * 2.2 + phase * 6.28)), 8.0);
    float hatch = step(0.5, fract((vUv.x * 18.0 + vY * height * 4.0) * 0.5)) * 0.16;
    col += mix(vCol * win * on * tw * 0.85, vCol * hatch, hollow);
    col += vCol * streak * 0.35;
    col += vCol * edge * (0.22 + 0.6 * pointed);
    col += vCol * smoothstep(0.93, 1.0, vY) * 0.45;
    col *= 0.5 + 0.5 * smoothstep(0.0, 0.3, vY * height);
  }
  col += (vCol * 1.5 + 0.3) * flash + vec3(0.5, 0.8, 1.0) * pointed * 0.07;
  gl_FragColor = vec4(col, 1.0);
}`;

const BEACON_VERT = /* glsl */ `
attribute vec3 aCol; attribute vec3 aP;      // size, kind, phase
uniform float uTime, uPx;
varying vec3 vCol;
void main() {
  float kind = aP.y;
  float pulse = kind < 0.5 || kind > 3.5 ? 0.62 : kind < 1.5 ? 0.8 + 0.2 * sin(uTime * 6.0 + aP.z * 6.28) : 0.55 + 0.45 * sin(uTime * 2.4 + aP.z);
  vCol = aCol * pulse;
  vec4 mv = modelViewMatrix * vec4(position, 1.0);
  gl_Position = projectionMatrix * mv;
  gl_PointSize = aP.x * pulse * uPx * (30.0 / -mv.z);
}`;

const BEACON_FRAG = /* glsl */ `
varying vec3 vCol;
void main() {
  float d = length(gl_PointCoord - 0.5) * 2.0;
  float a = pow(max(0.0, 1.0 - d), 2.4);
  gl_FragColor = vec4(vCol * a, a);
}`;

const RING_VERT = /* glsl */ `
attribute vec2 aRing;                        // watched, pointed
varying vec2 vRing; varying float vAng;
void main() {
  vRing = aRing; vAng = atan(position.y, position.x);
  gl_Position = projectionMatrix * modelViewMatrix * instanceMatrix * vec4(position, 1.0);
}`;

const RING_FRAG = /* glsl */ `
uniform float uTime;
varying vec2 vRing; varying float vAng;
void main() {
  float dash = step(0.5, fract(vAng * 1.9099 + uTime * 0.25));     // twelve dashes, turning
  vec3 col = vec3(1.0, 0.66, 0.22) * vRing.x * dash * (0.7 + 0.3 * sin(uTime * 3.0)) + vec3(0.85, 0.95, 1.0) * vRing.y;
  float a = max(vRing.x * dash, vRing.y);
  if (a < 0.01) discard;
  gl_FragColor = vec4(col * a, a);
}`;

const age = (seconds) => (seconds < 90 ? `${Math.max(0, Math.round(seconds))}s` : seconds < 5400 ? `${Math.round(seconds / 60)}m` : seconds < 172800 ? `${Math.round(seconds / 3600)}h` : `${Math.round(seconds / 86400)}d`);

export class Towers {
  constructor(tagRoot) {
    this.root = tagRoot;
    this.group = new THREE.Group();
    this.kx = 1;
    this.items = new Map(); // id -> {row, slot, pos, to, h, hTo, el, ...}
    this.stretches = [];
    this.bastions = new Map();
    this.uniforms = { uTime: { value: 0 }, uPx: { value: 1 } };

    const geo = new THREE.CylinderGeometry(0.46, 0.54, 1, 6, 1, false);
    geo.translate(0, 0.5, 0);
    this.aCol = new THREE.InstancedBufferAttribute(new Float32Array(CAP * 3), 3);
    this.aA = new THREE.InstancedBufferAttribute(new Float32Array(CAP * 4), 4);
    this.aB = new THREE.InstancedBufferAttribute(new Float32Array(CAP * 4), 4);
    geo.setAttribute('aCol', this.aCol);
    geo.setAttribute('aA', this.aA);
    geo.setAttribute('aB', this.aB);
    this.mesh = new THREE.InstancedMesh(geo, new THREE.ShaderMaterial({ uniforms: this.uniforms, vertexShader: TOWER_VERT, fragmentShader: TOWER_FRAG }), CAP);
    this.mesh.count = 0;
    this.mesh.frustumCulled = false;
    this.group.add(this.mesh);

    const ring = new THREE.RingGeometry(0.9, 1.0, 64);
    this.aRing = new THREE.InstancedBufferAttribute(new Float32Array(CAP * 2), 2);
    ring.setAttribute('aRing', this.aRing);
    this.rings = new THREE.InstancedMesh(ring, new THREE.ShaderMaterial({ uniforms: this.uniforms, vertexShader: RING_VERT, fragmentShader: RING_FRAG, transparent: true, depthWrite: false, blending: THREE.AdditiveBlending, side: THREE.DoubleSide }), CAP);
    this.rings.count = 0;
    this.rings.frustumCulled = false;
    this.group.add(this.rings);

    const bg = new THREE.BufferGeometry();
    this.bPos = new THREE.BufferAttribute(new Float32Array(CAP * 3), 3);
    this.bCol = new THREE.BufferAttribute(new Float32Array(CAP * 3), 3);
    this.bP = new THREE.BufferAttribute(new Float32Array(CAP * 3), 3);
    bg.setAttribute('position', this.bPos);
    bg.setAttribute('aCol', this.bCol);
    bg.setAttribute('aP', this.bP);
    this.beacons = new THREE.Points(bg, new THREE.ShaderMaterial({ uniforms: this.uniforms, vertexShader: BEACON_VERT, fragmentShader: BEACON_FRAG, transparent: true, depthWrite: false, blending: THREE.AdditiveBlending }));
    this.beacons.frustumCulled = false;
    this.group.add(this.beacons);
    this.order = [];
    this.m = new THREE.Matrix4();
    this.v = new THREE.Vector3();
    this.flat = new THREE.Quaternion().setFromEuler(new THREE.Euler(-Math.PI / 2, 0, 0));
    this.upright = new THREE.Quaternion();
    this.wide = new THREE.Vector3(1.15, 1.15, 1);
    this.unlisted = [];
    this.placed = 0;
    this.reach = RINGS[1].r; // how far out the farthest living chat stands: what the camera must hold
    this.marks = RINGS.map((ring) => {
      const el = document.createElement('div');
      el.className = 'mark';
      el.textContent = ring.label;
      tagRoot.append(el);
      return el;
    });
  }

  spot(place) {
    return new THREE.Vector3(Math.cos(place.a) * place.r * this.kx, 0, Math.sin(place.a) * place.r);
  }

  // The fleet as the state holds it now.
  sync(state, now, clock) {
    const rows = [...state.rows.values()].slice(0, CAP);
    const { places, stretches } = arrange(rows, clock);
    this.stretches = stretches;
    const seen = new Set();
    for (const row of rows) {
      seen.add(row.id);
      let it = this.items.get(row.id);
      const place = places.get(row.id);
      const to = this.spot(place);
      if (!it) {
        const el = document.createElement('div');
        el.className = 'tag';
        el.append(document.createElement('i'), document.createElement('b'), document.createElement('span'), document.createElement('em'));
        this.root.append(el);
        it = { pos: to.clone().multiplyScalar(1.25), h: 0.01, el, flash: -1, phase: Math.random(), side: 0, shown: false, w: 0 };
        this.items.set(row.id, it);
      }
      Object.assign(it, { row, place, to, hTo: heightOf(row), kind: kindOf(row.state), pointed: state.point === row.id, watched: state.watches.has(row.id), unheard: state.unheard.get(row.id) ?? 0 });
      it.el.className = `tag k${it.kind}${it.pointed ? ' pointed' : ''}${it.watched ? ' watched' : ''}`;
      it.el.children[1].textContent = row.name;
      it.el.children[3].textContent = it.unheard ? String(it.unheard) : '';
      it.w = 0;
    }
    for (const [id, it] of this.items) {
      if (seen.has(id)) continue;
      it.el.remove();
      this.items.delete(id);
    }
    this.order = [...this.items.keys()];
    this.mesh.count = this.order.length;
    this.rings.count = this.order.length;
    this.beacons.geometry.setDrawRange(0, this.order.length);

    const names = new Set(stretches.map((s) => s.name));
    for (const [name, el] of this.bastions) {
      if (!names.has(name)) {
        el.remove();
        this.bastions.delete(name);
      }
    }
    for (const s of stretches) {
      let el = this.bastions.get(s.name);
      if (!el) {
        el = document.createElement('div');
        el.className = 'bastion';
        el.append(document.createElement('b'), document.createElement('span'), document.createElement('em'));
        this.root.append(el);
        this.bastions.set(s.name, el);
      }
      const alive = s.rows.filter((r) => !gone(r.state));
      const busy = alive.filter((r) => r.state === 'working').length;
      const waits = alive.filter((r) => WAITING.has(r.state)).length;
      el.className = 'bastion';
      el.children[0].textContent = s.name;
      el.children[1].textContent = `${alive.length} chats · ${busy} working${waits ? ` · ${waits} waiting on you` : ''}`;
      const fault = state.failures.get(s.name);
      el.children[2].textContent = fault ? `could not be listed: ${fault}` : '';
    }
    this.unlisted = [];
    for (const [machine, fault] of state.failures) {
      if (names.has(machine)) continue; // a machine with no rows at all still shows its fault
      this.unlisted.push(machine);
      let el = this.bastions.get(machine);
      if (!el) {
        el = document.createElement('div');
        el.className = 'bastion lost';
        el.append(document.createElement('b'), document.createElement('span'), document.createElement('em'));
        this.root.append(el);
        this.bastions.set(machine, el);
      }
      el.className = 'bastion lost';
      el.children[0].textContent = machine;
      el.children[1].textContent = '';
      el.children[2].textContent = `could not be listed: ${fault}`;
    }
    this.now = now;
    this.placed = 0;
  }

  // The wall is an ellipse `kx` times as wide as it is deep.
  stretch(kx) {
    this.kx = kx;
    for (const it of this.items.values()) it.to = this.spot(it.place);
  }

  idAt(index) {
    return this.order[index] ?? null;
  }

  top(id) {
    const it = this.items.get(id);
    return it ? new THREE.Vector3(it.pos.x, it.h + 0.3, it.pos.z) : null;
  }

  flash(id, time) {
    const it = this.items.get(id);
    if (it) it.flash = time;
  }

  // `view`: {w, h, project(vec3) -> {x, y, back}}; `clock` the wall clock in seconds; `hover` a chat id.
  update(time, dt, px, view, clock, hover) {
    this.uniforms.uTime.value = time;
    this.uniforms.uPx.value = px;
    const ease = 1 - Math.exp(-dt * 5);
    this.order.forEach((id, i) => {
      const it = this.items.get(id);
      it.pos.lerp(it.to, ease);
      it.h += (it.hTo - it.h) * ease;
      const w = it.kind === 3 ? 0.8 : 1;
      this.m.compose(it.pos, this.upright, this.v.set(w, it.h, w));
      this.mesh.setMatrixAt(i, this.m);
      this.m.compose(this.v.set(it.pos.x, 0.03, it.pos.z), this.flat, this.wide);
      this.rings.setMatrixAt(i, this.m);
      it.stale = staleOf(it.row, clock);
      const fade = it.stale * 0.75;
      const c = COLORS[it.kind].map((v, k) => v + (COLORS[3][k] - v) * fade);
      this.aCol.setXYZ(i, c[0], c[1], c[2]);
      this.aA.setXYZW(i, it.h, [0.1, 0.5, 0.22, 0, 0.16][it.kind] * (1 - fade), it.phase, it.kind);
      this.aB.setXYZW(i, it.row.work == null && it.kind !== 3 ? 1 : 0, it.pointed || hover === id ? 1 : 0, it.flash, 0);
      this.aRing.setXY(i, it.watched ? 1 : 0, it.pointed ? 1 : 0);
      this.bPos.setXYZ(i, it.pos.x, it.h + 0.28, it.pos.z);
      this.bCol.setXYZ(i, c[0], c[1], c[2]);
      this.bP.setXYZ(i, it.kind === 3 ? 0 : [3, 7, 8, 0, 5][it.kind], it.kind, it.phase);
    });
    for (const attr of [this.mesh.instanceMatrix, this.rings.instanceMatrix, this.aCol, this.aA, this.aB, this.aRing, this.bPos, this.bCol, this.bP]) attr.needsUpdate = true;
    this.mesh.boundingSphere = null; // the hit-test sphere: cached from a frame with no towers it would never be hit
    this.tags(view, clock, hover, time);
  }

  tags(view, clock, hover, time) {
    const replace = time - this.placed > 0.5;
    const boxes = [];
    // Time moves a quiet chat outward though nothing happens to it.
    if (replace) {
      for (const it of this.items.values()) {
        it.place.r = radiusOf(it.row, clock);
        it.to = this.spot(it.place);
      }
      this.reach = Math.max(RINGS[1].r, ...[...this.items.values()].filter((it) => it.kind !== 3).map((it) => it.place.r));
    }
    RINGS.forEach((ring, i) => {
      const at = view.project(this.v.set(0, 0, ring.r));
      this.marks[i].style.transform = `translate(${at.x.toFixed(1)}px, ${at.y.toFixed(1)}px) translate(-50%, -50%)`;
    });
    // Machine names stand outside the wall, pushed away from the Keep by their own size and kept
    // inside the free part of the screen; chat names then keep clear of them.
    const free = view.free();
    const keep = view.project(this.v.set(0, 0, 0));
    for (const s of this.stretches) {
      const el = this.bastions.get(s.name);
      const mid = (s.a0 + s.a1) / 2;
      const at = view.project(this.v.set(Math.cos(mid) * (this.reach + 3) * this.kx, 0, Math.sin(mid) * (this.reach + 3)));
      if (replace || !el.box) el.box = { w: el.offsetWidth || 240, h: el.offsetHeight || 40 };
      const { w, h } = el.box;
      const far = Math.hypot(at.x - keep.x, at.y - keep.y) || 1;
      const x = Math.min(Math.max(at.x + ((at.x - keep.x) / far) * (w / 2), free.x + w / 2 + 10), free.x + free.w - w / 2 - 10);
      const y = Math.min(Math.max(at.y + ((at.y - keep.y) / far) * (h / 2), free.y + h / 2 + 6), free.y + free.h - h / 2 - 6);
      el.style.transform = `translate(${x.toFixed(1)}px, ${y.toFixed(1)}px) translate(-50%, -50%)`;
      boxes.push([x - w / 2 - 4, y - h / 2 - 4, x + w / 2 + 4, y + h / 2 + 4]);
    }
    const list = replace ? [...this.items.entries()].sort((a, b) => this.rank(a[1], hover === a[0]) - this.rank(b[1], hover === b[0])) : [...this.items.entries()];
    for (const [id, it] of list) {
      const topAt = view.project(this.v.set(it.pos.x, it.h + 0.75, it.pos.z));
      const footAt = view.project(this.v.set(it.pos.x, 0, it.pos.z));
      it.screen = topAt;
      if (replace) {
        const ago = it.row.since == null ? '' : age(clock - it.row.since);
        it.el.children[2].textContent = it.kind === 0 ? ago : it.kind === 3 ? it.row.state : `${it.row.state} ${ago}`.trim();
        if (!it.w) it.w = it.el.offsetWidth || 60;
        const w = it.w;
        const fits = (x, y) => {
          const box = [x - w / 2 - 3, y - 2, x + w / 2 + 3, y + 20];
          if (boxes.some((b) => box[0] < b[2] && box[2] > b[0] && box[1] < b[3] && box[3] > b[1])) return false;
          boxes.push(box);
          return true;
        };
        const forced = it.pointed || hover === id;
        if (it.kind === 3 && !forced) it.side = -1;
        else if (fits(topAt.x, topAt.y - 20)) it.side = 0;
        else if (fits(footAt.x, footAt.y + 6)) it.side = 1;
        else it.side = forced ? 0 : -1;
      }
      const at = it.side === 1 ? { x: footAt.x, y: footAt.y + 6 } : { x: topAt.x, y: topAt.y - 20 };
      it.el.style.transform = `translate(${at.x.toFixed(1)}px, ${at.y.toFixed(1)}px) translateX(-50%)`;
      it.el.classList.toggle('off', it.side === -1);
      it.el.style.setProperty('--stale', (it.stale ?? 0).toFixed(2));
    }
    if (replace) this.placed = time;
    this.unlisted.forEach((machine, i) => {
      const at = view.project(this.v.set((i - (this.unlisted.length - 1) / 2) * 9, 0, -(this.reach + 5)));
      this.bastions.get(machine).style.transform = `translate(${at.x.toFixed(1)}px, ${at.y.toFixed(1)}px) translate(-50%, -50%)`;
    });
  }

  rank(it, hovered) {
    if (it.pointed || hovered) return 0;
    return [4, 2, 1, 9, 3][it.kind] - (it.watched ? 1 : 0) - (it.unheard ? 1 : 0) + (it.stale ?? 0); // the freshest names first
  }
}

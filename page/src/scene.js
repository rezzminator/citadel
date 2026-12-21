// The living view: the ground, the Keep, the fleet's towers and the deeds between them,
// drawn every frame from the store's state and the two voices' signal.
//
// What the ground says: teal rings leaving the Keep = how loud the voice was over the last 8 s;
// amber rings coming in through the gate = how loud the owner was; the arc around the Keep =
// how full the voice's memory is, its notch the point where the oldest turns start to drop.

import * as THREE from 'three';
import { EffectComposer } from 'three/addons/postprocessing/EffectComposer.js';
import { RenderPass } from 'three/addons/postprocessing/RenderPass.js';
import { UnrealBloomPass } from 'three/addons/postprocessing/UnrealBloomPass.js';
import { OutputPass } from 'three/addons/postprocessing/OutputPass.js';
import { Keep, KEEP_HEIGHT } from './keep.js';
import { Towers, R_OUT, RINGS } from './towers.js';
import { Beams } from './beams.js';
import { context } from './store.js';

const HIST = 256; // loudness samples kept
const HIST_HZ = 32;

const GROUND_FRAG = /* glsl */ `
uniform float uTime, uKx, uWindow, uSweep, uSweepA, uPulse, uPulseA, uAlive;
uniform vec3 uPulseCol;
uniform sampler2D uHist;          // x = age; R the owner's loudness, G the voice's
varying vec3 vP;
const float TAU = 6.2831853;
float line(float v, float w) { return 1.0 - min(abs(fract(v - 0.5) - 0.5) / (fwidth(v) * w), 1.0); }
void main() {
  vec2 q = vec2(vP.x / uKx, vP.z);
  float r = length(q);
  float ang = atan(q.y, q.x);
  float fog = exp(-r * 0.06);
  vec3 col = vec3(0.010, 0.019, 0.032) * (0.4 + fog);
  vec3 teal = vec3(0.18, 0.95, 0.84), amber = vec3(1.0, 0.66, 0.22);
  col += vec3(0.25, 0.45, 0.6) * line(r * 0.5, 1.2) * 0.10 * fog * step(2.9, r);
  col += vec3(0.25, 0.45, 0.6) * line(ang / TAU * 24.0, 1.2) * 0.05 * fog * step(3.2, r);
  col += vec3(0.3, 0.6, 0.75) * (${RINGS.map((ring) => `exp(-abs(r - ${ring.r.toFixed(1)}) * 5.0) * 0.11`).join(' + ')} + exp(-abs(r - ${R_OUT.toFixed(1)}) * 5.0) * 0.04);

  float ageV = (r - 2.9) / 2.4;                                  // the voice's loudness, travelling out
  if (ageV > 0.0 && ageV < 8.0) col += teal * texture2D(uHist, vec2(ageV / 8.0, 0.5)).g * (1.0 - ageV / 8.0) * 0.55;
  float gate = exp(-pow((ang - TAU * 0.25) * 2.4, 2.0));          // the owner's, coming in through the gate
  float ageU = (22.0 - r) / 3.2;
  if (ageU > 0.0 && ageU < 8.0 && r > 2.9) col += amber * texture2D(uHist, vec2(ageU / 8.0, 0.5)).r * gate * (0.35 + 0.65 * ageU / 6.0) * 0.6;

  float f = fract((ang - TAU * 0.25) / TAU);                      // memory: an arc that fills from the gate
  float band = smoothstep(2.42, 2.5, r) * smoothstep(2.82, 2.74, r);
  col += band * (f < uWindow ? mix(teal, amber, smoothstep(0.6, 0.8, uWindow)) * 0.9 : vec3(0.2, 0.32, 0.4) * 0.35);
  col += vec3(1.0) * smoothstep(2.3, 2.4, r) * smoothstep(2.95, 2.85, r) * step(abs(f - 0.8), 0.004);

  float trail = exp(-mod(uSweep - ang, TAU) * 2.6) * uSweepA * step(2.9, r) * fog;   // the fleet being listed
  col += teal * trail * 0.5;
  col += uPulseCol * exp(-abs(r - uPulse) * 2.2) * uPulseA;
  col *= 0.75 + 0.25 * uAlive;
  gl_FragColor = vec4(col, 1.0);
}`;

export class Scene {
  constructor(canvas, tagRoot, { onHover, onPick, calm }) {
    this.canvas = canvas;
    this.onHover = onHover;
    this.onPick = onPick;
    this.calm = calm;
    this.renderer = new THREE.WebGLRenderer({ canvas, antialias: false, powerPreference: 'high-performance' });
    this.renderer.setClearColor(0x04070c);
    this.scene = new THREE.Scene();
    this.camera = new THREE.PerspectiveCamera(30, 1, 0.5, 400);
    this.target = new THREE.Vector3(0, 2.2, 0);
    this.ratio = Math.min(window.devicePixelRatio || 1, 2);
    this.quality = 2; // 2 full, 1 lower resolution, 0 lowest and no glow

    this.histBytes = new Uint8Array(HIST * 2);
    this.hist = new THREE.DataTexture(this.histBytes, HIST, 1, THREE.RGFormat, THREE.UnsignedByteType);
    this.hist.magFilter = THREE.LinearFilter;
    this.hist.minFilter = THREE.LinearFilter;
    this.histDue = 0;
    this.ground = {
      uTime: { value: 0 }, uKx: { value: 1 }, uWindow: { value: 0 }, uSweep: { value: 0 }, uSweepA: { value: 0 },
      uPulse: { value: 0 }, uPulseA: { value: 0 }, uPulseCol: { value: new THREE.Color(0x2ef2d6) }, uAlive: { value: 0 }, uHist: { value: this.hist },
    };
    const plane = new THREE.Mesh(
      new THREE.PlaneGeometry(400, 400),
      new THREE.ShaderMaterial({
        uniforms: this.ground,
        vertexShader: 'varying vec3 vP; void main(){ vec4 w = modelMatrix * vec4(position, 1.0); vP = w.xyz; gl_Position = projectionMatrix * viewMatrix * w; }',
        fragmentShader: GROUND_FRAG,
      }),
    );
    plane.rotation.x = -Math.PI / 2;
    this.scene.add(plane);

    const stars = new Float32Array(900 * 3);
    for (let i = 0; i < 900; i += 1) {
      const a = Math.random() * Math.PI * 2;
      const e = 0.03 + Math.random() * 0.9;
      stars.set([Math.cos(a) * Math.cos(e) * 220, Math.sin(e) * 220, Math.sin(a) * Math.cos(e) * 220], i * 3);
    }
    const sky = new THREE.BufferGeometry();
    sky.setAttribute('position', new THREE.BufferAttribute(stars, 3));
    this.scene.add(new THREE.Points(sky, new THREE.PointsMaterial({ color: 0x6d8aa8, size: 1.4, sizeAttenuation: false, transparent: true, opacity: 0.55 })));

    this.keep = new Keep();
    this.towers = new Towers(tagRoot);
    this.beams = new Beams(tagRoot, this.towers);
    this.scene.add(this.keep.group, this.towers.group, this.beams.group);

    const target = new THREE.WebGLRenderTarget(4, 4, { type: THREE.HalfFloatType, samples: 4 });
    this.composer = new EffectComposer(this.renderer, target);
    this.composer.addPass(new RenderPass(this.scene, this.camera));
    this.bloom = new UnrealBloomPass(new THREE.Vector2(4, 4), 0.55, 0.6, 0.22);
    this.composer.addPass(this.bloom);
    this.composer.addPass(new OutputPass());

    this.free = { x: 0, y: 0, w: 1, h: 1 };
    this.size = { w: 1, h: 1 };
    this.view = { project: (v) => this.project(v), free: () => this.free };
    this.pointer = { x: 0, y: 0, nx: 0, ny: 0, inside: false };
    this.sway = { x: 0, y: 0 };
    this.reach = RINGS[1].r; // eases after the towers' own, so the picture glides out and back
    this.hover = null;
    this.ray = new THREE.Raycaster();
    this.time = 0;
    this.clock = Date.now() / 1000;
    this.window = 0;
    this.sweep = null;
    this.pulse = null;
    this.frames = { n: 0, ms: 0 };
    this.tmp = new THREE.Vector3();

    canvas.addEventListener('pointermove', (e) => {
      this.pointer = { x: e.clientX, y: e.clientY, nx: (e.clientX / this.size.w) * 2 - 1, ny: (e.clientY / this.size.h) * 2 - 1, inside: true };
    });
    canvas.addEventListener('pointerleave', () => {
      this.pointer.inside = false;
    });
    canvas.addEventListener('click', () => this.onPick(this.hover));
  }

  // The screen: its size in CSS pixels and the part of it the view may fill.
  resize(w, h, free) {
    this.size = { w, h };
    this.free = free;
    this.renderer.setPixelRatio(this.ratio * [0.55, 0.75, 1][this.quality]);
    this.renderer.setSize(w, h, false);
    this.composer.setPixelRatio(this.renderer.getPixelRatio());
    this.composer.setSize(w, h);
    this.bloom.enabled = this.quality > 0;
    this.frame();
  }

  // Places the camera so every living chat and the Keep fit the free part of the screen.
  frame() {
    const { w, h } = this.size;
    const { free } = this;
    const aspect = free.w / free.h;
    this.kx = Math.min(2.3, Math.max(1, aspect / 1.75));
    this.towers.stretch(this.kx);
    this.ground.uKx.value = this.kx;
    this.pitch = Math.min(1.05, Math.max(0.55, 0.42 + 0.5 / aspect));
    this.camera.aspect = w / h;
    const cx = free.x + free.w / 2;
    let cy = free.y + free.h * 0.5;
    const marks = [new THREE.Vector3(0, KEEP_HEIGHT + 2.5, 0)];
    for (let a = 0; a < 12; a += 1) {
      const ang = (a / 12) * Math.PI * 2;
      const out = this.reach + (Math.sin(ang) > 0.6 ? 0.6 : 1.8); // the gate side carries no machine name
      marks.push(new THREE.Vector3(Math.cos(ang) * out * this.kx, 0, Math.sin(ang) * out));
      const mid = this.reach * 0.7;
      marks.push(new THREE.Vector3(Math.cos(ang) * mid * this.kx, 5, Math.sin(ang) * mid));
    }
    const fits = (d) => {
      this.aim(d, 0, 0);
      return marks.every((m) => {
        const p = this.project(m);
        return p.x > free.x + 110 && p.x < free.x + free.w - 110 && p.y > free.y + 30 && p.y < free.y + free.h - 24;
      });
    };
    // Fit, then slide the picture so what it holds sits in the middle of the free part, and fit again.
    for (let pass = 0; pass < 4; pass += 1) {
      this.camera.setViewOffset(w, h, w / 2 - cx, h / 2 - cy, w, h);
      let lo = 15;
      let hi = 400;
      for (let i = 0; i < 22; i += 1) {
        const mid = (lo + hi) / 2;
        if (fits(mid)) hi = mid;
        else lo = mid;
      }
      this.dist = hi;
      this.aim(this.dist, 0, 0);
      const ys = marks.map((m) => this.project(m).y);
      cy += free.y + 3 + free.h / 2 - (Math.min(...ys) + Math.max(...ys)) / 2;
    }
  }

  aim(dist, yaw, lift) {
    const p = this.pitch + lift;
    this.camera.position.set(Math.sin(yaw) * Math.cos(p) * dist, this.target.y + Math.sin(p) * dist, Math.cos(yaw) * Math.cos(p) * dist);
    this.camera.lookAt(this.target);
    this.camera.updateProjectionMatrix();
    this.camera.updateMatrixWorld();
  }

  project(v) {
    this.tmp.copy(v).project(this.camera);
    return { x: (this.tmp.x * 0.5 + 0.5) * this.size.w, y: (-this.tmp.y * 0.5 + 0.5) * this.size.h };
  }

  // Where a chat's tower stands across the screen, -1 left to 1 right: where its bell rings from.
  pan(chat) {
    const at = this.towers.items.get(chat)?.screen;
    return at ? Math.max(-1, Math.min(1, (at.x / this.size.w) * 2 - 1)) : 0;
  }

  // One event from the store. `live` false = history or a seek: state only, no motion.
  handle(ev, state, live) {
    switch (ev.kind) {
      case 'reset':
        this.beams.clear();
        this.sync(state);
        for (const [id, deed] of state.running) if (deed.chat) this.beams.start(id, deed, this.time, false);
        break;
      case 'fleet.snapshot':
      case 'fleet.change':
      case 'fleet.fault':
      case 'point':
      case 'watch':
        this.sync(state);
        break;
      case 'deed.start': {
        const id = `d:${ev.call}:${ev.deed}`;
        if (ev.chat) this.beams.start(id, state.byId.get(id), this.time, live);
        else if (ev.tool === 'fleet') this.sweep = { born: this.time };
        else this.pulse = { born: this.time, inward: ev.tool === 'recall', col: ev.tool === 'order' ? 0xffa838 : 0x2ef2d6 };
        break;
      }
      case 'deed.end': {
        const id = `d:${ev.call}:${ev.deed}`;
        this.beams.end(id, state.byId.get(id), this.time);
        if (!ev.ok && !state.byId.get(id).chat) this.pulse = { born: this.time, inward: false, col: 0xff4033 };
        this.sync(state);
        break;
      }
      case 'chat.answered':
        this.sync(state);
        if (live) this.beams.flare(ev.chat, this.time, ev.watched);
        break;
      case 'memory.anchor':
        if (live) this.keep.refold();
        break;
      default:
    }
    this.window = (state.usage?.window ?? 0) / (context(state) || Infinity);
    this.alive = state.call && state.call.end === null ? (state.call.session === 'ready' ? 1 : 0.45) : 0;
    this.busy = state.running.size > 0;
  }

  sync(state) {
    this.towers.sync(state, this.time, this.clock);
  }

  // One frame. `signal` the two voices' spectra and levels; `clock` the wall clock in seconds.
  draw(dt, signal, clock) {
    this.time += dt;
    this.clock = clock;
    const px = this.renderer.getPixelRatio() * (this.size.h / 1100);

    const far = this.towers.reach - this.reach;
    if (Math.abs(far) > 0.05) {
      this.reach += Math.abs(far) < 0.1 || this.calm ? far : far * Math.min(1, dt * 2);
      this.frame();
    }

    if (!this.calm) {
      this.sway.x += ((this.pointer.inside ? this.pointer.nx : 0) * 0.06 + Math.sin(this.time * 0.07) * 0.025 - this.sway.x) * Math.min(1, dt * 2);
      this.sway.y += ((this.pointer.inside ? this.pointer.ny : 0) * 0.02 - this.sway.y) * Math.min(1, dt * 2);
      this.aim(this.dist, this.sway.x, this.sway.y);
    }

    this.histDue += dt * HIST_HZ;
    while (this.histDue >= 1) {
      this.histDue -= 1;
      this.histBytes.copyWithin(2, 0, HIST * 2 - 2);
      this.histBytes[0] = Math.min(255, signal.userLevel * 300);
      this.histBytes[1] = Math.min(255, signal.voiceLevel * 300);
      this.hist.needsUpdate = true;
    }
    const g = this.ground;
    g.uTime.value = this.time;
    g.uWindow.value += (this.window - g.uWindow.value) * Math.min(1, dt * 3);
    g.uAlive.value = this.keep.alive;
    if (this.sweep) {
      const age = this.time - this.sweep.born;
      g.uSweep.value = Math.PI / 2 + age * 5.2;
      g.uSweepA.value = Math.max(0, 1 - age / 1.6);
      if (age > 1.6) this.sweep = null;
    }
    if (this.pulse) {
      const age = this.time - this.pulse.born;
      g.uPulse.value = this.pulse.inward ? 20 - age * 16 : 2.5 + age * 16;
      g.uPulseA.value = Math.max(0, 1 - age / 1.1) * 0.7;
      g.uPulseCol.value.set(this.pulse.col);
      if (age > 1.1) this.pulse = null;
    }

    if (this.pointer.inside) {
      this.ray.setFromCamera(new THREE.Vector2(this.pointer.nx, -this.pointer.ny), this.camera);
      const hit = this.ray.intersectObject(this.towers.mesh)[0];
      const id = hit ? this.towers.idAt(hit.instanceId) : null;
      if (id !== this.hover) {
        this.hover = id;
        this.canvas.style.cursor = id ? 'pointer' : '';
        this.onHover(id);
      }
    }

    this.keep.update(this.time, dt, signal, this.alive ?? 0, this.busy, this.camera, px);
    this.towers.update(this.time, dt, px, this.view, clock, this.hover);
    this.beams.update(this.time, px, this.view);
    this.composer.render(dt);

    // The slowest machine still gets a moving picture: resolution first, then the glow.
    this.frames.n += 1;
    this.frames.ms += Math.min(dt, 0.1) * 1000;
    if (this.frames.n === 90) {
      const ms = this.frames.ms / 90;
      this.frames = { n: 0, ms: 0 };
      this.cost = ms;
      if (ms > 26 && this.quality > 0) {
        this.quality -= 1;
        this.resize(this.size.w, this.size.h, this.free);
      }
    }
  }
}

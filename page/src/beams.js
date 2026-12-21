// Deeds made visible: a beam between the Keep and a chat's tower for as long as the deed runs,
// its light travelling the way the words travel (out for a send, in for a read), with the real
// words beside it; and a flare over a tower whose chat has just answered.

import * as THREE from 'three';
import { KEEP_HEIGHT } from './keep.js';

const INWARD = new Set(['chat_read', 'chat_status']);

const BEAM_VERT = 'varying vec2 vUv; void main(){ vUv = uv; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0); }';
const BEAM_FRAG = /* glsl */ `
uniform float uTime, uDir, uState, uFade, uBorn;
varying vec2 vUv;
void main() {
  float s = uDir > 0.0 ? vUv.x : 1.0 - vUv.x;                 // 0 where the words start, 1 where they land
  float reach = smoothstep(0.0, 0.35, uTime - uBorn);        // the beam grows out of its source
  float drawn = step(s, reach);
  float pulse = pow(0.5 + 0.5 * sin(s * 26.0 - uTime * 11.0), 6.0);
  float head = exp(-abs(s - fract((uTime - uBorn) * 0.9)) * 14.0);
  vec3 run = vec3(0.18, 0.95, 0.84);
  vec3 col = uState < 0.5 ? run : uState < 1.5 ? vec3(0.9, 1.0, 0.98) : vec3(1.0, 0.25, 0.2);
  float a = drawn * (0.25 + 0.5 * pulse + 1.4 * head) * uFade;
  if (uState > 0.5) a = uFade * (0.6 + 0.4 * pulse);
  gl_FragColor = vec4(col * a, a);
}`;

const FLARE_VERT = /* glsl */ `
attribute vec3 aSeed;
uniform float uAge, uPx;
varying float vA;
void main() {
  float t = uAge * (0.5 + aSeed.z * 0.7);
  vec3 p = position + vec3(cos(aSeed.x) * aSeed.y * t * 1.3, t * (2.4 + 3.0 * aSeed.z) - t * t * 0.9, sin(aSeed.x) * aSeed.y * t * 1.3);
  vA = max(0.0, 1.0 - uAge / 2.2);
  vec4 mv = modelViewMatrix * vec4(p, 1.0);
  gl_Position = projectionMatrix * mv;
  gl_PointSize = uPx * (2.0 + 5.0 * aSeed.z) * vA * (30.0 / -mv.z);
}`;
const FLARE_FRAG = /* glsl */ `
uniform vec3 uCol;
varying float vA;
void main() {
  float a = pow(max(0.0, 1.0 - length(gl_PointCoord - 0.5) * 2.0), 2.0) * vA;
  gl_FragColor = vec4(uCol * a, a);
}`;

const WORDS = { chat_read: 'reading', chat_send: 'sending to', chat_status: 'checking', chat_rename: 'renaming', note: 'noting on', watch: 'watching' };

const ORIGIN = new THREE.Vector3(0, 0, 0);

export class Beams {
  constructor(captionRoot, towers) {
    this.root = captionRoot;
    this.towers = towers;
    this.group = new THREE.Group();
    this.beams = new Map(); // deed line id -> beam
    this.flares = [];
    this.time = { value: 0 };
    this.px = { value: 1 };
  }

  // A deed on a chat started. `live` false = it was already running when the page looked.
  start(id, deed, time, live) {
    const to = this.towers.top(deed.chat);
    if (!to || this.beams.has(id)) return;
    const from = new THREE.Vector3(0, KEEP_HEIGHT * 0.86, 0);
    const apex = from.clone().lerp(to, 0.5);
    apex.y = Math.max(from.y, to.y) + 2.2 + from.distanceTo(to) * 0.12;
    const curve = new THREE.QuadraticBezierCurve3(from, apex, to);
    const uniforms = { uTime: this.time, uDir: { value: INWARD.has(deed.tool) ? -1 : 1 }, uState: { value: 0 }, uFade: { value: 1 }, uBorn: { value: live ? time : time - 9 } };
    const mesh = new THREE.Mesh(new THREE.TubeGeometry(curve, 48, 0.045, 6, false), new THREE.ShaderMaterial({ uniforms, vertexShader: BEAM_VERT, fragmentShader: BEAM_FRAG, transparent: true, depthWrite: false, blending: THREE.AdditiveBlending }));
    this.group.add(mesh);
    const el = document.createElement('div');
    el.className = 'caption';
    el.append(document.createElement('b'), document.createElement('span'));
    el.children[0].textContent = `${WORDS[deed.tool] ?? deed.tool} ${deed.chat.split(':').slice(1).join(':')}`;
    this.root.append(el);
    const beam = { mesh, uniforms, el, at: curve.getPoint(0.5), born: time, ended: null, text: '', shown: 0 };
    if (deed.tool === 'chat_send') beam.text = String(deed.args.prompt ?? '');
    else if (deed.tool === 'note') beam.text = String(deed.args.text ?? '');
    this.beams.set(id, beam);
  }

  // The deed ended: the beam shows how, carries the words that came back, then fades.
  end(id, deed, time) {
    const beam = this.beams.get(id);
    if (!beam) return;
    beam.uniforms.uState.value = deed.ok ? 1 : 2;
    beam.ended = time;
    beam.el.classList.add(deed.ok ? 'ok' : 'bad');
    if (!deed.ok) beam.text = deed.error ?? deed.result ?? '';
    else if (deed.tool === 'chat_read') beam.text = deed.result ?? '';
    if (deed.tool !== 'chat_send' && deed.tool !== 'note') beam.shown = 0;
    beam.typed = time;
  }

  // A chat answered: a flare over its tower.
  flare(chat, time, watched) {
    const at = this.towers.top(chat);
    if (!at) return;
    const n = watched ? 140 : 70;
    const pos = new Float32Array(n * 3);
    const seed = new Float32Array(n * 3);
    for (let i = 0; i < n; i += 1) {
      pos.set([at.x, at.y, at.z], i * 3);
      seed.set([Math.random() * 6.283, 0.3 + Math.random(), Math.random()], i * 3);
    }
    const geo = new THREE.BufferGeometry();
    geo.setAttribute('position', new THREE.BufferAttribute(pos, 3));
    geo.setAttribute('aSeed', new THREE.BufferAttribute(seed, 3));
    const uniforms = { uAge: { value: 0 }, uPx: this.px, uCol: { value: new THREE.Color(watched ? 0xffd9a0 : 0xb8fff4) } };
    const points = new THREE.Points(geo, new THREE.ShaderMaterial({ uniforms, vertexShader: FLARE_VERT, fragmentShader: FLARE_FRAG, transparent: true, depthWrite: false, blending: THREE.AdditiveBlending }));
    points.frustumCulled = false;
    this.group.add(points);
    this.flares.push({ points, uniforms, born: time });
    this.towers.flash(chat, time);
  }

  clear() {
    for (const id of [...this.beams.keys()]) this.drop(id);
    for (const f of this.flares) this.unmount(f.points);
    this.flares = [];
  }

  unmount(obj) {
    this.group.remove(obj);
    obj.geometry.dispose();
    obj.material.dispose();
  }

  drop(id) {
    const beam = this.beams.get(id);
    this.unmount(beam.mesh);
    beam.el.remove();
    this.beams.delete(id);
  }

  update(time, px, view) {
    this.time.value = time;
    this.px.value = px;
    for (const [id, beam] of this.beams) {
      const since = time - (beam.typed ?? beam.born);
      const want = Math.min(beam.text.length, Math.floor(since * 90), 150);
      if (want !== beam.shown) {
        beam.shown = want;
        beam.el.children[1].textContent = beam.text.slice(0, want) + (want < beam.text.length && want === 150 ? '…' : '');
      }
      const at = view.project(beam.at);
      // The caption grows away from the Keep, so it never covers the voice, and stays on the free part.
      const left = at.x < view.project(ORIGIN).x;
      const free = view.free();
      const w = beam.el.offsetWidth;
      const x = left ? Math.max(at.x - 10, free.x + w + 8) : Math.min(at.x + 10, free.x + free.w - w - 8);
      beam.el.style.transform = `translate(${x.toFixed(1)}px, ${at.y.toFixed(1)}px) translate(${left ? '-100%' : '0'}, -100%)`;
      if (beam.ended !== null) {
        const gone = time - beam.ended;
        beam.uniforms.uFade.value = Math.max(0, 1 - gone / 3.2);
        beam.el.style.opacity = String(Math.max(0, 1 - Math.max(0, gone - 2.2)));
        if (gone > 3.2) this.drop(id);
      }
    }
    this.flares = this.flares.filter((f) => {
      f.uniforms.uAge.value = time - f.born;
      if (time - f.born < 2.2) return true;
      this.unmount(f.points);
      return false;
    });
  }
}

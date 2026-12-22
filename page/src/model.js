// The architecture model: a star fort in black stone, lit like a photograph. It builds what layout.js placed, in
// screen pixels, onto the ground it looks down on, so every slab lies exactly under its names. Colour here is
// meaning only: teal the voice and work, amber him, gold a chat that waits on him. All else is graphite.

import * as THREE from 'three';
import { Line2 } from 'three/examples/jsm/lines/Line2.js';
import { LineGeometry } from 'three/examples/jsm/lines/LineGeometry.js';
import { LineMaterial } from 'three/examples/jsm/lines/LineMaterial.js';
import { metrics, onWall, rowsOf, SALIENTS, starOf } from './layout.js';

const ELEVATION = (46 * Math.PI) / 180;
const FOV = 24;
const HEARD = 128; // samples of the call kept, one a sixtieth of a second: what still runs out along the channels
const STEP = 11; // how much higher each rampart's ground stands than the one outside it
const RAD = Math.PI / 180;

export const COLORS = { teal: 0x35ebcf, amber: 0xffa347, gold: 0xf2b84b, quiet: 0x6e87a6, ivory: 0xedeef0, night: 0x08080a };

const matte = (color, roughness = 0.9, extra = {}) => new THREE.MeshStandardMaterial({ color, roughness, metalness: 0, ...extra });

// Stone grain: fine value noise, so a large plane reads as a material rather than as a fill.
function grain(seed, low) {
  const size = 512;
  const c = document.createElement('canvas');
  c.width = c.height = size;
  const g = c.getContext('2d');
  const data = g.createImageData(size, size);
  let s = seed;
  const rnd = () => ((s = (s * 16807) % 2147483647) - 1) / 2147483646;
  const coarse = Array.from({ length: 33 * 33 }, rnd);
  for (let y = 0; y < size; y += 1) {
    for (let x = 0; x < size; x += 1) {
      const gx = (x / size) * 32;
      const gy = (y / size) * 32;
      const i = Math.floor(gx);
      const j = Math.floor(gy);
      const fx = gx - i;
      const fy = gy - j;
      const at = (a, b) => coarse[(b % 32) * 33 + (a % 32)];
      const smooth = (at(i, j) * (1 - fx) + at(i + 1, j) * fx) * (1 - fy) + (at(i, j + 1) * (1 - fx) + at(i + 1, j + 1) * fx) * fy;
      const v = Math.round(255 * (low + (1 - low) * (0.55 * rnd() + 0.45 * smooth)));
      const o = (y * size + x) * 4;
      data.data[o] = data.data[o + 1] = data.data[o + 2] = v;
      data.data[o + 3] = 255;
    }
  }
  g.putImageData(data, 0, 0);
  const t = new THREE.CanvasTexture(c);
  t.wrapS = t.wrapT = THREE.RepeatWrapping;
  t.anisotropy = 4;
  return t;
}

// The soft dark a slab leaves on the floor where it meets it.
function contact() {
  const c = document.createElement('canvas');
  c.width = c.height = 128;
  const g = c.getContext('2d');
  g.filter = 'blur(11px)';
  g.fillStyle = '#000';
  g.fillRect(24, 24, 80, 80);
  return new THREE.CanvasTexture(c);
}

// Light lying on stone beside a seam: bright at the seam, gone a little way out.
function spillMap() {
  const c = document.createElement('canvas');
  c.width = 128;
  c.height = 64;
  const g = c.getContext('2d');
  const data = g.createImageData(128, 64);
  for (let y = 0; y < 64; y += 1) {
    for (let x = 0; x < 128; x += 1) {
      const u = x / 127;
      const v = (y - 31.5) / 31.5;
      const a = Math.exp(-u * 4.4) * (1 - u) * Math.exp(-v * v * 4) * (1 - v * v);
      const o = (y * 128 + x) * 4;
      data.data[o] = data.data[o + 1] = data.data[o + 2] = 255;
      data.data[o + 3] = Math.round(255 * a);
    }
  }
  g.putImageData(data, 0, 0);
  return new THREE.CanvasTexture(c);
}

// A round pool of light, for what the heart throws round itself.
function pool() {
  const c = document.createElement('canvas');
  c.width = c.height = 256;
  const g = c.getContext('2d');
  const r = g.createRadialGradient(128, 128, 4, 128, 128, 128);
  r.addColorStop(0, 'rgba(255,255,255,0.9)');
  r.addColorStop(0.42, 'rgba(255,255,255,0.34)');
  r.addColorStop(1, 'rgba(255,255,255,0)');
  g.fillStyle = r;
  g.fillRect(0, 0, 256, 256);
  return new THREE.CanvasTexture(c);
}

// A photographer's studio for the dark materials to reflect: one large softbox above and behind, a strip at the
// left, a faint warm card low at the right. Everything else is black.
function studio(renderer) {
  const room = new THREE.Scene();
  room.background = new THREE.Color(0x040404);
  const card = (w, h, color, power, x, y, z) => {
    const m = new THREE.Mesh(new THREE.PlaneGeometry(w, h), new THREE.MeshBasicMaterial({ color, side: THREE.DoubleSide }));
    m.material.color.multiplyScalar(power);
    m.position.set(x, y, z);
    m.lookAt(0, 0, 0);
    room.add(m);
  };
  card(9, 3.2, 0xeeeff1, 2.4, -2, 6.4, -7);
  card(2.2, 8, 0xe4e8ee, 2.2, -8, 3, 0);
  card(5, 1.4, 0xdfe2e8, 0.9, 8, 1.6, 3);
  card(6, 1.1, 0xd8dce4, 0.7, -2, 1.2, 9);
  card(8, 8, 0x9a9b9e, 0.3, 0, 10, 2);
  const pmrem = new THREE.PMREMGenerator(renderer);
  const map = pmrem.fromScene(room, 0.03).texture;
  pmrem.dispose();
  return map;
}

// A flat polygon given in world (x, z), raised from `y` to `y + h` with a fine bevel.
function prism(points, y, h, bevel = 1.4) {
  const shape = new THREE.Shape(points.map((p) => new THREE.Vector2(p.x, -p.z)));
  const g = new THREE.ExtrudeGeometry(shape, { depth: Math.max(0.1, h - bevel), bevelEnabled: true, bevelThickness: bevel, bevelSize: bevel, bevelOffset: -bevel, bevelSegments: 2 });
  g.rotateX(-Math.PI / 2);
  g.translate(0, y, 0);
  return g;
}

export class Model {
  constructor(canvas, { calm = false } = {}) {
    this.calm = calm;
    this.renderer = new THREE.WebGLRenderer({ canvas, antialias: true, powerPreference: 'high-performance' });
    const r = this.renderer;
    r.outputColorSpace = THREE.SRGBColorSpace;
    r.toneMapping = THREE.NeutralToneMapping;
    r.toneMappingExposure = 1;
    r.shadowMap.enabled = true;
    r.shadowMap.type = THREE.PCFShadowMap;
    r.shadowMap.autoUpdate = false;
    r.setClearColor(COLORS.night);
    this.scene = new THREE.Scene();
    this.scene.environment = studio(r);
    this.scene.environmentIntensity = 0.55;
    this.camera = new THREE.PerspectiveCamera(FOV, 1, 10, 30000);
    this.home = new THREE.PerspectiveCamera(FOV, 1, 10, 30000);
    this.ray = new THREE.Raycaster();
    const noise = grain(7, 0.62);
    this.noise = noise;
    this.shadowMap = contact();
    this.spill = spillMap();
    this.poolMap = pool();
    this.mat = {
      floor: matte(0x17181a, 0.92, { map: noise }),
      terrace: matte(0x1f2023, 0.76, { map: noise }),
      parapet: matte(0x36373b, 0.5),
      slab: new THREE.MeshPhysicalMaterial({ color: 0x141518, roughness: 0.34, metalness: 0.16, clearcoat: 0.6, clearcoatRoughness: 0.3, envMapIntensity: 0.9 }),
      // a narrow range of greys, the slit alone bright: tone mapping would crush the faces turned from the key to black
      heart: matte(0x1f2024, 0.74, { metalness: 0.12, envMapIntensity: 0.7, emissive: 0x121419, toneMapped: false }),
      plinth: matte(0x27282b, 0.4),
    };
    this.scene.add(new THREE.HemisphereLight(0xb4bac6, 0x0a0a0b, 0.5));
    // one raking key, from the far left: long shadows toward him, a bright edge on every face that meets it
    this.key = new THREE.SpotLight(0xf1f3f8, 8.5, 0, 0.6, 1, 0);
    this.key.castShadow = true;
    this.key.shadow.mapSize.set(4096, 4096);
    this.key.shadow.bias = -0.00012;
    this.key.shadow.normalBias = 1.1;
    this.key.shadow.radius = 4;
    this.scene.add(this.key, this.key.target);
    const fill = new THREE.DirectionalLight(0xaab4c6, 1.7); // a weak card from the front right
    fill.position.set(0.8, 0.45, 1);
    this.scene.add(fill);
    this.voice = new THREE.PointLight(COLORS.teal, 0, 1, 2);
    this.scene.add(this.voice);
    this.world = new THREE.Group();
    this.scene.add(this.world);
    this.messages = [];
    this.heard = new Uint8Array(HEARD * 4); // newest first: red the voice, green him
    this.heardMap = new THREE.DataTexture(this.heard, HEARD, 1, THREE.RGBAFormat);
    this.heardMap.magFilter = THREE.LinearFilter;
    this.heardMap.needsUpdate = true;
    this.levels = { voice: 0, user: 0 };
    this.eased = { voice: 0, user: 0 };
    this.open = { now: 0, goal: 0 }; // how far the heart's cut stands open, in its own radius
    this.owed = 0;
    this.time = 0;
    this.size = { w: 1, h: 1 };
    this.view = { k: 1, x: 0, y: 0 };
  }

  setSize(w, h, ratio) {
    this.size = { w, h };
    // a very wide screen gives up some sharpness rather than frames
    this.renderer.setPixelRatio(Math.min(ratio, Math.sqrt(1.05e7 / (w * h))));
    this.renderer.setSize(w, h, false);
    const d = h / 2 / Math.tan((FOV * Math.PI) / 360);
    for (const camera of [this.home, this.camera]) {
      camera.aspect = w / h;
      camera.position.set(0, d * Math.sin(ELEVATION), d * Math.cos(ELEVATION));
      camera.lookAt(0, 0, 0);
      camera.near = d / 10;
      camera.far = d * 6;
      camera.clearViewOffset();
      camera.updateProjectionMatrix();
      camera.updateMatrixWorld();
    }
    const reach = Math.max(w, h * 1.3);
    this.key.position.set(-reach * 0.95, reach * 0.62, -reach * 0.42);
    this.key.target.position.set(reach * 0.04, 0, reach * 0.04);
    this.key.target.updateMatrixWorld();
    const far = this.key.position.length();
    this.key.angle = Math.atan((reach * 0.86) / far);
    Object.assign(this.key.shadow.camera, { near: far * 0.3, far: far * 1.9 });
    this.key.shadow.camera.updateProjectionMatrix();
    this.setView(this.view);
  }

  /** The ground point seen at screen pixel (sx, sy), at height `lift`. */
  ground(sx, sy, lift = 0) {
    this.ray.setFromCamera(new THREE.Vector2((sx / this.size.w) * 2 - 1, 1 - (sy / this.size.h) * 2), this.home);
    const { origin, direction } = this.ray.ray;
    return origin.clone().addScaledVector(direction, (lift - origin.y) / direction.y);
  }

  screen(v) {
    const p = v.clone().project(this.home);
    return { x: ((p.x + 1) / 2) * this.size.w, y: ((1 - p.y) / 2) * this.size.h };
  }

  /** Pan and zoom: the picture moves as a plane, so names and slabs stay together. */
  setView(view) {
    this.view = view;
    const { w, h } = this.size;
    if (view.k === 1 && !view.x && !view.y) this.camera.clearViewOffset();
    else this.camera.setViewOffset(w, h, -view.x / view.k, -view.y / view.k, w / view.k, h / view.k);
    this.camera.updateProjectionMatrix();
  }

  add(geometry, material, { shadow = true, receive = true, order = 0, own = false } = {}) {
    const mesh = new THREE.Mesh(geometry, material);
    mesh.castShadow = shadow;
    mesh.receiveShadow = receive;
    mesh.renderOrder = order;
    mesh.userData.own = own;
    this.world.add(mesh);
    return mesh;
  }

  clear() {
    for (const child of [...this.world.children]) {
      this.world.remove(child);
      child.traverse((node) => {
        node.geometry?.dispose();
        if (node.userData.own) node.material?.dispose();
      });
    }
  }

  // A hairline of light along points in the world, `px` wide on screen.
  hairline(points, color, px, opacity, closed = true) {
    const loop = closed ? [...points, points[0]] : points;
    const geometry = new LineGeometry();
    geometry.setPositions(loop.flatMap((p) => [p.x, p.y, p.z]));
    const colored = typeof color === 'function';
    if (colored) geometry.setColors(loop.flatMap((p) => color(p).toArray()));
    const material = new LineMaterial({ color: colored ? 0xffffff : color, vertexColors: colored, linewidth: px, transparent: true, opacity, depthWrite: false });
    material.resolution.set(this.size.w, this.size.h);
    const line = new Line2(geometry, material);
    line.userData.own = true;
    this.world.add(line);
    return line;
  }

  build(layout, font, measure) {
    this.clear();
    this.measure = measure;
    this.layout = layout;
    this.font = font;
    this.floor();
    this.terraces(layout);
    this.slabs(layout, font);
    this.heart(layout);
    this.channels(layout);
    this.renderer.shadowMap.needsUpdate = true;
    // a line on its way outlives the rebuild (the chat it reaches often starts working, and the slabs move)
    this.messages = this.messages.filter((message) => {
      this.dropMessage(message);
      message.parts = this.trace(message.chat, message.out);
      return message.parts;
    });
  }

  floor() {
    const span = Math.max(this.size.w, this.size.h) * 8;
    this.noise.repeat.set(1 / 420, 1 / 420); // extruded faces carry world units as texture coordinates
    const g = new THREE.PlaneGeometry(span, span);
    const uv = g.attributes.uv;
    for (let i = 0; i < uv.count; i += 1) uv.setXY(i, uv.getX(i) * span, uv.getY(i) * span);
    g.rotateX(-Math.PI / 2);
    this.add(g, this.mat.floor, { shadow: false });
  }

  /** The height of the ground at screen point (x, y): it rises rampart by rampart toward the heart. */
  terraceAt(x, y) {
    let lift = 0;
    for (const t of this.decks) if (inside(t.screen, x, y)) lift = Math.max(lift, t.top);
    return lift;
  }

  // Each rampart is a low star-shaped deck, a time: a parapet runs its contour and a seam of light its edge.
  terraces({ frame, walls, places }) {
    const rings = [...walls].sort((a, b) => b.rho - a.rho);
    this.decks = [];
    const clearOf = places.map((q) => ({ x0: q.x - q.w / 2 - 9, x1: q.x + q.w / 2 + 9, y0: q.y - q.h / 2 - 9, y1: q.y + q.h / 2 + 9 }));
    const c = frame.heart;
    rings.forEach((wall, i) => {
      const top = STEP * (i + 1);
      const screen = starOf(frame, wall.rho);
      this.decks.push({ screen, top, rho: wall.rho });
      const points = screen.map((p) => this.ground(p.x, p.y, top));
      this.add(prism(points, top - STEP - 2, STEP + 2, 2.2), this.mat.terrace);
      // the parapet: long straight faces, broken only where a project's slab stands on the line
      const inner = starOf(frame, wall.rho - 0.015).map((p) => this.ground(p.x, p.y, top));
      for (let k = 0; k < screen.length; k += 1) {
        const n = (k + 1) % screen.length;
        const long = Math.hypot(screen[n].x - screen[k].x, screen[n].y - screen[k].y);
        for (const [from, end] of clear(screen[k], screen[n], clearOf)) {
          // no stubs: a rampart reads as long faces or not at all, save the face that carries its time in words
          const at = (t) => screen[k].x + (screen[n].x - screen[k].x) * t - c.x;
          const worded = screen[k].y > c.y && screen[n].y > c.y && at(from) * at(end) < 0;
          if ((end - from) * long < (worded ? 24 : 112)) continue;
          const mix = (ring, t) => ring[k].clone().lerp(ring[n], t);
          this.add(prism([mix(points, from), mix(points, end), mix(inner, end), mix(inner, from)], top, wall.outer ? 10 : 7, 1), this.mat.parapet);
        }
      }
      // the seam: bright where the heart's side and the key's side meet the edge, faint far from both
      const reach = frame.ax * wall.rho;
      const light = (p) => {
        const s = this.screen(p);
        const nearKey = THREE.MathUtils.clamp(0.5 - (s.x - c.x) / (2.2 * reach) - (s.y - c.y) / (3 * reach), 0, 1);
        return new THREE.Color(0x2a2b2f).lerp(new THREE.Color(wall.outer ? 0xd4d0ca : 0xc6c2bc), nearKey ** 1.6);
      };
      const dense = [];
      for (let k = 0; k < points.length; k += 1) {
        const a = points[k];
        const b = points[(k + 1) % points.length];
        for (let s = 0; s < 6; s += 1) dense.push(a.clone().lerp(b, s / 6).setY(top + 0.7));
      }
      this.hairline(dense, light, 1.25, 0.95);
    });
  }

  // A project is a bastion: one slab of dark glass, its far corners cut deep, its chats' lights along its edge.
  slabs({ places, frame }, font) {
    const m = metrics(font);
    this.ends = new Map(); // where a message to each chat lands
    this.lights = [];
    const c = frame.heart;
    for (const q of places) {
      const x0 = q.x - q.w / 2;
      const x1 = q.x + q.w / 2;
      const y0 = q.y - q.h / 2;
      const y1 = q.y + q.h / 2;
      // it stands on the highest ground under it, its foot sunk into the rest
      const base = Math.max(...[[q.x, q.y], [x0, y0], [x1, y0], [x0, y1], [x1, y1]].map(([x, y]) => this.terraceAt(x, y)));
      const top = base + 17;
      // a bastion points away from the heart: the side that faces out has its corners cut deep and a salient
      const up = q.y < c.y - c.r * 0.5;
      const down = q.y > c.y + c.r * 0.5;
      const left = !up && !down && q.x < c.x;
      const big = Math.min(font * 1.35, q.h * 0.3);
      const tip = 7;
      const small = 2;
      const tl = up || left ? big : small;
      const tr = up || (!down && !left) ? big : small;
      const br = down || (!up && !left) ? big : small;
      const bl = down || left ? big : small;
      const outline = [
        [x0 + tl, y0], ...(up ? [[q.x, y0 - tip]] : []), [x1 - tr, y0], [x1, y0 + tr], ...(!up && !down && !left ? [[x1 + tip, q.y]] : []),
        [x1, y1 - br], [x1 - br, y1], ...(down ? [[q.x, y1 + tip]] : []), [x0 + bl, y1], [x0, y1 - bl], ...(left ? [[x0 - tip, q.y]] : []), [x0, y0 + tl],
      ];
      const points = outline.map(([x, y]) => this.ground(x, y, top));
      this.add(prism(points, -2, top + 2, 1.8), this.mat.slab);
      const waits = q.chats.some((chat) => chat.kind === 2);
      const lifted = points.map((p) => p.clone().setY(top + 0.6));
      const lightAt = (p) => {
        const s = this.screen(p);
        const t = THREE.MathUtils.clamp(0.62 - (s.x - q.x) / q.w - (s.y - q.y) / q.h, 0, 1);
        return new THREE.Color(0x2c2d31).lerp(new THREE.Color(0xbdbab5), t);
      };
      this.hairline(lifted, lightAt, 1.1, 0.95);
      if (waits) this.hairline(lifted, COLORS.gold, 1.1, 0.34);
      // where it meets the floor
      const shade = this.quad(x0 - 14 + 8, y0 - 14 + 8, x1 + 14 + 10, y1 + 14 + 10, base + 0.4);
      this.add(shade, new THREE.MeshBasicMaterial({ map: this.shadowMap, transparent: true, depthWrite: false, opacity: 0.7 }), { shadow: false, receive: false, own: true });
      for (const spot of rowsOf(q, font)) this.light(spot, q, m, top, c);
    }
  }

  // A flat quad lying at height `lift` under a screen rectangle, its texture upright.
  quad(x0, y0, x1, y1, lift) {
    const p = [this.ground(x0, y0, lift), this.ground(x1, y0, lift), this.ground(x0, y1, lift), this.ground(x1, y1, lift)];
    const g = new THREE.BufferGeometry();
    g.setAttribute('position', new THREE.Float32BufferAttribute(p.flatMap((v) => [v.x, v.y, v.z]), 3));
    g.setAttribute('uv', new THREE.Float32BufferAttribute([0, 1, 1, 1, 0, 0, 1, 0], 2));
    g.setIndex([0, 2, 1, 2, 3, 1]);
    g.computeVertexNormals();
    return g;
  }

  // A chat's light: a seam at the slab's edge (a small square in a crowded slab) and what it throws on the stone.
  light({ chat, x, y, named, nameX, nameY = y }, q, m, top, heart) {
    const full = q.mode === 'full';
    const half = full ? m.row * 0.34 : Math.min(4, q.cell * 0.22);
    const wide = full ? 2.6 : half * 1.6;
    const color = { 1: COLORS.teal, 2: COLORS.gold, 4: COLORS.quiet, 3: 0x24272d }[chat.kind] ?? 0x4a525e;
    const lamp = this.add(this.quad(x - wide / 2, y - half, x + wide / 2, y + half, top + 0.9), new THREE.MeshBasicMaterial({ color, toneMapped: false }), { shadow: false, receive: false, order: 3, own: true });
    // a message runs the floor to the slab's side that faces the heart, steps up and stops beside the name, so
    // its line never strikes through one
    const long = named ? this.measure(chat.name, 'chat') : 0;
    const past = named && heart.x > nameX + long / 2;
    const side = past ? 1 : -1;
    const ex = past ? Math.min(q.x + q.w / 2 - 3, nameX + long + m.font * 0.6) : x;
    const ey = past ? nameY : y;
    this.ends.set(chat.id, {
      door: { x: q.x + side * (q.w / 2 + 18), y: ey },
      step: this.ground(q.x + side * (q.w / 2 - 1), ey, top + 3),
      at: this.ground(ex, ey, top + 3),
    });
    if (chat.kind !== 1 && chat.kind !== 2 && chat.kind !== 4) return;
    const reach = full ? Math.min(q.w - 8, m.font * 11) : half * 6;
    const spread = full ? m.row * 0.95 : half * 4;
    const strength = chat.kind === 2 ? 0.6 : chat.kind === 1 ? 0.5 : 0.22;
    const pool = this.add(
      this.quad(x, y - spread, x + reach, y + spread, top + 0.8),
      new THREE.MeshBasicMaterial({ map: this.spill, color, transparent: true, depthWrite: false, blending: THREE.AdditiveBlending, opacity: strength, toneMapped: false }),
      { shadow: false, receive: false, order: 2, own: true },
    );
    if (chat.kind === 1) this.lights.push({ lamp, pool, strength, phase: (this.lights.length * 2.39) % 6.28, color: new THREE.Color(color) });
  }

  // The heart: two faceted halves of polished black stone, and the light between them. The cut runs from its
  // foot up the face he sees and back over its top: that path is the voice's memory, lit as far as it is full.
  heart({ frame }) {
    const c = frame.heart;
    const base = this.terraceAt(c.x, c.y);
    const g = this.ground(c.x, c.y, base);
    const R = c.r * 1.05;
    const at = (x, y, z) => new THREE.Vector3(x * R, y * R, z * R);
    // half the plan, from the back of the cut round to its front: walls nearly upright, one hard bevel, and a calm
    // top that leans toward him
    const plan = [[0, -0.94], [0.7, -0.76], [1.1, -0.08], [0.8, 0.66], [0, 0.86]];
    const ring = (inset, high, lean) => plan.map(([x, z]) => at(x * inset, high - lean * z * inset, z * inset));
    const foot = ring(1, 0, 0);
    const shoulder = ring(0.96, 0.4, 0.05);
    const crown = ring(0.7, 0.66, 0.11);
    this.seams = [];
    this.halves = [1, -1].map((side) => {
      const flip = (p) => new THREE.Vector3(p.x * side, p.y, p.z);
      const tris = [];
      const tri = (a, b, d) => tris.push(...(side > 0 ? [a, b, d] : [a, d, b]).flatMap((p) => [flip(p).x, p.y, p.z]));
      const band = (low, high) => {
        for (let i = 0; i < low.length - 1; i += 1) {
          tri(low[i], high[i], high[i + 1]);
          tri(low[i], high[i + 1], low[i + 1]);
        }
      };
      band(foot, shoulder);
      band(shoulder, crown);
      for (let i = 1; i < crown.length - 1; i += 1) tri(crown[0], crown[i + 1], crown[i]);
      // the face in the cut
      const section = [foot[0], foot[foot.length - 1], shoulder[shoulder.length - 1], crown[crown.length - 1], crown[0], shoulder[0]];
      for (let i = 1; i < section.length - 1; i += 1) tri(section[0], section[i], section[i + 1]);
      const geometry = new THREE.BufferGeometry();
      geometry.setAttribute('position', new THREE.Float32BufferAttribute(tris, 3));
      geometry.computeVertexNormals();
      // each face of the walls and the bevel is two triangles: shaded as the one plane it reads as
      const normal = geometry.attributes.normal;
      for (let v = 0; v < (plan.length - 1) * 2 * 6; v += 6) {
        const mean = new THREE.Vector3();
        for (let k = 0; k < 6; k += 1) mean.add(new THREE.Vector3().fromBufferAttribute(normal, v + k));
        mean.normalize();
        for (let k = 0; k < 6; k += 1) normal.setXYZ(v + k, mean.x, mean.y, mean.z);
      }
      const half = this.add(geometry, this.mat.heart);
      half.position.copy(g);
      const edges = new THREE.LineSegments(new THREE.EdgesGeometry(geometry, 12), new THREE.LineBasicMaterial({ color: 0xc6c8ce, transparent: true, opacity: 0.55 }));
      edges.userData.own = true;
      half.add(edges);
      // where the stone meets its plinth: a seam of the same light as the cut
      const seam = this.hairline(foot.map((p) => flip(p).setY(1.2)), 0x55d9c6, 1.4, 0.5, false);
      half.add(seam);
      this.seams.push(seam);
      return { half, side };
    });
    // its plinth, a low pointed plate
    const plate = [[0, -1.36], [0.86, -1.02], [1.46, -0.2], [1.18, 0.72], [0.42, 1.22], [-0.42, 1.22], [-1.18, 0.72], [-1.46, -0.2], [-0.86, -1.02]].map(([x, z]) => new THREE.Vector3(g.x + x * R, 0, g.z + z * R));
    this.add(prism(plate, base - 1, 4, 1.5), this.mat.plinth);
    this.hairline(plate.map((p) => p.clone().setY(base + 3.6)), 0x6a6b70, 1, 0.9);
    // the light the cut throws on the stone round it
    this.glow = this.add(
      this.quad(c.x - c.r * 2.1, c.y - c.r * 1.7, c.x + c.r * 2.1, c.y + c.r * 2.1, base + 4.2),
      new THREE.MeshBasicMaterial({ map: this.poolMap, color: COLORS.teal, transparent: true, depthWrite: false, blending: THREE.AdditiveBlending, opacity: 0, toneMapped: false }),
      { shadow: false, receive: false, order: 1, own: true },
    );
    for (const { half } of this.halves) half.position.y = base + 3;
    // the light in the cut: a sheet standing on that path, as wide as the cut is open
    const path = [at(0, 0.01, 0.855), at(0, 0.385, 0.826), at(0, 0.6, 0.602), at(0, 0.725, -0.66), at(0, 0.39, -0.905), at(0, 0.01, -0.945)];
    // the gauge runs from the foot up the face he sees and back over the top
    const lengths = [0, 1, 2].map((i) => path[i].distanceTo(path[i + 1]));
    const total = lengths.reduce((n, l) => n + l, 0);
    const verts = [];
    const along = [];
    const strip = (a, b, u0, u1) => {
      for (const [p, s, u] of [[a, -0.5, u0], [a, 0.5, u0], [b, -0.5, u1], [b, -0.5, u1], [a, 0.5, u0], [b, 0.5, u1]]) {
        verts.push(s, p.y, p.z);
        along.push(u, s + 0.5);
      }
    };
    let run = 0;
    for (let i = 0; i < path.length - 1; i += 1) {
      const next = i < lengths.length ? run + lengths[i] / total : 1;
      strip(path[i], path[i + 1], Math.min(1, run), next);
      run = next;
    }
    const sheet = new THREE.BufferGeometry();
    sheet.setAttribute('position', new THREE.Float32BufferAttribute(verts, 3));
    sheet.setAttribute('uv', new THREE.Float32BufferAttribute(along, 2));
    this.core = new THREE.ShaderMaterial({
      side: THREE.DoubleSide,
      transparent: true,
      uniforms: { heard: { value: this.heardMap }, tint: { value: new THREE.Color(0x14181e) }, power: { value: 0 }, share: { value: this.share ?? 0 } },
      vertexShader: 'varying vec2 vUv; void main(){ vUv = uv; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0); }',
      fragmentShader: `uniform sampler2D heard; uniform vec3 tint; uniform float power, share; varying vec2 vUv;
        void main(){
          float mid = abs(vUv.x - 0.4);
          vec2 h = texture2D(heard, vec2(clamp(mid * 0.7, 0.0, 1.0), 0.5)).rg;
          float filled = 1.0 - smoothstep(share - 0.004, share + 0.004, vUv.x);
          float edge = abs(vUv.y - 0.5) * 2.0;
          float loud = max(h.r, h.g);
          vec3 c = tint * (mix(0.55, 1.0, filled) + loud * 0.8);
          c = mix(c, vec3(1.0), clamp((1.0 - edge) * (0.3 * filled + 0.18 + loud * 0.7 + power * 0.3), 0.0, 0.92));
          gl_FragColor = vec4(c, 1.0);
          #include <colorspace_fragment>
        }`,
    });
    this.sheet = this.add(sheet, this.core, { shadow: false, receive: false, own: true });
    this.sheet.position.set(g.x, base + 3, g.z);
    this.heartR = R;
    this.voice.position.set(g.x, base + R * 0.95, g.z + R * 0.35);
    this.voice.distance = R * 9;
    this.slit = new THREE.Vector3(g.x, base + R * 0.66, g.z - R * 0.1);
    this.heartAt = { centre: c, gaugeFoot: new THREE.Vector3(g.x, base, g.z + R * 1.24) };
    this.part(this.open.now);
  }

  part(open) {
    if (!this.halves) return;
    const gap = open * this.heartR;
    for (const { half, side } of this.halves) half.position.x = this.slit.x + (side * gap) / 2;
    this.sheet.scale.x = Math.max(0.001, gap);
    this.sheet.visible = gap > 0.3;
  }

  // Hairline channels cut in the floor, from the heart to the fort's eight points and down the road: the voice runs
  // out along them, his words run in. Silent, they are dark grooves.
  channels({ frame }) {
    const c = frame.heart;
    this.channelMaterial = new THREE.ShaderMaterial({
      transparent: true,
      depthWrite: false,
      uniforms: { heard: { value: this.heardMap }, teal: { value: new THREE.Color(COLORS.teal) }, amber: { value: new THREE.Color(COLORS.amber) } },
      vertexShader: 'varying vec2 vUv; void main(){ vUv = uv; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0); }',
      fragmentShader: `uniform sampler2D heard; uniform vec3 teal, amber; varying vec2 vUv;
        void main(){
          float out_ = texture2D(heard, vec2(vUv.x, 0.5)).r;
          float in_ = texture2D(heard, vec2(1.0 - vUv.x, 0.5)).g;
          vec3 c = vec3(0.1, 0.1, 0.11) + teal * out_ * (1.0 - vUv.x * 0.6) * 1.6 + amber * in_ * 0.55;
          gl_FragColor = vec4(c, 0.55 * (1.0 - vUv.x * 0.55) + max(out_, in_));
          #include <colorspace_fragment>
        }`,
    });
    for (const deg of [...SALIENTS, 90]) {
      const end = onWall(frame, 1.0, deg * RAD);
      const dx = end.x - c.x;
      const dy = end.y - c.y;
      const length = Math.hypot(dx, dy);
      const from = (c.r * (deg === 90 ? 1.45 : 1.6)) / length;
      if (from >= 0.95) continue;
      const verts = [];
      const uv = [];
      const index = [];
      const steps = 80;
      for (let i = 0; i <= steps; i += 1) {
        const u = i / steps;
        const t = from + (1 - from) * u;
        const x = c.x + dx * t;
        const y = c.y + dy * t;
        const lift = this.terraceAt(x, y) + 0.8;
        for (const s of [-1, 1]) {
          const half = 0.7 * s;
          const p = this.ground(x - (dy / length) * half, y + (dx / length) * half, lift);
          verts.push(p.x, p.y, p.z);
          uv.push(u, (s + 1) / 2);
        }
        if (i < steps) index.push(i * 2, i * 2 + 1, i * 2 + 2, i * 2 + 1, i * 2 + 3, i * 2 + 2);
      }
      const g = new THREE.BufferGeometry();
      g.setAttribute('position', new THREE.Float32BufferAttribute(verts, 3));
      g.setAttribute('uv', new THREE.Float32BufferAttribute(uv, 2));
      g.setIndex(index);
      const mesh = this.add(g, this.channelMaterial, { shadow: false, receive: false, order: 1, own: true });
      mesh.material.side = THREE.DoubleSide;
    }
  }

  /**
   * The heart's light: its cut opens with the live sound, teal for the voice and amber for him; a call that is
   * open and silent holds it a sliver; with no call it is nearly shut, and muted it is closed and dark.
   */
  sound({ level, who, awake, muted, share, voice = 0, user = 0 }) {
    this.share = share;
    if (!this.core) return;
    const on = !muted;
    // the room's own noise is not speech: below the gate nothing moves
    const gate = (v, floor) => Math.max(0, Math.min(1, (v - floor) * 1.15));
    this.levels = on && !this.calm ? { voice: gate(voice, 0.05), user: gate(user, 0.14) } : { voice: 0, user: 0 };
    const l = on ? gate(level * 1.4, 0.12) : 0;
    if (l > 0.03) this.spoke = { color: who === 'user' ? COLORS.amber : COLORS.teal, until: this.time + 0.9 };
    const speaking = on && this.spoke && this.time < this.spoke.until;
    this.open.goal = muted ? 0 : (awake ? 0.065 : 0.028) + (this.calm ? 0 : l * 0.085);
    const tint = this.core.uniforms.tint.value;
    if (speaking) tint.set(this.spoke.color);
    else tint.set(share > 0.8 ? COLORS.gold : awake ? 0x55d9c6 : 0x8b939c);
    this.core.uniforms.power.value = l;
    this.core.uniforms.share.value = share;
    const R = this.heartR;
    this.voice.color.copy(tint);
    this.voice.intensity = muted ? 0 : ((awake ? 1.5 : 0.5) + l * 4.5) * R * R;
    for (const seam of this.seams) {
      seam.material.color.copy(tint);
      seam.material.opacity = muted ? 0 : (awake ? 0.45 : 0.16) + l * 0.5;
    }
    if (this.glow) {
      this.glow.material.color.copy(tint);
      this.glow.material.opacity = muted ? 0 : (awake ? 0.07 : 0.02) + l * 0.15;
    }
  }

  /** A line of light between the heart and a chat's row, running the way the words run. */
  message(chat, out) {
    const parts = this.trace(chat, out);
    if (!parts) return false;
    this.messages.push({ chat, out, parts, born: this.time });
    return true;
  }

  trace(chat, out) {
    const end = this.ends?.get(chat);
    if (!end || !this.heartAt) return null;
    const curve = this.route(end, out);
    const color = new THREE.Color(out ? COLORS.teal : COLORS.ivory);
    const line = (radius, strength) => {
      const material = new THREE.ShaderMaterial({
        transparent: true,
        depthWrite: false,
        blending: THREE.AdditiveBlending,
        uniforms: { head: { value: this.calm ? 1 : 0 }, alpha: { value: 1 }, len: { value: curve.getLength() }, strength: { value: strength }, color: { value: color } },
        vertexShader: 'varying vec2 vUv; void main(){ vUv = uv; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0); }',
        fragmentShader: `uniform float head, alpha, len, strength; uniform vec3 color; varying vec2 vUv;
          void main(){
            if (vUv.x > head) discard;
            float lead = exp(-max(0.0, head - vUv.x) * len / 60.0) * step(head, 0.999);
            gl_FragColor = vec4(mix(color, vec3(1.0), lead * 0.85), alpha * strength * (0.82 + lead));
            #include <colorspace_fragment>
          }`,
      });
      const mesh = new THREE.Mesh(new THREE.TubeGeometry(curve, 220, radius, 8), material);
      mesh.renderOrder = 10;
      this.scene.add(mesh);
      return mesh;
    };
    return [line(1.15, 1), line(4.2, 0.14)];
  }

  // Out of the heart's foot and along the floor: a bastion in the way hides the line, its names stay whole.
  route({ door, step, at }, out) {
    const c = this.heartAt.centre;
    const dx = door.x - c.x;
    const dy = door.y - c.y;
    const far = Math.hypot(dx, dy) || 1;
    const rim = Math.min(0.9, (c.r * 1.15) / far);
    const floor = (t) => this.ground(c.x + dx * t, c.y + dy * t, this.terraceAt(c.x + dx * t, c.y + dy * t) + 5);
    const steps = Math.max(2, Math.ceil(((1 - rim) * far) / 18));
    const run = Array.from({ length: steps + 1 }, (_, i) => floor(rim + ((1 - rim) * i) / steps));
    const path = [...run, step, at];
    return new THREE.CatmullRomCurve3(out ? path : path.reverse(), false, 'centripetal');
  }

  dropMessage({ parts }) {
    for (const m of parts) {
      this.scene.remove(m);
      m.geometry.dispose();
      m.material.dispose();
    }
  }

  draw(dt) {
    this.time += dt;
    this.owed = Math.min(HEARD, this.owed + dt * 60);
    for (; this.owed >= 1; this.owed -= 1) {
      this.heard.copyWithin(4, 0, this.heard.length - 4);
      for (const [k, who] of [[0, 'voice'], [1, 'user']]) {
        this.eased[who] += (this.levels[who] - this.eased[who]) * 0.22;
        this.heard[k] = Math.min(255, this.eased[who] * 340);
      }
      this.heardMap.needsUpdate = true;
    }
    const open = this.calm ? this.open.goal : this.open.now + (this.open.goal - this.open.now) * (1 - Math.exp(-dt * 14));
    if (Math.abs(open - this.open.now) > 0.0002) {
      this.open.now = open;
      this.part(open);
      this.renderer.shadowMap.needsUpdate = true;
    }
    for (const work of this.calm ? [] : (this.lights ?? [])) {
      // working is alive: its seam breathes, each at its own time
      const beat = 0.5 + 0.5 * Math.sin(this.time * 2.6 + work.phase);
      work.pool.material.opacity = work.strength * (0.45 + 0.75 * beat);
      work.lamp.material.color.copy(work.color).multiplyScalar(0.62 + 0.38 * beat);
    }
    for (let i = this.messages.length - 1; i >= 0; i -= 1) {
      const m = this.messages[i];
      const age = this.time - m.born;
      if (age > 10) {
        this.dropMessage(m);
        this.messages.splice(i, 1);
        continue;
      }
      for (const part of m.parts) {
        part.material.uniforms.head.value = this.calm ? 1 : Math.min(1, age / 0.9);
        part.material.uniforms.alpha.value = age < 8 ? 1 : Math.max(0, 1 - (age - 8) / 2);
      }
    }
    this.renderer.render(this.scene, this.camera);
  }
}

// Whether (x, y) lies within a polygon of screen points.
function inside(polygon, x, y) {
  let hit = false;
  for (let i = 0, j = polygon.length - 1; i < polygon.length; j = i++) {
    const a = polygon[i];
    const b = polygon[j];
    if (a.y > y !== b.y > y && x < ((b.x - a.x) * (y - a.y)) / (b.y - a.y) + a.x) hit = !hit;
  }
  return hit;
}

// The stretches of the segment a-b that lie outside every box, as fractions of its length.
function clear(a, b, boxes) {
  let free = [[0, 1]];
  for (const box of boxes) {
    let lo = 0;
    let hi = 1;
    for (const [p, d, min, max] of [[a.x, b.x - a.x, box.x0, box.x1], [a.y, b.y - a.y, box.y0, box.y1]]) {
      if (Math.abs(d) < 1e-6) {
        if (p < min || p > max) lo = 2;
        continue;
      }
      const t = [(min - p) / d, (max - p) / d].sort((x, y) => x - y);
      lo = Math.max(lo, t[0]);
      hi = Math.min(hi, t[1]);
    }
    if (lo >= hi) continue;
    free = free.flatMap(([from, to]) => [[from, Math.min(to, lo)], [Math.max(from, hi), to]].filter(([x, y]) => y > x));
  }
  return free;
}

// The architecture: stone, light and the camera. It builds what layout.js placed, in screen pixels, onto the
// ground it looks down on, so every house stands exactly beside its name. It knows nothing of chats beyond the
// state its window is lit with.

import * as THREE from 'three';
import { housesOf, metrics, onWall, OUTER, towerBlocks } from './layout.js';

const ELEVATION = (46 * Math.PI) / 180;
const FOV = 24;
const TIERS = 12;
const HEARD = 128; // samples of the call kept, one a sixtieth of a second: what still runs through the wards

export const COLORS = {
  teal: 0x2ef2d6,
  amber: 0xffa040,
  gold: 0xffc23d,
  quiet: 0x6f93b8,
  ivory: 0xf1ead8,
  night: 0x05080d,
};

const stone = (color, extra = {}) => new THREE.MeshStandardMaterial({ color, roughness: 0.92, metalness: 0.02, ...extra });
const lit = () => new THREE.MeshBasicMaterial({ color: 0xffffff, toneMapped: false });

const GEO = {
  box: () => new THREE.BoxGeometry(1, 1, 1).translate(0, 0.5, 0),
  drum8: () => new THREE.CylinderGeometry(1, 1, 1, 8).translate(0, 0.5, 0).rotateY(Math.PI / 8),
  drum8t: () => new THREE.CylinderGeometry(0.85, 1, 1, 8).translate(0, 0.5, 0).rotateY(Math.PI / 8),
  drum: () => new THREE.CylinderGeometry(1, 1.05, 1, 18).translate(0, 0.5, 0),
  cone8: () => new THREE.ConeGeometry(1, 1, 8).translate(0, 0.5, 0).rotateY(Math.PI / 8),
  cone: () => new THREE.ConeGeometry(1, 1, 18).translate(0, 0.5, 0),
  roof: () => new THREE.ConeGeometry(0.76, 1, 4).rotateY(Math.PI / 4).translate(0, 0.5, 0),
  // a lancet: a tall window with a pointed head
  lancet: () => {
    const s = new THREE.Shape();
    s.moveTo(-0.5, 0);
    s.lineTo(0.5, 0);
    s.lineTo(0.5, 0.68);
    s.quadraticCurveTo(0.4, 0.92, 0, 1);
    s.quadraticCurveTo(-0.4, 0.92, -0.5, 0.68);
    return new THREE.ShapeGeometry(s, 4);
  },
};

// Many of one shape and one stone, drawn at once.
class Bag {
  constructor(shared) {
    this.shared = shared;
    this.parts = new Map();
  }

  add(shape, material, x, y, z, sx, sy, sz, turn = 0) {
    const key = `${shape}|${material.uuid}`;
    let part = this.parts.get(key);
    if (!part) this.parts.set(key, (part = { shape, material, at: [] }));
    part.at.push([x, y, z, sx, sy, sz, turn]);
    return part.at.length - 1;
  }

  build(group, shadows = true) {
    const m = new THREE.Matrix4();
    const q = new THREE.Quaternion();
    const up = new THREE.Vector3(0, 1, 0);
    const meshes = new Map();
    for (const { shape, material, at } of this.parts.values()) {
      const mesh = new THREE.InstancedMesh(this.shared[shape], material, at.length);
      at.forEach(([x, y, z, sx, sy, sz, turn], i) => mesh.setMatrixAt(i, m.compose(new THREE.Vector3(x, y, z), q.setFromAxisAngle(up, turn), new THREE.Vector3(sx, sy, sz))));
      mesh.castShadow = shadows && !material.isMeshBasicMaterial;
      mesh.receiveShadow = !material.isMeshBasicMaterial;
      mesh.instanceMatrix.needsUpdate = true;
      group.add(mesh);
      meshes.set(`${shape}|${material.uuid}`, mesh);
    }
    return meshes;
  }
}

function pool() {
  const c = document.createElement('canvas');
  c.width = c.height = 128;
  const g = c.getContext('2d');
  const r = g.createRadialGradient(64, 64, 2, 64, 64, 64);
  r.addColorStop(0, 'rgba(255,255,255,0.95)');
  r.addColorStop(0.35, 'rgba(255,255,255,0.4)');
  r.addColorStop(1, 'rgba(255,255,255,0)');
  g.fillStyle = r;
  g.fillRect(0, 0, 128, 128);
  const t = new THREE.CanvasTexture(c);
  t.colorSpace = THREE.SRGBColorSpace;
  return t;
}

export class Fortress {
  constructor(canvas, { calm = false } = {}) {
    this.calm = calm;
    this.renderer = new THREE.WebGLRenderer({ canvas, antialias: true, powerPreference: 'high-performance' });
    this.renderer.outputColorSpace = THREE.SRGBColorSpace;
    this.renderer.toneMapping = THREE.ACESFilmicToneMapping;
    this.renderer.toneMappingExposure = 1.12;
    this.renderer.shadowMap.enabled = true;
    this.renderer.shadowMap.type = THREE.PCFShadowMap;
    this.renderer.shadowMap.autoUpdate = false;
    this.renderer.setClearColor(COLORS.night);
    this.scene = new THREE.Scene();
    this.camera = new THREE.PerspectiveCamera(FOV, 1, 10, 30000);
    this.home = new THREE.PerspectiveCamera(FOV, 1, 10, 30000);
    this.ray = new THREE.Raycaster();
    this.shared = Object.fromEntries(Object.entries(GEO).map(([k, f]) => [k, f()]));
    // sandstone under a cool moon, warmed from the front; slate roofs: the fortress stands off the dark ground
    this.mat = {
      wall: stone(0xa2937b),
      merlon: stone(0xcdbd9e),
      turret: stone(0x9b8d76),
      slate: stone(0x4b6396, { roughness: 0.6, metalness: 0.16 }),
      tower: stone(0xb5a589),
      towerDark: stone(0x7a6d59),
      towerTrim: stone(0xdccba8),
      house: stone(0xc9b897),
      roof: stone(0x5a70a6, { roughness: 0.66, metalness: 0.12 }),
      ruin: stone(0x6a645a),
      yard: stone(0x39445a),
      rim: stone(0x8d816c),
      pennant: stone(0xffc23d, { emissive: 0x7a5200 }),
      hole: new THREE.MeshBasicMaterial({ color: 0x0a0e16 }),
      channel: stone(0x2c3346),
      lit: lit(),
    };
    this.scene.add(new THREE.HemisphereLight(0x9fb4e0, 0x241a10, 0.95));
    const warm = new THREE.DirectionalLight(0xffcf95, 0.75);
    warm.position.set(0.7, 0.5, 1);
    this.scene.add(warm);
    this.moon = new THREE.DirectionalLight(0xc9d8ff, 2.3);
    this.moon.castShadow = true;
    this.moon.shadow.mapSize.set(4096, 4096);
    this.moon.shadow.bias = -0.0006;
    this.moon.shadow.normalBias = 1.2;
    this.moon.shadow.radius = 3;
    this.scene.add(this.moon, this.moon.target);
    this.voice = new THREE.PointLight(COLORS.teal, 0, 1, 1.15);
    this.scene.add(this.voice);
    this.poolMap = pool();
    this.world = new THREE.Group();
    this.scene.add(this.world);
    this.messages = [];
    this.heard = new Uint8Array(HEARD * 4); // newest first: red the voice, green him
    this.heardMap = new THREE.DataTexture(this.heard, HEARD, 1, THREE.RGBAFormat);
    this.heardMap.needsUpdate = true;
    this.levels = { voice: 0, user: 0 };
    this.owed = 0;
    this.time = 0;
    this.size = { w: 1, h: 1 };
    this.view = { k: 1, x: 0, y: 0 };
  }

  setSize(w, h, ratio) {
    this.size = { w, h };
    this.renderer.setPixelRatio(ratio);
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
    const reach = Math.max(w, h) * 0.85;
    Object.assign(this.moon.shadow.camera, { left: -reach, right: reach, top: reach, bottom: -reach, near: 10, far: reach * 5 });
    this.moon.position.set(-reach * 0.75, reach * 1.25, reach * 0.55);
    this.moon.shadow.camera.updateProjectionMatrix();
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

  /** World units of height that look `px` tall where `at` stands. */
  tall(at, px) {
    const k = (this.screen(at).y - this.screen(at.clone().setY(at.y + 100)).y) / 100;
    return px / k;
  }

  /** Pan and zoom: the picture moves as a plane, so names and houses stay together. */
  setView(view) {
    this.view = view;
    const { w, h } = this.size;
    if (view.k === 1 && !view.x && !view.y) this.camera.clearViewOffset();
    else this.camera.setViewOffset(w, h, -view.x / view.k, -view.y / view.k, w / view.k, h / view.k);
    this.camera.updateProjectionMatrix();
  }

  clear() {
    for (const child of [...this.world.children]) {
      this.world.remove(child);
      if (child.userData.own) {
        child.geometry?.dispose();
        child.material.dispose();
      }
      child.dispose?.();
    }
  }

  build(layout, font) {
    this.clear();
    this.layout = layout;
    this.font = font;
    this.ground_(layout);
    this.walls(layout);
    this.quarters(layout, font);
    this.tower(layout);
    this.wards(layout);
    this.renderer.shadowMap.needsUpdate = true;
    for (const message of this.messages) this.dropMessage(message);
    this.messages.length = 0;
  }

  // The call running through the wards, in the shape of the walls: what the voice says runs out from the tower,
  // what he says runs in to it. A point of ground is as old as its way from where the sound began.
  wards({ frame }) {
    const AROUND = 180;
    const OUT = 48;
    const points = [];
    const rhos = [];
    const index = [];
    for (let i = 0; i <= OUT; i += 1) {
      const rho = 0.16 + (OUTER - 0.16) * (i / OUT);
      for (let j = 0; j < AROUND; j += 1) {
        const at = onWall(frame, rho, (j / AROUND) * Math.PI * 2);
        const g = this.ground(at.x, at.y, 2.2);
        points.push(g.x, g.y, g.z);
        rhos.push(rho);
        if (i < OUT) {
          const a = i * AROUND + j;
          const b = i * AROUND + ((j + 1) % AROUND);
          index.push(a, a + AROUND, b, b, a + AROUND, b + AROUND);
        }
      }
    }
    const geometry = new THREE.BufferGeometry();
    geometry.setAttribute('position', new THREE.Float32BufferAttribute(points, 3));
    geometry.setAttribute('rho', new THREE.Float32BufferAttribute(rhos, 1));
    geometry.setIndex(index);
    const material = new THREE.ShaderMaterial({
      transparent: true,
      depthWrite: false,
      side: THREE.DoubleSide,
      blending: THREE.AdditiveBlending,
      uniforms: { heard: { value: this.heardMap }, teal: { value: new THREE.Color(COLORS.teal) }, amber: { value: new THREE.Color(COLORS.amber) }, far: { value: OUTER } },
      vertexShader: 'attribute float rho; varying float vRho; void main(){ vRho = rho; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0); }',
      fragmentShader: `uniform sampler2D heard; uniform vec3 teal, amber; uniform float far; varying float vRho;
        float at(float age){ return clamp(age, 0.0, 1.0) * ${(HEARD - 1).toFixed(1)} / ${HEARD.toFixed(1)} + ${(0.5 / HEARD).toFixed(6)}; }
        void main(){
          float voice = texture2D(heard, vec2(at((vRho - 0.16) * 0.9), 0.5)).r;
          float user = texture2D(heard, vec2(at((far - vRho) * 0.9), 0.5)).g;
          float fade = 1.0 - smoothstep(far - 0.14, far, vRho) * 0.7;
          vec3 c = teal * pow(voice, 2.6) * (0.56 - 0.26 * vRho) + amber * pow(user, 2.6) * (0.2 + 0.24 * vRho);
          gl_FragColor = vec4(c * fade, 1.0);
          #include <colorspace_fragment>
        }`,
    });
    const mesh = new THREE.Mesh(geometry, material);
    mesh.userData.own = true;
    mesh.frustumCulled = false;
    this.world.add(mesh);
  }

  mesh(geometry, material, y = 0) {
    const mesh = new THREE.Mesh(geometry, material);
    mesh.position.y = y;
    mesh.receiveShadow = true;
    mesh.userData.own = true;
    this.world.add(mesh);
    return mesh;
  }

  // a flat or raised piece of ground, from its outline in screen pixels
  plate(outline, material, y, depth = 0) {
    const shape = new THREE.Shape(outline.map((p) => this.ground(p.x, p.y, y + depth)).map((v) => new THREE.Vector2(v.x, -v.z)));
    const geometry = depth ? new THREE.ExtrudeGeometry(shape, { depth, bevelEnabled: false }) : new THREE.ShapeGeometry(shape);
    geometry.rotateX(-Math.PI / 2);
    const mesh = this.mesh(geometry, material, y);
    mesh.castShadow = depth > 0;
    return mesh;
  }

  loop(frame, rho, steps = 240) {
    return Array.from({ length: steps }, (_, i) => onWall(frame, rho, (i / steps) * Math.PI * 2));
  }

  ground_({ frame, walls }) {
    const { w, h } = this.size;
    const pad = Math.max(w, h);
    this.plate([{ x: -pad, y: 1 }, { x: w + pad, y: 1 }, { x: w + pad, y: h + pad }, { x: -pad, y: h + pad }], stone(0x0b0f17), -0.5);
    // the wards: each wall holds a step of ground, the lighter the more recent
    const tones = [0x364157, 0x293245, 0x1e2636, 0x161d2a];
    [...walls].reverse().forEach((wall, i) => {
      const from = walls.length - 1 - i;
      this.plate(this.loop(frame, wall.rho), stone(tones[from] ?? tones[3]), i * 0.3);
    });
    // the way in, from the outer gate to the tower's
    const gx = frame.tower.x;
    const half = Math.max(12, frame.tower.half * 0.24);
    const end = onWall(frame, OUTER, Math.PI / 2).y + 24;
    this.plate([{ x: gx - half, y: frame.tower.y }, { x: gx + half, y: frame.tower.y }, { x: gx + half, y: end }, { x: gx - half, y: end }], stone(0x57534a), 1.4);
  }

  // Curtain walls with their merlons, broken where a bailey stands in them and at the gate on the way in.
  walls({ frame, walls, places }) {
    const bag = new Bag(this.shared);
    const { wall, merlon, turret, slate } = this.mat;
    const clear = (p, side, above, below) =>
      !places.some((q) => Math.abs(p.x - q.x) < q.w / 2 + side && p.y > q.y - q.h / 2 - above && p.y < q.y + q.h / 2 + below) &&
      !towerBlocks(frame).some((b) => p.x > b.x - side && p.x < b.x + b.w + side && p.y > frame.tower.y - frame.tower.half && p.y < b.y + b.h + below);
    const gate = Math.max(20, frame.tower.half * 0.36);
    walls.forEach((ring) => {
      const outer = ring.outer;
      const height = outer ? 27 : 18;
      const thick = outer ? 11 : 8;
      // walk the loop at even steps
      const fine = this.loop(frame, ring.rho, 1440);
      let last = fine[0];
      const runs = [[]];
      for (let i = 1; i <= fine.length; i += 1) {
        const p = fine[i % fine.length];
        if (Math.hypot(p.x - last.x, p.y - last.y) < 7) continue;
        const mid = { x: (p.x + last.x) / 2, y: (p.y + last.y) / 2 };
        const a = this.ground(last.x, last.y);
        const b = this.ground(p.x, p.y);
        last = p;
        if (!clear(mid, 8, 8, height * 0.75 + 7) || (Math.abs(mid.x - frame.tower.x) < gate && mid.y > frame.y)) {
          if (runs.at(-1).length) runs.push([]);
          continue;
        }
        runs.at(-1).push([a, b]);
      }
      for (const run of runs.filter((r) => r.length >= 8)) {
        run.forEach(([a, b], n) => {
          const c = a.clone().add(b).multiplyScalar(0.5);
          const turn = Math.atan2(-(b.z - a.z), b.x - a.x);
          const len = a.distanceTo(b) + 0.8;
          bag.add('box', wall, c.x, 0, c.z, len, height, thick, turn);
          bag.add('box', turret, c.x, height, c.z, len, 1.6, thick + 2.4, turn);
          if (n % 2) bag.add('box', merlon, c.x, height + 1.6, c.z, len * 0.7, outer ? 7 : 5.5, thick + 2.4, turn);
        });
      }
      // the gate's two towers, and turrets round the outermost
      const bottom = onWall(frame, ring.rho, Math.PI / 2);
      const posts = [-gate - 3, gate + 3].map((dx) => ({ x: frame.tower.x + dx, y: bottom.y - (outer ? 0 : 1), r: outer ? 13 : 9 }));
      if (outer) for (const deg of [28, 56, 124, 152, 208, 236, 270, 304, 332]) posts.push({ ...onWall(frame, ring.rho, (deg * Math.PI) / 180), r: 16 });
      for (const post of posts) {
        if (!clear(post, post.r + 3, post.r, height * 1.6 + 8)) continue;
        const g = this.ground(post.x, post.y);
        const tall = height * 1.75;
        bag.add('drum', turret, g.x, 0, g.z, post.r, tall, post.r);
        bag.add('drum', merlon, g.x, tall, g.z, post.r * 1.18, 3.4, post.r * 1.18);
        bag.add('cone', slate, g.x, tall + 3.4, g.z, post.r * 1.1, post.r * 1.55, post.r * 1.1);
        bag.add('lancet', this.mat.hole, g.x, tall * 0.42, g.z + post.r * 1.05, post.r * 0.26, post.r * 0.72, 1);
      }
    });
    bag.build(this.world);
  }

  // Each project's bailey: raised paving, a low parapet with corner turrets, and one house a chat.
  quarters({ places }, font) {
    const bag = new Bag(this.shared);
    const M = metrics(font);
    const LIFT = 6;
    this.houses = new Map();
    const windows = [];
    const pools = [];
    for (const q of places) {
      const x0 = q.x - q.w / 2;
      const x1 = q.x + q.w / 2;
      const y0 = q.y - q.h / 2;
      const y1 = q.y + q.h / 2;
      const cut = Math.min(12, q.h * 0.16);
      this.plate([{ x: x0 + cut, y: y0 }, { x: x1 - cut, y: y0 }, { x: x1, y: y0 + cut }, { x: x1, y: y1 - cut }, { x: x1 - cut, y: y1 }, { x: x0 + cut, y: y1 }, { x: x0, y: y1 - cut }, { x: x0, y: y0 + cut }], this.mat.yard, 0, LIFT);
      // its own curtain: tall with merlons at the back, lower down the sides, a kerb in front, so no name is hidden
      const rail = (ax, ay, bx, by, height, teeth) => {
        const a = this.ground(ax, ay, LIFT);
        const b = this.ground(bx, by, LIFT);
        const c = a.clone().add(b).multiplyScalar(0.5);
        const len = a.distanceTo(b);
        const turn = Math.atan2(-(b.z - a.z), b.x - a.x);
        bag.add('box', this.mat.rim, c.x, LIFT, c.z, len, height, 4.2, turn);
        if (!teeth) return;
        const n = Math.max(1, Math.round(len / 11));
        for (let i = 0; i < n; i += 1) {
          const at = a.clone().lerp(b, (i + 0.5) / n);
          bag.add('box', this.mat.merlon, at.x, LIFT + height, at.z, (len / n) * 0.55, 3.2, 4.8, turn);
        }
      };
      rail(x0 + cut, y0, x1 - cut, y0, 10, true);
      rail(x1 - cut, y0, x1, y0 + cut, 10, false);
      rail(x1, y0 + cut, x1, y1 - cut, 6, true);
      rail(x1, y1 - cut, x1 - cut, y1, 3, false);
      rail(x1 - cut, y1, x0 + cut, y1, 2.4, false);
      rail(x0 + cut, y1, x0, y1 - cut, 3, false);
      rail(x0, y1 - cut, x0, y0 + cut, 6, true);
      rail(x0, y0 + cut, x0 + cut, y0, 10, false);
      for (const [px, py, r, tall] of [[x0 + cut * 0.4, y0 + cut * 0.4, 6, 21], [x1 - cut * 0.4, y0 + cut * 0.4, 6, 21], [x0 + cut * 0.4, y1 - cut * 0.4, 4.4, 9], [x1 - cut * 0.4, y1 - cut * 0.4, 4.4, 9]]) {
        const g = this.ground(px, py, LIFT);
        bag.add('drum', this.mat.turret, g.x, LIFT, g.z, r, tall, r);
        bag.add('drum', this.mat.merlon, g.x, LIFT + tall, g.z, r * 1.16, 2.4, r * 1.16);
        bag.add('cone', this.mat.slate, g.x, LIFT + tall + 2.4, g.z, r * 1.12, r * 1.8, r * 1.12);
      }
      for (const house of housesOf(q, font)) {
        // a house no taller than its row, so no roof ever stands in front of the next chat's window
        const size = q.mode === 'full' ? M.row * 0.92 : q.cell * 0.8;
        const g = this.ground(house.x, house.y + size * 0.36, LIFT);
        const body = this.tall(g, size * 0.6);
        const dead = house.chat.kind === 3;
        const depth = size * 0.34;
        if (dead) {
          bag.add('box', this.mat.ruin, g.x - size * 0.22, LIFT, g.z, size * 0.42, body * 0.7, depth);
          bag.add('box', this.mat.ruin, g.x + size * 0.26, LIFT, g.z, size * 0.34, body * 0.36, depth);
        } else {
          bag.add('box', this.mat.house, g.x, LIFT, g.z, size, body, depth);
          bag.add('roof', this.mat.roof, g.x, LIFT + body, g.z, size * 1.12, body * 0.5, depth * 1.2);
        }
        const window = bag.add('lancet', this.mat.lit, g.x, LIFT + body * 0.06, g.z + depth / 2 + 0.4, size * 0.56, body * (dead ? 0.3 : 0.94), 1);
        const info = { id: house.chat.id, window, kind: house.chat.kind, x: house.x, y: house.y, door: new THREE.Vector3(g.x, LIFT + body * 0.5, g.z + depth / 2 + 1), size, depth, body, at: g };
        if (info.kind === 2) {
          // the flag flies to the outer side, clear of the names
          bag.add('box', this.mat.towerTrim, g.x - size * 0.5, LIFT, g.z + depth / 2, 1.4, body * 1.75, 1.4);
          bag.add('box', this.mat.pennant, g.x - size * 0.5 - size * 0.27, LIFT + body * 1.2, g.z + depth / 2, size * 0.54, body * 0.52, 1.2);
        }
        windows.push(info);
        this.houses.set(info.id, info);
      }
    }
    const meshes = bag.build(this.world);
    this.windows = meshes.get(`lancet|${this.mat.lit.uuid}`) ?? null;
    // the light each lit house throws on its paving
    this.pools = null;
    if (windows.length) {
      const geometry = new THREE.PlaneGeometry(1, 1).rotateX(-Math.PI / 2);
      const material = new THREE.MeshBasicMaterial({ map: this.poolMap, transparent: true, depthWrite: false, blending: THREE.AdditiveBlending, toneMapped: false });
      this.pools = new THREE.InstancedMesh(geometry, material, windows.length);
      this.pools.userData.own = true;
      this.world.add(this.pools);
    }
    this.lights = windows;
    this.paint(0);
  }

  // Every house's window and pool in its state's light. Waiting on him breathes slowly; nothing else moves.
  paint(time) {
    if (!this.windows) return;
    const m = new THREE.Matrix4();
    const c = new THREE.Color();
    const beat = this.calm ? 1 : 0.82 + 0.18 * Math.sin(time * 2.4);
    this.lights.forEach((h, i) => {
      let color = 0x10161f;
      let glow = 0;
      let k = 1;
      if (h.kind === 1) [color, glow] = [0x8dffee, 0.85];
      else if (h.kind === 2) [color, glow, k] = [COLORS.gold, 0.85 * beat, beat];
      else if (h.kind === 4) [color, glow] = [COLORS.quiet, 0.16];
      else if (h.kind === 0) color = 0x1a2130;
      this.windows.setColorAt(h.window, c.set(color).multiplyScalar(k));
      const reach = glow ? h.size * (h.kind === 4 ? 3.2 : 4.6) : 0;
      this.pools.setMatrixAt(i, m.makeScale(reach, 1, reach * 0.8).setPosition(h.at.x, 6.6, h.at.z + h.depth * 0.7));
      this.pools.setColorAt(i, c.set(color).multiplyScalar(glow));
    });
    this.windows.instanceColor.needsUpdate = true;
    this.pools.instanceMatrix.needsUpdate = true;
    this.pools.instanceColor.needsUpdate = true;
  }

  state(id, kind) {
    const house = this.houses?.get(id);
    if (house) house.kind = kind;
  }

  // The voice's tower: a keep on a stepped octagon, turrets at its corners, lancets up its eight faces that
  // carry the sound, a gallery, an open lantern, a spire, and the memory gauge up its front.
  tower({ frame }) {
    const t = frame.tower;
    const bag = new Bag(this.shared);
    const g = this.ground(t.x, t.y);
    const H = this.tall(g, t.height) * 0.94;
    const R = t.half;
    const { tower, towerDark, towerTrim, slate, merlon } = this.mat;
    const at = (shape, material, x, y, z, sx, sy, sz, turn) => bag.add(shape, material, g.x + x, y, g.z + z, sx, sy, sz, turn);
    const ring = (radius, y, count, w, h, d, material, offset = 0) => {
      for (let i = 0; i < count; i += 1) {
        const a = (i / count) * Math.PI * 2 + offset;
        at('box', material, Math.sin(a) * radius, y, Math.cos(a) * radius, w, h, d, a);
      }
    };
    // the foot: two steps and the inner bailey's merlons
    at('drum8', towerDark, 0, 0, 0, R * 1.04, H * 0.028, R * 1.04);
    at('drum8', tower, 0, H * 0.028, 0, R * 0.9, H * 0.026, R * 0.9);
    ring(R * 0.93, H * 0.028, 40, R * 0.085, H * 0.045, R * 0.075, merlon);
    // corner turrets
    this.turretWindows = [];
    for (const a of [Math.PI * 0.25, Math.PI * 0.75, Math.PI * 1.25, Math.PI * 1.75]) {
      const x = Math.sin(a) * R * 0.74;
      const z = Math.cos(a) * R * 0.74;
      at('drum', tower, x, H * 0.04, z, R * 0.17, H * 0.235, R * 0.17);
      at('drum', towerTrim, x, H * 0.275, z, R * 0.205, H * 0.018, R * 0.205);
      ring(0, 0, 0);
      for (let i = 0; i < 10; i += 1) {
        const b = (i / 10) * Math.PI * 2;
        at('box', merlon, x + Math.sin(b) * R * 0.185, H * 0.293, z + Math.cos(b) * R * 0.185, R * 0.06, H * 0.018, R * 0.04, b);
      }
      at('cone', slate, x, H * 0.293, z, R * 0.19, H * 0.115, R * 0.19);
      for (const y of [0.11, 0.19]) this.turretWindows.push({ at: at('lancet', this.mat.lit, x, H * y, z + R * 0.183, R * 0.055, H * 0.04, 1), tier: y < 0.15 ? 0 : 2 });
    }
    // the keep
    const shaft = R * 0.5;
    at('drum8t', tower, 0, H * 0.05, 0, shaft, H * 0.6, shaft);
    const radiusAt = (y) => shaft * (1 - 0.15 * THREE.MathUtils.clamp((y / H - 0.05) / 0.6, 0, 1));
    const flat = Math.cos(Math.PI / 8);
    for (const y of [0.17, 0.33, 0.49]) at('drum8', towerTrim, 0, H * y, 0, radiusAt(H * y) * 1.045, H * 0.008, radiusAt(H * y) * 1.045);
    for (let i = 0; i < 8; i += 1) {
      const a = (i / 8) * Math.PI * 2 + Math.PI / 8;
      const x = Math.sin(a);
      const z = Math.cos(a);
      for (const [y0, h, r, w] of [[0.05, 0.22, 1.02, 0.13], [0.27, 0.18, 0.97, 0.1], [0.45, 0.2, 0.92, 0.075]]) at('box', towerDark, x * shaft * r, H * y0, z * shaft * r, R * w, H * h, R * w, a);
    }
    // the lancets: TIERS rows up the eight faces
    this.tierWindows = [];
    for (let tier = 0; tier < TIERS; tier += 1) {
      const y = 0.115 + tier * 0.0425;
      const r = radiusAt(H * y) * flat + 0.9;
      for (let face = 0; face < 8; face += 1) {
        const a = (face / 8) * Math.PI * 2;
        const side = 2 * radiusAt(H * y) * Math.sin(Math.PI / 8);
        for (const off of [-0.24, 0.24]) {
          const x = Math.sin(a) * r + Math.cos(a) * off * side;
          const z = Math.cos(a) * r - Math.sin(a) * off * side;
          this.tierWindows.push({ at: at('lancet', this.mat.lit, x, H * y, z, side * 0.19, H * 0.029, 1, a), tier });
        }
      }
    }
    // the gatehouse
    const gw = R * 0.5;
    at('box', tower, 0, H * 0.05, R * 0.62, gw, H * 0.1, R * 0.3);
    at('box', towerTrim, 0, H * 0.15, R * 0.62, gw * 1.1, H * 0.012, R * 0.34);
    for (let i = -2; i <= 2; i += 1) at('box', merlon, i * gw * 0.22, H * 0.162, R * 0.76, gw * 0.12, H * 0.022, R * 0.05);
    at('lancet', this.mat.hole, 0, H * 0.052, R * 0.772, gw * 0.42, H * 0.078, 1);
    // the machicolated gallery
    const top = radiusAt(H * 0.65);
    ring(top * 1.08, H * 0.618, 24, R * 0.055, H * 0.032, R * 0.14, towerDark);
    at('drum8', towerTrim, 0, H * 0.65, 0, R * 0.6, H * 0.028, R * 0.6);
    ring(R * 0.54, H * 0.678, 32, R * 0.056, H * 0.026, R * 0.045, merlon);
    // the upper drum
    at('drum8', tower, 0, H * 0.678, 0, R * 0.34, H * 0.098, R * 0.34);
    for (let face = 0; face < 8; face += 1) {
      const a = (face / 8) * Math.PI * 2;
      const r = R * 0.34 * flat + 0.9;
      this.turretWindows.push({ at: at('lancet', this.mat.lit, Math.sin(a) * r, H * 0.705, Math.cos(a) * r, R * 0.085, H * 0.052, 1, a), tier: TIERS - 1 });
    }
    at('drum8', towerTrim, 0, H * 0.776, 0, R * 0.44, H * 0.016, R * 0.44);
    ring(R * 0.41, H * 0.792, 24, R * 0.04, H * 0.016, R * 0.035, merlon);
    // the lantern
    for (let i = 0; i < 8; i += 1) {
      const a = (i / 8) * Math.PI * 2 + Math.PI / 8;
      at('box', towerTrim, Math.sin(a) * R * 0.32, H * 0.792, Math.cos(a) * R * 0.32, R * 0.05, H * 0.092, R * 0.05, a);
    }
    at('drum8', towerDark, 0, H * 0.884, 0, R * 0.39, H * 0.018, R * 0.39);
    at('cone8', slate, 0, H * 0.902, 0, R * 0.41, H * 0.13, R * 0.41);
    at('box', towerTrim, 0, H * 1.02, 0, 2, H * 0.05, 2);
    // the gauge: a slot up the front face, filled to the voice's memory in use
    const front = radiusAt(H * 0.3) * flat + 2.4;
    const from = H * 0.168;
    const span = H * 0.42;
    at('box', towerTrim, 0, from - 4, front - 2, R * 0.13, span + 8, 2.4);
    at('box', this.mat.channel, 0, from, front - 0.9, R * 0.082, span, 2);
    this.gauge = new THREE.Mesh(this.shared.box, new THREE.MeshBasicMaterial({ color: 0x9fd8ff, toneMapped: false }));
    this.gauge.position.set(g.x, from, g.z + front + 0.4);
    this.gauge.scale.set(R * 0.066, 0.01, 1.2);
    this.gaugeSpan = span;
    this.world.add(this.gauge);
    for (const q of [0.25, 0.5, 0.75, 1]) at('box', towerTrim, 0, from + span * q - 0.6, front + 0.2, R * 0.16, 1.6, 1.4);
    const meshes = bag.build(this.world);
    this.towerLit = meshes.get(`lancet|${this.mat.lit.uuid}`);
    this.crystal = new THREE.Mesh(new THREE.OctahedronGeometry(1, 0), new THREE.MeshBasicMaterial({ color: 0x1a2432, toneMapped: false }));
    this.crystal.position.set(g.x, H * 0.84, g.z);
    this.crystal.scale.set(R * 0.17, H * 0.04, R * 0.17);
    this.crystal.userData.own = true;
    this.world.add(this.crystal);
    // the flare round the lantern: how loud the call is, from as far off as the tower can be seen
    this.flare = new THREE.Sprite(new THREE.SpriteMaterial({ map: this.poolMap, transparent: true, depthWrite: false, depthTest: false, blending: THREE.AdditiveBlending, toneMapped: false, opacity: 0 }));
    this.flare.position.set(g.x, H * 0.84, g.z + R * 0.4);
    this.flare.renderOrder = 5;
    this.flare.userData.own = false;
    this.world.add(this.flare);
    this.voice.position.set(g.x, H * 0.86, g.z + R * 0.9);
    this.voice.distance = Math.max(this.size.w, this.size.h) * 0.9;
    this.lantern = new THREE.Vector3(g.x, H * 0.84, g.z);
    this.towerAt = { base: g, H, R, gauge: new THREE.Vector3(g.x, from + span, g.z + front), gaugeFoot: new THREE.Vector3(g.x, from, g.z + front) };
    this.sound({ spectrum: null, level: 0, who: 'voice', awake: false, muted: false, share: this.share ?? 0 });
  }

  /**
   * The tower's light: each row of lancets is a band of the live sound, teal for the voice and amber for him; a
   * call that is open and silent holds a low light; muted, or with no call, it is dark.
   */
  sound({ spectrum, level, who, awake, muted, share, voice = 0, user = 0 }) {
    if (!this.towerLit) return;
    this.share = share;
    const on = !muted;
    this.levels = on && !this.calm ? { voice, user } : { voice: 0, user: 0 };
    const color = new THREE.Color(who === 'user' ? COLORS.amber : COLORS.teal);
    const dark = new THREE.Color(0x141b27);
    const rest = awake && on ? new THREE.Color(0x27505a) : dark;
    const c = new THREE.Color();
    const value = (tier) => {
      if (!on || !spectrum) return 0;
      const n = spectrum.length;
      const a = Math.floor((tier / TIERS) * n * 0.8);
      const b = Math.max(a + 1, Math.floor(((tier + 1) / TIERS) * n * 0.8));
      let sum = 0;
      for (let i = a; i < b; i += 1) sum += spectrum[i];
      return Math.min(1, (sum / (b - a) / 255) * 1.5);
    };
    const tiers = Array.from({ length: TIERS }, (_, i) => value(i));
    const paint = (w) => {
      const v = tiers[w.tier];
      c.copy(rest).lerp(color, Math.min(1, v * 2.2));
      if (v > 0.45) c.lerp(new THREE.Color(0xffffff), Math.min(0.7, (v - 0.45) * 1.3));
      this.towerLit.setColorAt(w.at, c);
    };
    this.tierWindows.forEach(paint);
    this.turretWindows.forEach(paint);
    this.towerLit.instanceColor.needsUpdate = true;
    const l = on ? Math.min(1, level * 1.4) : 0;
    this.crystal.material.color.copy(rest).lerp(color, Math.min(1, l * 2));
    if (l > 0.55) this.crystal.material.color.lerp(new THREE.Color(0xffffff), l - 0.55);
    this.voice.color.copy(l > 0.02 ? color : rest);
    this.voice.intensity = on ? (awake ? 90 : 0) + l * 1900 : 0;
    this.flare.material.color.copy(l > 0.02 ? color : rest);
    this.flare.material.opacity = on ? Math.max(awake ? 0.18 : 0, Math.min(0.68, l * 0.9)) : 0;
    this.flare.scale.setScalar(this.towerAt.H * (this.calm ? 0.32 : 0.18 + l * 0.34));
    this.gauge.scale.y = Math.max(0.01, this.gaugeSpan * share);
    this.gauge.material.color.set(muted ? 0x3d4a5c : share > 0.8 ? COLORS.gold : 0x9fd8ff);
  }

  /** A line of light between the tower and a chat's house, running the way the words run. */
  message(chat, out) {
    const house = this.houses?.get(chat);
    if (!house) return false;
    const a = this.lantern.clone();
    const b = house.door.clone(); // it ends in that chat's window, not over its roof
    const span = a.distanceTo(b);
    const mid = a.clone().add(b).multiplyScalar(0.5);
    mid.y = Math.max(a.y, b.y) + Math.min(120, span * 0.18);
    const curve = out ? new THREE.QuadraticBezierCurve3(a, mid, b) : new THREE.QuadraticBezierCurve3(b, mid, a);
    const color = new THREE.Color(out ? COLORS.teal : COLORS.ivory);
    const material = new THREE.ShaderMaterial({
      transparent: true,
      depthTest: false,
      depthWrite: false,
      uniforms: { head: { value: this.calm ? 1 : 0 }, time: { value: 0 }, alpha: { value: 1 }, len: { value: curve.getLength() }, color: { value: color } },
      vertexShader: 'varying vec2 vUv; void main(){ vUv = uv; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0); }',
      fragmentShader: `uniform float head, time, alpha, len; uniform vec3 color; varying vec2 vUv;
        void main(){
          if (vUv.x > head) discard;
          float side = abs(fract(vUv.y * 2.0) - 0.5);
          float dash = step(fract((vUv.x * len + side * 9.0) / 22.0 - time * 2.0), 0.62);
          float lead = exp(-max(0.0, head - vUv.x) * len / 26.0) * step(head, 0.999);
          vec3 c = mix(color * (0.45 + 0.55 * dash), vec3(1.0), lead);
          gl_FragColor = vec4(c, alpha * (0.6 + 0.4 * dash + lead));
          #include <colorspace_fragment>
        }`,
    });
    const line = new THREE.Mesh(new THREE.TubeGeometry(curve, 96, 2.1, 8), material);
    line.renderOrder = 10;
    const tip = new THREE.Mesh(new THREE.ConeGeometry(6.5, 17, 12).translate(0, -8.5, 0), new THREE.MeshBasicMaterial({ color, transparent: true, depthTest: false, toneMapped: false }));
    tip.position.copy(curve.getPoint(1));
    tip.quaternion.setFromUnitVectors(new THREE.Vector3(0, 1, 0), curve.getTangent(1).normalize());
    tip.renderOrder = 11;
    tip.visible = this.calm;
    this.scene.add(line, tip);
    this.messages.push({ chat, out, line, tip, born: this.time });
    return true;
  }

  dropMessage({ line, tip }) {
    for (const m of [line, tip]) {
      this.scene.remove(m);
      m.geometry.dispose();
      m.material.dispose();
    }
  }

  draw(dt) {
    this.time += dt;
    this.paint(this.time);
    this.owed = Math.min(HEARD, this.owed + dt * 60);
    for (; this.owed >= 1; this.owed -= 1) {
      this.heard.copyWithin(4, 0, this.heard.length - 4);
      this.heard[0] = Math.min(255, this.levels.voice * 340);
      this.heard[1] = Math.min(255, this.levels.user * 340);
      this.heardMap.needsUpdate = true;
    }
    for (let i = this.messages.length - 1; i >= 0; i -= 1) {
      const m = this.messages[i];
      const age = this.time - m.born;
      if (age > 10) {
        this.dropMessage(m);
        this.messages.splice(i, 1);
        continue;
      }
      const head = this.calm ? 1 : Math.min(1, age / 0.9);
      const alpha = age < 8 ? 1 : Math.max(0, 1 - (age - 8) / 2);
      m.line.material.uniforms.head.value = head;
      m.line.material.uniforms.time.value = this.calm ? 0 : age;
      m.line.material.uniforms.alpha.value = alpha;
      m.tip.visible = head >= 1;
      m.tip.material.opacity = alpha;
    }
    this.renderer.render(this.scene, this.camera);
  }
}

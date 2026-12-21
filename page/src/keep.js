// The Keep: the voice itself, a tower built of particles that the two voices' spectra shape.
// Low frequencies move its foot, high ones its crown; the owner's voice colours it amber,
// the voice's own teal. Silent, it holds its shape as embers.

import * as THREE from 'three';

export const KEEP_HEIGHT = 11.5;
export const BANDS = 64;

const VERT = /* glsl */ `
attribute vec3 aSeed;            // start height, start angle, a random number
uniform float uTime, uAlive, uBusy, uPx, uHeight, uFold;
uniform sampler2D uSpec;         // row 0 the owner's spectrum, row 1 the voice's
varying vec3 vCol;
varying float vA;

float profile(float h) {
  float foot = 1.0 + 0.7 * pow(1.0 - smoothstep(0.0, 0.2, h), 2.0);
  float shaft = 1.0 - 0.14 * smoothstep(0.24, 0.78, h);
  float crown = 0.42 * smoothstep(0.80, 0.84, h);
  return foot * shaft + crown;
}

void main() {
  float rnd = aSeed.z;
  float inner = step(0.86, rnd);                       // one particle in seven burns inside
  float rise = (0.006 + 0.03 * rnd) * (0.35 + uAlive + 2.0 * uBusy);
  float h = fract(aSeed.x + uTime * rise);
  float th = aSeed.y + uTime * (0.04 + 0.5 * uBusy) * (rnd - 0.35);
  float sU = texture2D(uSpec, vec2(h * 0.92 + 0.02, 0.25)).r;
  float sV = texture2D(uSpec, vec2(h * 0.92 + 0.02, 0.75)).r;
  float r = profile(h) * 1.05;
  r = mix(r, r * (0.12 + 0.5 * rnd), inner);
  float push = (sV * 1.5 + sU * 1.2) * (0.35 + rnd);
  r += push * (1.0 - 0.6 * inner);
  r *= 1.0 - 0.75 * uFold * sin(3.14159 * h);          // a wake re-given: the Keep folds and relights
  float wall = step(0.84, h) * (1.0 - inner);
  float merlon = step(0.0, sin(th * 9.0));             // battlements stand still while particles pass
  vec3 p = vec3(cos(th) * r, h * uHeight, sin(th) * r);
  vec4 mv = modelViewMatrix * vec4(p, 1.0);
  gl_Position = projectionMatrix * mv;

  vec3 ember = vec3(0.16, 0.30, 0.42);
  vec3 teal = vec3(0.18, 0.95, 0.84);
  vec3 amber = vec3(1.0, 0.66, 0.22);
  vec3 col = mix(ember, vec3(0.2, 0.55, 0.62), 0.6 * uAlive) * (0.35 + 0.65 * uAlive);
  col = mix(col, teal, clamp(sV * 2.4, 0.0, 1.0));
  col = mix(col, amber, clamp(sU * 2.4, 0.0, 1.0));
  col += inner * (teal * sV + amber * sU) * 1.6;
  col += vec3(0.55, 0.85, 1.0) * uBusy * 0.25 * step(0.97, fract(rnd * 7.0 + uTime * 0.6));
  vCol = col;
  float fade = smoothstep(0.0, 0.03, h) * (1.0 - smoothstep(0.96, 1.0, h));
  vA = fade * (0.5 + 0.4 * rnd) * mix(1.0, merlon, wall) * (0.5 + 0.7 * uAlive + 0.8 * push);
  gl_PointSize = uPx * (0.9 + 1.5 * rnd + 3.5 * push) * (30.0 / -mv.z);
}`;

const FRAG = /* glsl */ `
varying vec3 vCol;
varying float vA;
void main() {
  float d = length(gl_PointCoord - 0.5);
  float a = smoothstep(0.5, 0.05, d) * vA;
  gl_FragColor = vec4(vCol * a, a);
}`;

const SHAFT_FRAG = /* glsl */ `
uniform float uVoice, uUser, uTime;
varying vec2 vUv;
void main() {
  float x = abs(vUv.x - 0.5) * 2.0;
  float core = pow(clamp(1.0 - x, 0.0, 1.0), 5.0);
  float up = pow(clamp(1.0 - vUv.y, 0.0, 1.0), 1.6);
  float flick = 0.85 + 0.15 * sin(uTime * 23.0 + vUv.y * 40.0);
  vec3 col = vec3(0.18, 0.95, 0.84) * uVoice + vec3(1.0, 0.66, 0.22) * uUser * 0.6;
  float a = core * up * flick * smoothstep(0.0, 0.1, vUv.y);
  gl_FragColor = vec4(col * a, a);
}`;

export class Keep {
  constructor(count = 42000) {
    this.group = new THREE.Group();
    const seed = new Float32Array(count * 3);
    for (let i = 0; i < count; i += 1) {
      seed[i * 3] = Math.random();
      seed[i * 3 + 1] = Math.random() * Math.PI * 2;
      seed[i * 3 + 2] = Math.random();
    }
    const geo = new THREE.BufferGeometry();
    geo.setAttribute('position', new THREE.BufferAttribute(new Float32Array(count * 3), 3));
    geo.setAttribute('aSeed', new THREE.BufferAttribute(seed, 3));
    geo.boundingSphere = new THREE.Sphere(new THREE.Vector3(0, KEEP_HEIGHT / 2, 0), KEEP_HEIGHT);

    this.bytes = new Uint8Array(BANDS * 2);
    this.spec = new THREE.DataTexture(this.bytes, BANDS, 2, THREE.RedFormat, THREE.UnsignedByteType);
    this.spec.magFilter = THREE.LinearFilter;
    this.spec.minFilter = THREE.LinearFilter;
    this.spec.needsUpdate = true;

    this.uniforms = {
      uTime: { value: 0 },
      uAlive: { value: 0 },
      uBusy: { value: 0 },
      uFold: { value: 0 },
      uPx: { value: 1 },
      uHeight: { value: KEEP_HEIGHT },
      uSpec: { value: this.spec },
    };
    this.points = new THREE.Points(
      geo,
      new THREE.ShaderMaterial({
        uniforms: this.uniforms,
        vertexShader: VERT,
        fragmentShader: FRAG,
        transparent: true,
        depthWrite: false,
        blending: THREE.AdditiveBlending,
      }),
    );
    this.group.add(this.points);

    // The shaft of light above the crown: as tall and bright as the voice is loud.
    this.shaftUniforms = { uVoice: { value: 0 }, uUser: { value: 0 }, uTime: this.uniforms.uTime };
    const shaftGeo = new THREE.PlaneGeometry(1.6, 1);
    shaftGeo.translate(0, 0.5, 0);
    this.shaft = new THREE.Mesh(
      shaftGeo,
      new THREE.ShaderMaterial({
        uniforms: this.shaftUniforms,
        vertexShader: 'varying vec2 vUv; void main(){ vUv = uv; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0); }',
        fragmentShader: SHAFT_FRAG,
        transparent: true,
        depthWrite: false,
        blending: THREE.AdditiveBlending,
        side: THREE.DoubleSide,
      }),
    );
    this.shaft.position.y = KEEP_HEIGHT * 0.9;
    this.group.add(this.shaft);
    this.alive = 0;
    this.busy = 0;
    this.fold = 0;
    this.level = { user: 0, voice: 0 };
  }

  // A wake was re-given to the voice: one fold of the Keep.
  refold() {
    this.fold = 1;
  }

  // `signal`: {user, voice: Uint8Array(BANDS), userLevel, voiceLevel}; `alive` 0 (no call) to 1; `busy` deeds running.
  update(time, dt, signal, alive, busy, camera, px) {
    this.bytes.set(signal.user, 0);
    this.bytes.set(signal.voice, BANDS);
    this.spec.needsUpdate = true;
    const ease = 1 - Math.exp(-dt * 4);
    this.alive += (alive - this.alive) * ease;
    this.busy += ((busy ? 1 : 0) - this.busy) * ease;
    this.fold *= Math.exp(-dt * 1.6);
    this.level.user += (signal.userLevel - this.level.user) * (1 - Math.exp(-dt * 12));
    this.level.voice += (signal.voiceLevel - this.level.voice) * (1 - Math.exp(-dt * 12));
    const u = this.uniforms;
    u.uTime.value = time;
    u.uAlive.value = this.alive;
    u.uBusy.value = this.busy;
    u.uFold.value = this.fold;
    u.uPx.value = px;
    this.shaftUniforms.uVoice.value = this.level.voice * 1.6;
    this.shaftUniforms.uUser.value = this.level.user * 1.6;
    this.shaft.scale.y = 1.5 + 9 * Math.max(this.level.voice, this.level.user * 0.6);
    this.shaft.quaternion.copy(camera.quaternion);
    this.shaft.visible = this.level.voice + this.level.user > 0.01;
  }
}

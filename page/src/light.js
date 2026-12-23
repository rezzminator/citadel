// light.js: the page's one material. The world is a list of rectangles, painted in order: earth, the air
// cut out of it, lamps. Light is never drawn: it is worked out for every frame by radiance cascades (a 2D
// global illumination), so every glow, shadow and colour on the page comes from a lamp that stands for
// something. Light(canvas) throws when the browser cannot do it; flat.js then paints the same list plainly.

/** What a rectangle is made of. An AIR's level is the most light it shows (0 = all of it), a LAMP's and a SPARK's how strongly it shines. */
export const EARTH = 0, AIR = 1, LAMP = 2, SKY = 3, STONE = 4, SPARK = 5

/** How many sparks can shine at once: lights that move, each lit exactly, with its own shadows. */
export const SPARKS = 16

/** Numbers per rectangle: x y w h, then red green blue radius, then kind and its level. */
export const STRIDE = 10

const TEXELS = 600_000   // the light is worked out on at most this many texels, whatever the screen
const CASCADES = 7
const TILE = 2 ** CASCADES // the light's grid is a multiple of this, so every cascade divides it evenly
const REACH = 3          // the first cascade's rays are this many texels long
const FAN = 4            // and it keeps this many directions, each the mean of two rays
const OPEN = 64          // no distance is known past this many texels: a ray over open air just steps again

const HEAD = `#version 300 es
precision highp float; precision highp int; precision highp sampler2D;
`

const RECT_VS = `${HEAD}
layout(location=0) in vec4 box;
layout(location=1) in vec4 look;
layout(location=2) in vec2 what;
uniform vec2 span;
uniform float margin, turn;
out vec2 at; flat out vec4 b; flat out vec4 l; flat out vec2 k;
void main() {
  vec2 c = vec2(gl_VertexID & 1, gl_VertexID >> 1);
  at = box.xy - margin + c * (box.zw + 2. * margin);
  b = box; l = look; k = what;
  gl_Position = vec4(at / span * 2. - 1., 0, 1);
  gl_Position.y *= turn;
}`

const COVER = `
float cover(vec2 p, vec4 b, float r, float q) {
  vec2 o = clamp(min(p + q * .5, b.xy + b.zw) - max(p - q * .5, b.xy), 0., q) / q;
  float c = o.x * o.y;
  if (r > 0.) {
    vec2 h = b.zw * .5, d = abs(p - b.xy - h) - h + r;
    float s = length(max(d, 0.)) + min(max(d.x, d.y), 0.) - r;
    c = min(c, clamp(.5 - s / q, 0., 1.));
  }
  return c;
}`

const WORLD_FS = `${HEAD}
in vec2 at; flat in vec4 b; flat in vec4 l; flat in vec2 k;
uniform float pixel;
layout(location=0) out vec4 lamp; layout(location=1) out vec4 body;
${COVER}
void main() {
  float c = cover(at, b, l.a, pixel);
  int kind = int(k.x + .5);
  if (kind == ${SPARK}) discard;
  bool solid = kind == ${EARTH} || kind == ${LAMP} || kind == ${STONE};
  lamp = vec4(kind == ${LAMP} ? l.rgb * k.y * c : vec3(0), c);
  body = vec4(solid ? c : 0., kind == ${LAMP} ? 0. : (kind == ${STONE} ? .75 : 1.) * c, 0, c);
}`

const FULL_VS = `${HEAD}
void main() { gl_Position = vec4(vec2(gl_VertexID & 1, gl_VertexID >> 1) * 4. - 1., 0, 1); }`

const SEED_FS = `${HEAD}
uniform sampler2D body;
out vec2 o;
void main() { o = texelFetch(body, ivec2(gl_FragCoord.xy), 0).r > .22 ? gl_FragCoord.xy : vec2(-9e3); }`

const FLOOD_FS = `${HEAD}
uniform sampler2D seed; uniform int hop; uniform ivec2 size;
out vec2 o;
void main() {
  ivec2 p = ivec2(gl_FragCoord.xy);
  float best = 1e12; o = vec2(-9e3);
  for (int y = -1; y <= 1; y++) for (int x = -1; x <= 1; x++) {
    ivec2 q = p + ivec2(x, y) * hop;
    if (any(lessThan(q, ivec2(0))) || any(greaterThanEqual(q, size))) continue;
    vec2 s = texelFetch(seed, q, 0).rg, d = s - gl_FragCoord.xy;
    float e = dot(d, d);
    if (e < best) { best = e; o = s; }
  }
}`

const SPAN_FS = `${HEAD}
uniform sampler2D seed;
out float o;
void main() { o = min(distance(texelFetch(seed, ivec2(gl_FragCoord.xy), 0).rg, gl_FragCoord.xy), ${OPEN}.); }`

const CAST_FS = `${HEAD}
uniform sampler2D dist, lamp, body, upper, before;
uniform ivec2 size; uniform int level, last; uniform float bounce;
uniform vec3 zenith, horizon, sun; uniform vec3 aim; // aim: the sun's direction and how wide it is
out vec4 o;
const float TAU = 6.28318530718;

vec3 heaven(vec2 d) {
  float up = -d.y;
  if (up <= 0.) return vec3(0);
  vec3 c = mix(horizon, zenith, smoothstep(0., .75, up)) * smoothstep(0., .08, up);
  float off = acos(clamp(dot(d, aim.xy), -1., 1.)) / aim.z;
  return c + sun * exp(-off * off);
}

vec4 ray(vec2 a, vec2 to) {
  vec2 d = to - a; float far = length(d); d /= far;
  float t = 0.;
  for (int i = 0; i < 48; i++) {
    vec2 p = a + d * t;
    if (any(lessThan(p, vec2(0))) || any(greaterThanEqual(p, vec2(size)))) break;
    float s = textureLod(dist, p / vec2(size), 0.).r;
    if (s < .75) {
      ivec2 q = ivec2(p);
      vec3 c = texelFetch(lamp, q, 0).rgb;
      vec4 b = textureLod(before, (p - d * 2.) / vec2(size), 0.);
      return vec4(c + bounce * texelFetch(body, q, 0).g * b.rgb / max(b.a, .05), 0);
    }
    t += s;
    if (t >= far) break;
  }
  return vec4(0, 0, 0, 1);
}

// Cascade n keeps FAN * 2^n directions for every probe, probes 2^(n+1) texels apart, its rays REACH * 2^n long:
// twice as far, twice as fine, on a quarter of the probes, so each cascade costs half the one below it.
void main() {
  ivec2 f = ivec2(gl_FragCoord.xy), probes = size >> (level + 1), tile = f / probes, probe = f % probes;
  int wide = 2 << level, side = wide * 2, k = (tile.x + tile.y * wide) * 2;
  float n = float((${FAN} << level) * 2), gap = float(wide), len = float(1 << level);
  float from = ${REACH.toFixed(1)} * (len - 1.), to = level == last ? 9e3 : ${REACH.toFixed(1)} * (2. * len - 1.);
  vec2 at = (vec2(probe) + .5) * gap, pu = (vec2(probe) + .5) * .5 - .5, w = pu - floor(pu);
  ivec2 lo = ivec2(floor(pu)), up = probes / 2;
  vec3 sum = vec3(0);
  for (int j = 0; j < 2; j++) {
    float a = (float(k + j) + .5) * TAU / n; vec2 d = vec2(cos(a), sin(a));
    if (level == last) {
      vec4 r = ray(at + d * from, at + d * to);
      sum += r.rgb + r.a * heaven(d);
      continue;
    }
    ivec2 base = ivec2((k + j) % side, (k + j) / side) * up;
    for (int c = 0; c < 4; c++) {
      ivec2 s = ivec2(c & 1, c >> 1), q = clamp(lo + s, ivec2(0), up - 1);
      float part = (s.x == 1 ? w.x : 1. - w.x) * (s.y == 1 ? w.y : 1. - w.y);
      vec4 r = ray(at + d * from, (vec2(q) + .5) * gap * 2. + d * to);
      if (r.a > 0.) r.rgb += texelFetch(upper, base + q, 0).rgb;
      sum += r.rgb * part;
    }
  }
  o = vec4(sum * .5, 1);
}`

const GATHER_FS = `${HEAD}
uniform sampler2D rays, body, dist; uniform ivec2 size;
uniform int count; uniform vec4 spot[${SPARKS}]; uniform vec3 glow[${SPARKS}];
out vec4 o;

// How much of a spark of radius r, far away at to, a point sees: what stands nearest to the line hides the rest.
float seen(vec2 p, vec2 d, float far, float r) {
  float t = 1., open = 1.;
  for (int i = 0; i < 40; i++) {
    if (t >= far - r) return open;
    float s = textureLod(dist, (p + d * t) / vec2(size), 0.).r;
    if (s < .6 && t > 2.) return 0.;
    open = min(open, max(s - .6, 0.) * far / (r * t));
    t += max(s * .9, .6);
  }
  return 0.;
}

void main() {
  ivec2 p = ivec2(gl_FragCoord.xy), n = size / 2;
  vec3 c = vec3(0); float air = 0.;
  for (int i = 0; i < ${FAN}; i++) c += texelFetch(rays, p + ivec2(i & 1, i >> 1) * n, 0).rgb;
  for (int i = 0; i < 4; i++) air += 1. - texelFetch(body, p * 2 + ivec2(i & 1, i >> 1), 0).r;
  c /= ${FAN}.;
  air = max(air * air * .0625, 1e-3);
  vec2 at = gl_FragCoord.xy * 2.;
  if (air > .1) for (int i = 0; i < count; i++) {
    vec2 d = spot[i].xy - at; float far = max(length(d), 1e-3), r = spot[i].z;
    float v = seen(at, d / far, far, r);
    c += glow[i] * v * v * (3. - 2. * v) * min(r / (3.1416 * far), .5);
  }
  o = vec4(c * air, air);
}`

const SEEN = `
uniform sampler2D flux; uniform vec2 lit; uniform float gain;
vec4 cubic(vec2 uv) {
  vec2 n = vec2(textureSize(flux, 0)), p = uv * n - .5, f = fract(p); p = floor(p);
  vec2 f2 = f * f, f3 = f2 * f;
  vec2 w0 = (1. - f) * (1. - f) * (1. - f) / 6., w1 = (4. - 6. * f2 + 3. * f3) / 6., w3 = f3 / 6., w2 = 1. - w0 - w1 - w3;
  vec2 a = w0 + w1, b = w2 + w3, x = (p - .5 + w1 / a) / n, y = (p + 1.5 + w3 / b) / n;
  return (textureLod(flux, vec2(x.x, x.y), 0.) * a.x + textureLod(flux, vec2(y.x, x.y), 0.) * b.x) * a.y
       + (textureLod(flux, vec2(x.x, y.y), 0.) * a.x + textureLod(flux, vec2(y.x, y.y), 0.) * b.x) * b.y;
}
vec3 near(vec2 uv) { vec4 c = cubic(uv); return c.rgb / max(c.a, 1e-3); }
vec3 around(vec2 uv, float lod) { vec4 c = textureLod(flux, uv, lod); return c.rgb / max(c.a, 1e-3); }
vec3 film(vec3 c) {
  c *= gain;
  c = c * (2.51 * c + .03) / (c * (2.43 * c + .59) + .14);
  return pow(clamp(c, 0., 1.), vec3(1. / 2.2));
}
float speck(vec2 p) { return fract(52.9829189 * fract(dot(p, vec2(.06711056, .00583715)))); }
vec3 out8(vec3 c) { return film(c) + (speck(gl_FragCoord.xy) - .5) / 255. * 1.5; }`

const SHOW_FS = `${HEAD}
in vec2 at; flat in vec4 b; flat in vec4 l; flat in vec2 k;
uniform float pixel; uniform vec3 high, low, soil; uniform float ground, haze;
out vec4 o;
${COVER}
${SEEN}
void main() {
  float c = cover(at, b, l.a, pixel);
  if (c <= 0.) discard;
  int kind = int(k.x + .5);
  vec2 uv = at * lit;
  vec3 v;
  if (kind == ${SKY}) {
    float y = clamp(at.y / ground, 0., 1.);
    v = mix(high, low, y * y * y) + near(uv) * vec3(.34, .36, .40) * haze;
  } else if (kind == ${AIR}) {
    v = soil * 1.6 + near(uv) * l.rgb;
    // A hall's air never outshines the names in it: past half its cap the light only deepens in colour.
    if (k.y > 0.) { float top = max(v.r, max(v.g, v.b)); v *= k.y * (1. - exp(-top / k.y)) / max(top, 1e-4); }
  } else if (kind == ${LAMP} || kind == ${SPARK}) {
    // A lamp keeps its colour however strongly it shines; only its core turns a little white.
    float top = max(l.r, max(l.g, l.b)), hot = top * k.y * 1.4;
    v = l.rgb / max(top, 1e-4) * min(hot, .9) + vec3(.10) * max(0., log(max(hot, 1.)));
    if (kind == ${SPARK}) { o = vec4(film(v) * c, 0); return; } // light in the air: it adds to what is behind it
    v += near(uv) * .1;
  } else {
    vec4 e = textureLod(flux, uv, 1.6), g = textureLod(flux, uv, 3.4);
    vec3 skin = e.rgb / max(e.a, 1e-3) * smoothstep(0.02, .7, e.a) * .95 + g.rgb / max(g.a, 1e-3) * smoothstep(0., .8, g.a) * .10;
    // Strata: barely there, so the ground reads as ground.
    float bed = kind == ${STONE} ? 0. : sin(at.y * .05 + 3. * sin(at.x * .0021 + at.y * .004) + 1.6 * sin(at.x * .0007 - at.y * .011));
    v = (kind == ${STONE} ? l.rgb : soil * (1. + .22 * bed)) + skin * (kind == ${STONE} ? vec3(1.1) : vec3(.62, .55, .48));
  }
  o = vec4(out8(v), 1) * c;
}`

const TEXT_FS = `${HEAD}
uniform sampler2D ink; uniform vec2 canvas; uniform float dpr;
out vec4 o;
${SEEN}
void main() {
  vec2 px = vec2(gl_FragCoord.x, canvas.y - gl_FragCoord.y);
  ivec2 t = ivec2(px);
  vec4 m = texelFetch(ink, t, 0);
  if (m.r + m.g + m.b <= 0.) discard;
  vec2 uv = px / dpr * lit;
  vec3 f = near(uv);
  if (m.g > 0.) {
    float e = 2. / 512.;
    vec3 w = vec3(.3, .6, .1);
    vec2 slope = vec2(dot(around(uv + vec2(e, 0), 2.) - around(uv - vec2(e, 0), 2.), w), dot(around(uv + vec2(0, e), 2.) - around(uv - vec2(0, e), 2.), w));
    slope /= length(slope) + 2e-3;
    ivec2 s = ivec2(round(slope * max(1., dpr)));
    float edge = m.g - texelFetch(ink, t + s, 0).g;
    vec3 v = f * (.55 + 1.6 * edge) + vec3(.15, .138, .124);
    o = vec4(out8(v), 1) * m.g;
    return;
  }
  vec3 v = vec3(.80, .75, .68) * (.68 * m.r + min(dot(f, vec3(.33)), .5)) + min(f, vec3(.6)) * .4;
  o = vec4(out8(v), 1) * max(m.r, m.b);
}`

const WHOLE = new Set(['hop', 'level', 'last', 'count'])

export class Light {
  constructor(canvas) {
    this.canvas = canvas
    const gl = this.gl = canvas.getContext('webgl2', { alpha: false, antialias: false, depth: false, stencil: false, powerPreference: 'high-performance', preserveDrawingBuffer: false })
    if (!gl) throw new Error('This browser has no WebGL2.')
    if (!gl.getExtension('EXT_color_buffer_float')) throw new Error('This browser cannot keep light in textures.')
    if ('drawingBufferColorSpace' in gl) gl.drawingBufferColorSpace = 'display-p3'
    this.programs = {
      world: this.program(RECT_VS, WORLD_FS), seed: this.program(FULL_VS, SEED_FS), flood: this.program(FULL_VS, FLOOD_FS),
      span: this.program(FULL_VS, SPAN_FS), cast: this.program(FULL_VS, CAST_FS), gather: this.program(FULL_VS, GATHER_FS),
      show: this.program(RECT_VS, SHOW_FS), text: this.program(FULL_VS, TEXT_FS),
    }
    this.empty = gl.createVertexArray()
    this.rects = gl.createVertexArray()
    this.buffer = gl.createBuffer()
    gl.bindVertexArray(this.rects)
    gl.bindBuffer(gl.ARRAY_BUFFER, this.buffer)
    for (const [slot, size, offset] of [[0, 4, 0], [1, 4, 16], [2, 2, 32]]) {
      gl.enableVertexAttribArray(slot)
      gl.vertexAttribPointer(slot, size, gl.FLOAT, false, STRIDE * 4, offset)
      gl.vertexAttribDivisor(slot, 1)
    }
    gl.bindVertexArray(null)
    this.ink = this.texture(1, 1, gl.RGBA8, gl.NEAREST)
    this.targets = []
  }

  program(vs, fs) {
    const gl = this.gl, p = gl.createProgram()
    for (const [type, text] of [[gl.VERTEX_SHADER, vs], [gl.FRAGMENT_SHADER, fs]]) {
      const s = gl.createShader(type)
      gl.shaderSource(s, text)
      gl.compileShader(s)
      if (!gl.getShaderParameter(s, gl.COMPILE_STATUS) && !gl.isContextLost()) throw new Error(`The light's shader does not compile: ${gl.getShaderInfoLog(s)}`)
      gl.attachShader(p, s)
    }
    gl.linkProgram(p)
    if (!gl.getProgramParameter(p, gl.LINK_STATUS) && !gl.isContextLost()) throw new Error(`The light's program does not link: ${gl.getProgramInfoLog(p)}`)
    const at = {}
    for (let i = 0, n = gl.getProgramParameter(p, gl.ACTIVE_UNIFORMS) ?? 0; i < n; i++) {
      const u = gl.getActiveUniform(p, i)
      at[u.name] = gl.getUniformLocation(p, u.name)
    }
    return { p, at }
  }

  texture(w, h, inner, filter, levels = 1) {
    const gl = this.gl, t = gl.createTexture()
    gl.bindTexture(gl.TEXTURE_2D, t)
    gl.texStorage2D(gl.TEXTURE_2D, levels, inner, w, h)
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, levels > 1 ? gl.LINEAR_MIPMAP_LINEAR : filter)
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, filter)
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE)
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE)
    return t
  }

  target(w, h, inner, filter, levels = 1, second = null) {
    const gl = this.gl, f = gl.createFramebuffer(), out = { f, w, h, levels }
    out.t = this.texture(w, h, inner, filter, levels)
    gl.bindFramebuffer(gl.FRAMEBUFFER, f)
    gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, out.t, 0)
    if (second) {
      out.t2 = this.texture(w, h, second, filter)
      gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT1, gl.TEXTURE_2D, out.t2, 0)
      gl.drawBuffers([gl.COLOR_ATTACHMENT0, gl.COLOR_ATTACHMENT1])
    }
    this.targets.push(out)
    return out
  }

  /** The stage's size in CSS pixels and how many device pixels each of them is. */
  resize(width, height, dpr, texels = TEXELS) {
    const gl = this.gl
    this.width = width; this.height = height; this.dpr = dpr
    this.canvas.width = Math.round(width * dpr)
    this.canvas.height = Math.round(height * dpr)
    for (const t of this.targets) { gl.deleteFramebuffer(t.f); gl.deleteTexture(t.t); if (t.t2) gl.deleteTexture(t.t2) }
    this.targets = []
    this.scale = Math.min(1, Math.sqrt(texels / (width * height)))
    const w = this.w = Math.ceil(width * this.scale / TILE) * TILE, h = this.h = Math.ceil(height * this.scale / TILE) * TILE
    this.world = this.target(w, h, gl.RGBA16F, gl.NEAREST, 1, gl.RGBA8)
    this.seeds = [this.target(w, h, gl.RG32F, gl.NEAREST), this.target(w, h, gl.RG32F, gl.NEAREST)]
    this.dist = this.target(w, h, gl.R16F, gl.LINEAR)
    this.rays = [0, 1].map(() => this.target(w, h * FAN / 4, gl.RGBA16F, gl.NEAREST))
    const levels = Math.floor(Math.log2(Math.min(w, h) / 2)) + 1
    this.flux = [0, 1].map(() => this.target(w / 2, h / 2, gl.RGBA16F, gl.LINEAR, levels))
    for (const f of this.flux) {
      gl.bindFramebuffer(gl.FRAMEBUFFER, f.f)
      gl.clearColor(0, 0, 0, 1)
      gl.clear(gl.COLOR_BUFFER_BIT)
      gl.bindTexture(gl.TEXTURE_2D, f.t)
      gl.generateMipmap(gl.TEXTURE_2D)
    }
    this.inked = false
  }

  use(name, target, set) {
    const gl = this.gl, { p, at } = this.programs[name]
    gl.useProgram(p)
    gl.bindFramebuffer(gl.FRAMEBUFFER, target?.f ?? null)
    gl.viewport(0, 0, target?.w ?? this.canvas.width, target?.h ?? this.canvas.height)
    let unit = 0
    for (const [key, v] of Object.entries(set)) {
      const u = at[key]
      if (u === undefined) continue
      if (v instanceof WebGLTexture) { gl.activeTexture(gl.TEXTURE0 + unit); gl.bindTexture(gl.TEXTURE_2D, v); gl.uniform1i(u, unit++) }
      else if (typeof v === 'number') WHOLE.has(key) ? gl.uniform1i(u, v) : gl.uniform1f(u, v)
      else if (key === 'size') gl.uniform2i(u, v[0], v[1])
      else gl[`uniform${v.length}f`](u, ...v)
    }
  }

  full() { this.gl.bindVertexArray(this.empty); this.gl.drawArrays(this.gl.TRIANGLES, 0, 3) }

  boxes(count) { this.gl.bindVertexArray(this.rects); this.gl.drawArraysInstanced(this.gl.TRIANGLE_STRIP, 0, 4, count) }

  /**
   * One frame. `list` holds `count` rectangles, `sky` its colours, `sparks` the lights that move
   * ([{x, y, r, color}], at most SPARKS), `ink` the words (a canvas, only when it changed).
   */
  frame(list, count, sky, sparks, ink = null) {
    const gl = this.gl, size = [this.w, this.h], span = [this.w / this.scale, this.h / this.scale]
    gl.bindBuffer(gl.ARRAY_BUFFER, this.buffer)
    gl.bufferData(gl.ARRAY_BUFFER, list, gl.DYNAMIC_DRAW, 0, count * STRIDE)

    gl.enable(gl.BLEND)
    gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA)
    this.use('world', this.world, { span, margin: 2 / this.scale, turn: 1, pixel: 1 / this.scale })
    gl.clearColor(0, 0, 0, 0)
    gl.clear(gl.COLOR_BUFFER_BIT)
    this.boxes(count)
    gl.disable(gl.BLEND)

    let [a, b] = this.seeds
    this.use('seed', a, { body: this.world.t2 })
    this.full()
    for (let hop = OPEN / 2; hop >= 1; hop >>= 1) {
      this.use('flood', b, { seed: a.t, hop, size })
      this.full();
      [a, b] = [b, a]
    }
    this.use('span', this.dist, { seed: a.t })
    this.full()

    let [now, up] = this.rays
    const before = this.flux[0]
    for (let level = CASCADES - 1; level >= 0; level--) {
      this.use('cast', { ...now, h: now.h >> level }, {
        dist: this.dist.t, lamp: this.world.t, body: this.world.t2, upper: up.t, before: before.t, size, level, last: CASCADES - 1,
        bounce: sky.bounce ?? .6, zenith: sky.zenith, horizon: sky.horizon, sun: sky.sun, aim: sky.aim,
      })
      this.full();
      [now, up] = [up, now]
    }
    const flux = this.flux[1]
    const spot = new Float32Array(SPARKS * 4), glow = new Float32Array(SPARKS * 3), lit = Math.min(SPARKS, sparks.length)
    for (let i = 0; i < lit; i++) {
      const { x, y, r, color } = sparks[i]
      spot.set([x * this.scale, y * this.scale, Math.max(2.5, r * this.scale)], i * 4)
      glow.set(color, i * 3)
    }
    this.use('gather', flux, { rays: up.t, body: this.world.t2, dist: this.dist.t, size, count: lit })
    gl.uniform4fv(this.programs.gather.at['spot[0]'], spot)
    gl.uniform3fv(this.programs.gather.at['glow[0]'], glow)
    this.full()
    gl.activeTexture(gl.TEXTURE0)
    gl.bindTexture(gl.TEXTURE_2D, flux.t)
    gl.generateMipmap(gl.TEXTURE_2D)
    this.flux.reverse()

    if (ink) {
      if (!this.inked || this.inkW !== ink.width || this.inkH !== ink.height) {
        gl.deleteTexture(this.ink)
        this.ink = this.texture(ink.width, ink.height, gl.RGBA8, gl.NEAREST)
        this.inkW = ink.width; this.inkH = ink.height; this.inked = true
      }
      gl.bindTexture(gl.TEXTURE_2D, this.ink)
      gl.pixelStorei(gl.UNPACK_PREMULTIPLY_ALPHA_WEBGL, true)
      gl.texSubImage2D(gl.TEXTURE_2D, 0, 0, 0, gl.RGBA, gl.UNSIGNED_BYTE, ink)
    }

    gl.enable(gl.BLEND)
    const seen = { flux: flux.t, lit: [1 / span[0], 1 / span[1]], gain: sky.gain ?? 1 }
    this.use('show', null, { span: [this.width, this.height], margin: 1, turn: -1, pixel: 1 / this.dpr, high: sky.high, low: sky.low, soil: sky.soil, ground: sky.ground, haze: sky.haze, ...seen })
    this.boxes(count)
    if (this.inked) {
      this.use('text', null, { ink: this.ink, canvas: [this.canvas.width, this.canvas.height], dpr: this.dpr, ...seen })
      this.full()
    }
    gl.disable(gl.BLEND)
  }
}

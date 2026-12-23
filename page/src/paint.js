// The painter: textured and glowing quads on one WebGL canvas. It knows pictures and light, nothing of chats.

const VERT = `#version 300 es
in vec2 a; uniform vec4 box; uniform vec4 uvb; uniform vec2 view; uniform float turn; out vec2 uv; out vec2 q;
void main(){ q=a; uv=mix(uvb.xy,uvb.zw,a); vec2 p=box.xy+a*box.zw;
  gl_Position=vec4(p/view*2.-1.,0.,1.); gl_Position.y*=-1.; }`;

const NOISE = `
float hash(vec2 p){ p=fract(p*vec2(123.34,456.21)); p+=dot(p,p+45.32); return fract(p.x*p.y); }
float noise(vec2 p){ vec2 i=floor(p),f=fract(p); f=f*f*(3.-2.*f);
  return mix(mix(hash(i),hash(i+vec2(1,0)),f.x),mix(hash(i+vec2(0,1)),hash(i+vec2(1,1)),f.x),f.y); }
float fbm(vec2 p){ return noise(p)*.55+noise(p*2.1+7.)*.3+noise(p*4.3+3.)*.15; }`;

const HEAD = `#version 300 es
precision highp float; in vec2 uv; in vec2 q; out vec4 o; uniform float t;${NOISE}`;

// The whole painting, alive: windows breathe, the light falls, the water moves, lightning lights the clouds.
const SCENE = `${HEAD}
uniform sampler2D pic; uniform vec2 px; uniform float horizon; uniform vec4 fall; uniform vec3 glass; uniform vec2 pool;
uniform float pulse; uniform float flash; uniform vec2 tip; uniform vec4 land;
void main(){
  vec2 p=uv; float sea=smoothstep(horizon+.004,horizon+.05,p.y);
  // the crag and its city stand still: only water moves
  float shore=mix(land.x,land.y,smoothstep(land.z-.16,land.z,uv.y));
  if(land.x>0.) sea*=max(smoothstep(shore,shore+.05,uv.x),smoothstep(land.w,land.w+.03,uv.y));
  p.x+=sea*(noise(vec2(p.x*9.,p.y*70.-t*.22))-.5)*.0032;
  p.y+=sea*(noise(vec2(p.x*7.+4.,p.y*46.+t*.16))-.5)*.0018;
  // a window wider than the painting: its open sea and sky go on, there and back
  if(p.x>1.){ float m=mod(p.x-1.,.68); p.x=1.-(m<.34?m:.68-m); }
  vec3 c=texture(pic,p).rgb;
  // windows: warm gold, each pane on its own slow breath
  float gold=smoothstep(.10,.42,c.g-c.b)*smoothstep(.3,.7,c.r);
  vec2 cell=floor(uv*px/9.); float h=hash(cell);
  float breath=.5+.5*sin(t*(.25+.5*h)+h*40.);
  float big=.5+.5*sin(t*.35+uv.y*26.);
  c*=1.+gold*(.42*breath*step(.35,h)+.22*big-.20);
  c+=gold*vec3(1.,.62,.25)*pulse*.28;
  // the violet glass at the crown
  vec2 g=(uv-glass.xy)*px/glass.z; float in_=exp(-dot(g,g)*1.6);
  float violet=smoothstep(.10,.4,c.b-c.g)*smoothstep(.35,.8,c.b)*in_;
  c*=1.+violet*(.25*sin(t*.5)+.12+pulse*1.1);
  c+=vec3(.42,.24,.9)*in_*pulse*.20;
  // the fall of light
  float y=(uv.y-fall.y)/(fall.w-fall.y); float mid=mix(fall.x,fall.z,clamp(y,0.,1.));
  float wide=mix(.0085,.0175,clamp(y,0.,1.))*(1.6/ (px.x/px.y*1.0+1.03));
  float d=(uv.x-mid)/wide; float body=exp(-d*d*1.7)*smoothstep(-.02,.05,y)*smoothstep(1.03,.9,y);
  float lum=max(c.r,c.b);
  float streak=noise(vec2(uv.x*px.x/2.6,y*7.-t*.75))*.6+noise(vec2(uv.x*px.x/6.,y*3.-t*.5))*.6;
  c+=vec3(.80,.52,1.)*body*lum*(streak-.42)*(.95+pulse*.9);
  c+=vec3(.85,.55,1.)*body*pulse*.16;
  // the pool, breathing
  vec2 r=(uv-pool)*px/px.x; r.y*=3.2; float pl=exp(-dot(r,r)*90.);
  c+=vec3(.75,.40,.95)*pl*(.10+.05*sin(t*.4)+pulse*.3);
  // glints on the water
  float glint=smoothstep(.80,.98,noise(vec2(uv.x*px.x/26.,uv.y*px.y/2.6-t*.10))*.55+noise(vec2(uv.x*px.x/90.+t*.05,uv.y*px.y/14.))*.55);
  c+=vec3(.22,.24,.42)*glint*sea*.35*smoothstep(1.,.45,uv.y);
  // far lightning in the clouds
  vec2 l=(uv-tip)*px/px.x; float sky=smoothstep(.02,-.02,uv.y-horizon*.80);
  c+=c*vec3(1.2,1.,1.9)*flash*sky*exp(-dot(l,l)*7.)*1.5;
  o=vec4(c,1.);
}`;

const PICTURE = `${HEAD}
uniform sampler2D pic; uniform vec4 tint; uniform float haze; uniform vec3 hazeC; uniform float alpha; uniform float lit; uniform float seed; uniform int kind; uniform float foot;
void main(){
  vec2 p=uv;
  if(kind==2){ p.y+=(noise(vec2(p.x*5.+seed,t*.02))-.5)*.10*smoothstep(0.,.3,q.y)*smoothstep(1.,.7,q.y); }
  vec4 s=texture(pic,p); vec3 c=s.rgb; float a=s.a;
  if(kind==1){ // a house: its stone keeps the night, its windows their own life
    float gold=smoothstep(.12,.40,c.g-c.b)*smoothstep(.25,.6,c.r);
    float vio=smoothstep(.12,.4,c.b-c.g)*smoothstep(.3,.7,c.b);
    vec2 cell=floor(q*vec2(13.,11.)); float h=hash(cell+seed);
    float w=lit>=0. ? lit*(.82+.30*sin(t*(.5+.8*h)+h*30.+seed)) : step(.55,noise(vec2(t*1.7+seed*9.,h*7.)))*.8*(-lit); // lit<0: failing
    if(lit>0. && lit<.6) w=step(.80,h)*lit*1.7+.035; // idle: one or two windows
    vec3 wall=c*tint.rgb; wall+=vec3(.55,.36,.85)*pow(max(0.,1.-q.y),2.)*.05;
    vec3 warm=lit<0.?vec3(1.,.30,.16):vec3(1.,.80,.50);
    c=mix(wall,mix(wall*.20,c*warm*(lit>.8?1.75:1.35),clamp(w,0.,1.3)),max(gold,vio*.8));
    c*=mix(1.,.62,smoothstep(.72,1.,q.y));
  } else c*=tint.rgb;
  c=mix(c,hazeC,haze);
  if(foot>0.) { float m=smoothstep(1.-foot,1.,q.y); a*=1.-m; }
  a*=alpha*tint.a; o=vec4(c*a,a);
}`;

// Light with no picture of its own. Additive, but for smoke and shade.
const LIGHT = `${HEAD}
uniform vec4 tint; uniform float seed; uniform int kind; uniform vec2 size;
void main(){
  vec2 p=q*2.-1.; float a=0.; vec3 c=tint.rgb; float dark=0.;
  if(kind==0){ a=pow(max(0.,1.-length(p)),2.); }                                  // a glow
  else if(kind==1){ // a beacon: a tall shaft of light, thinning upwards
    float w=mix(.16,.62,1.-q.y); float core=exp(-pow(p.x/w,2.)*5.); float up=smoothstep(0.,.55,q.y)*smoothstep(1.,.96,q.y);
    a=core*up*(.55+.35*noise(vec2(p.x*3.+seed,q.y*5.+t*.5))) + exp(-pow(p.x/.07,2.))*up*.5; a*=.78+.22*sin(t*1.5+seed); }
  else if(kind==2){ // a lantern let up: a cut stone of light over the roof, hanging still
    vec2 e=vec2(p.x,p.y+.05*sin(t*.6+seed)); float body=abs(e.x)/.26+abs(e.y)/.46; float r=length(e*vec2(1.,.8));
    a=smoothstep(1.08,.72,body)*(.75+.25*smoothstep(-.4,.4,e.x+e.y))+exp(-r*r*5.)*.42; c=mix(c,vec3(1.),smoothstep(.75,.1,body)*.7); a*=.88+.12*sin(t*.8+seed); }
  else if(kind==3){ // smoke, standing still over a stalled house
    float lean=(1.-q.y)*.5*sin(seed)+.10*sin(q.y*6.-t*.35+seed); float w=mix(.62,.16,q.y);
    float n=fbm(vec2(p.x*2.2+seed,q.y*2.6+t*.16)); a=exp(-pow((p.x-lean)/w,2.)*2.2)*smoothstep(.18,.62,n)*smoothstep(0.,.35,q.y)*smoothstep(1.,.86,q.y)*.85; dark=1.; }
  else if(kind==4){ // sparks climbing from a working house
    for(int i=0;i<9;i++){ float f=float(i); float h=hash(vec2(f,seed)); float life=fract(t*(.10+.09*h)+h*7.);
      vec2 at=vec2((hash(vec2(seed,f+3.))-.5)*1.1+.22*sin(life*7.+f+seed),1.-2.*life*(.6+.4*h)); vec2 d=(p-at)*size*.5; float r=1.05+.7*h;
      a+=exp(-dot(d,d)/(r*r))*smoothstep(0.,.12,life)*smoothstep(1.,.5,life); } }
  else if(kind==5){ a=exp(-dot(p,p)*3.2); dark=1.; }                              // shade under a house
  else if(kind==6){ // rings on stone or water, going out
    float r=length(p); a=(exp(-pow((r-fract(t*.16+seed))/.05,2.)))*(1.-fract(t*.16+seed))*.9; }
  else if(kind==7){ // a traveller: white heart, violet flame
    float r=length(p); a=exp(-r*r*60.)*1.6+exp(-r*r*9.)*.7+pow(max(0.,1.-r),3.)*.35; c=mix(c,vec3(1.),exp(-r*r*46.)); }
  a*=tint.a; o=vec4(c*a,dark>0.?a:0.);
}`;

const WAYV = `#version 300 es
in vec4 a; uniform vec2 view; uniform float grow; out vec2 w; out vec2 at; void main(){ w=a.zw; at=a.xy; gl_Position=vec4(a.xy/view*2.-1.,0.,1.); gl_Position.y*=-1.; }`;
// A way of light on black water: a bright thread, its glow broken by ripples, light running along it.
const WAY = `#version 300 es
precision highp float; in vec2 w; in vec2 at; out vec4 o; uniform float t; uniform vec4 tint; uniform float len; uniform vec2 head; uniform float down;${NOISE}
void main(){
  float x=abs(w.x); float s=w.y*len;
  float ripple=.48+.42*noise(vec2(at.x/24.+t*.06,at.y/6.5-t*.22))+.30*noise(vec2(at.x/9.-t*.04,at.y/3.6+t*.2));
  float core=exp(-x*x*110.)*(.45+.55*ripple); float body=exp(-x*x*15.)*ripple*.36; float haze=exp(-x*x*4.)*ripple*.15;
  float run=down*s-t*26.; float flow=pow(noise(vec2(run/46.,2.)),3.)*1.7;
  float bright=.50+flow; float ends=smoothstep(0.,.02,w.y)*smoothstep(1.02,.97,w.y);
  float trail=head.x<0.?0.:exp(-pow((s-head.x*len)/ (60.),2.))*head.y;
  vec3 c=tint.rgb*(body*bright+haze*(1.+flow))+mix(tint.rgb,vec3(1.),.62)*core*bright*.60;
  c+=mix(tint.rgb,vec3(1.),.4)*trail*(core+body*1.6+haze*2.);
  o=vec4(c*ends*tint.a,0.);
}`;

const MOST = 8.4e6; // pixels drawn at most: his upright window at double density; the paintings hold no more

/** Draws nothing: what stands in when there are no graphics. */
export class Blank {
  has = () => true;
  load = async () => {};
  ribbon = () => null;
  begin() {}
  world() {}
  image() {}
  glow() {}
  way() {}
  drop() {}
}

export class Painter {
  constructor(canvas) {
    const gl = canvas.getContext('webgl2', { alpha: false, antialias: false, powerPreference: 'low-power', preserveDrawingBuffer: false });
    if (!gl) throw new Error('no WebGL2 in this browser');
    Object.assign(this, { gl, canvas, textures: new Map(), t: 0 });
    this.scene = this.program(VERT, SCENE);
    this.picture = this.program(VERT, PICTURE);
    this.light = this.program(VERT, LIGHT);
    this.wayp = this.program(WAYV, WAY);
    this.quad = gl.createBuffer();
    gl.bindBuffer(gl.ARRAY_BUFFER, this.quad);
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([0, 0, 1, 0, 0, 1, 1, 1]), gl.STATIC_DRAW);
    gl.enable(gl.BLEND);
  }

  program(vs, fs) {
    const { gl } = this;
    const p = gl.createProgram();
    for (const [kind, src] of [[gl.VERTEX_SHADER, vs], [gl.FRAGMENT_SHADER, fs]]) {
      const s = gl.createShader(kind);
      gl.shaderSource(s, src);
      gl.compileShader(s);
      if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) throw new Error(`the painter's shader: ${gl.getShaderInfoLog(s)}`);
      gl.attachShader(p, s);
    }
    gl.bindAttribLocation(p, 0, 'a');
    gl.linkProgram(p);
    if (!gl.getProgramParameter(p, gl.LINK_STATUS)) throw new Error(`the painter's program: ${gl.getProgramInfoLog(p)}`);
    const u = {};
    for (let i = 0; i < gl.getProgramParameter(p, gl.ACTIVE_UNIFORMS); i += 1) {
      const { name } = gl.getActiveUniform(p, i);
      u[name] = gl.getUniformLocation(p, name);
    }
    return { p, u };
  }

  async load(name, url) {
    const { gl } = this;
    const answer = await fetch(url);
    if (!answer.ok) throw new Error(`the picture ${name}: ${answer.status}`);
    const image = await createImageBitmap(await answer.blob(), { premultiplyAlpha: 'none' });
    const tex = gl.createTexture();
    gl.bindTexture(gl.TEXTURE_2D, tex);
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, image);
    gl.generateMipmap(gl.TEXTURE_2D);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR_MIPMAP_LINEAR);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
    this.textures.set(name, { tex, w: image.width, h: image.height });
    image.close();
  }

  has = (name) => this.textures.has(name);

  begin(w, h, t) {
    const { gl, canvas } = this;
    const k = Math.min(2, devicePixelRatio || 1, Math.max(1, Math.sqrt(MOST / (w * h))));
    if (canvas.width !== Math.round(w * k) || canvas.height !== Math.round(h * k)) Object.assign(canvas, { width: Math.round(w * k), height: Math.round(h * k) });
    gl.viewport(0, 0, canvas.width, canvas.height);
    Object.assign(this, { w, h, t });
    gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
  }

  use({ p, u }, box, uv = [0, 0, 1, 1]) {
    const { gl } = this;
    gl.useProgram(p);
    gl.bindBuffer(gl.ARRAY_BUFFER, this.quad);
    gl.enableVertexAttribArray(0);
    gl.vertexAttribPointer(0, 2, gl.FLOAT, false, 0, 0);
    gl.uniform2f(u.view, this.w, this.h);
    gl.uniform1f(u.t, this.t);
    gl.uniform4f(u.box, ...box);
    gl.uniform4f(u.uvb, ...uv);
    return u;
  }

  /** The painting itself, laid to cover the view; `at` holds its fixed points in shares of the picture. */
  world(name, box, at, { pulse, flash }) {
    const { gl } = this;
    const wide = Math.max(1, (this.w - box[0]) / box[2]);
    const u = this.use(this.scene, [box[0], box[1], box[2] * wide, box[3]], [0, 0, wide, 1]);
    gl.bindTexture(gl.TEXTURE_2D, this.textures.get(name).tex);
    gl.uniform2f(u.px, box[2], box[3]);
    gl.uniform1f(u.horizon, at.horizon);
    gl.uniform4f(u.fall, ...at.fall);
    gl.uniform3f(u.glass, ...at.glass, at.glassR * box[2]);
    gl.uniform2f(u.pool, ...at.pool);
    gl.uniform2f(u.tip, ...at.tip);
    gl.uniform4f(u.land, ...(at.land ?? [0, 0, 0, 0]));
    gl.uniform1f(u.pulse, pulse);
    gl.uniform1f(u.flash, flash);
    gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
  }

  /** kind 0 a picture, 1 a house, 2 a cloud; add: laid on as light */
  image(name, box, { uv, tint = [1, 1, 1, 1], haze = 0, hazeC = [0.1, 0.12, 0.22], alpha = 1, lit = 0, seed = 0, kind = 0, foot = 0, add = false } = {}) {
    const { gl } = this;
    const u = this.use(this.picture, box, uv);
    gl.bindTexture(gl.TEXTURE_2D, this.textures.get(name).tex);
    gl.uniform4f(u.tint, ...tint);
    gl.uniform1f(u.haze, haze);
    gl.uniform3f(u.hazeC, ...hazeC);
    gl.uniform1f(u.alpha, alpha);
    gl.uniform1f(u.lit, lit);
    gl.uniform1f(u.seed, seed);
    gl.uniform1i(u.kind, kind);
    gl.uniform1f(u.foot, foot);
    if (add) gl.blendFunc(gl.ONE, gl.ONE);
    gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
    if (add) gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
  }

  glow(kind, box, tint, seed = 0) {
    const { gl } = this;
    const u = this.use(this.light, box);
    gl.uniform4f(u.tint, ...tint);
    gl.uniform1f(u.seed, seed);
    gl.uniform1i(u.kind, kind);
    gl.uniform2f(u.size, box[2], box[3]);
    gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
  }

  /** A ribbon along `pts`, its half width from `near` to `far` px. */
  ribbon(pts, w0, w1) {
    const { gl } = this;
    const data = [];
    let len = 0;
    const at = pts.map((p, i) => (len += i ? Math.hypot(p.x - pts[i - 1].x, p.y - pts[i - 1].y) : 0));
    pts.forEach((p, i) => {
      const a = pts[Math.max(0, i - 1)], b = pts[Math.min(pts.length - 1, i + 1)];
      const n = Math.hypot(b.x - a.x, b.y - a.y) || 1;
      const half = w0 + (w1 - w0) * (at[i] / len);
      const nx = (-(b.y - a.y) / n) * half, ny = ((b.x - a.x) / n) * half * 0.62; // the water lies flat: its glow is lower than wide
      data.push(p.x + nx, p.y + ny, 1, at[i] / len, p.x - nx, p.y - ny, -1, at[i] / len);
    });
    const buffer = gl.createBuffer();
    gl.bindBuffer(gl.ARRAY_BUFFER, buffer);
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(data), gl.STATIC_DRAW);
    return { buffer, n: pts.length * 2, len };
  }

  way(r, tint, head = -1, strength = 0, down = 1) {
    const { gl } = this;
    const { p, u } = this.wayp;
    gl.useProgram(p);
    gl.bindBuffer(gl.ARRAY_BUFFER, r.buffer);
    gl.enableVertexAttribArray(0);
    gl.vertexAttribPointer(0, 4, gl.FLOAT, false, 0, 0);
    gl.uniform2f(u.view, this.w, this.h);
    gl.uniform1f(u.t, this.t);
    gl.uniform4f(u.tint, ...tint);
    gl.uniform1f(u.len, r.len);
    gl.uniform2f(u.head, head, strength);
    gl.uniform1f(u.down, down);
    gl.drawArrays(gl.TRIANGLE_STRIP, 0, r.n);
  }

  drop = (r) => this.gl.deleteBuffer(r.buffer);
}

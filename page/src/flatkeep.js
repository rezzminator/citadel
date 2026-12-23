// The flat keep that stands in when the graphics fail: the same eight-sided citadel, drawn in lines and plates.
// Its lamp colour is the call's (style.css, by #tags' mood), so it still says who speaks.

const D2R = Math.PI / 180;
export const FLAT_WIDE = 2.6; // its width in keep radii
export const FLAT_DEPTH = 0.72; // the floor's foreshortening, as the 3D camera sees it

const at = (r, deg) => [r * Math.cos(deg * D2R), r * Math.sin(deg * D2R) * FLAT_DEPTH];
const path = (points) => `M${points.map(([x, y]) => `${x.toFixed(3)} ${y.toFixed(3)}`).join('L')}Z`;
const octagon = (r) => path(Array.from({ length: 8 }, (_, i) => at(r, 22.5 + i * 45)));

/** A slice of a band between two radii, `half` degrees each side of `mid`. */
const leaf = (r0, r1, mid, half) => path([at(r0, mid - half), at(r1, mid - half), at(r1, mid), at(r1, mid + half), at(r0, mid + half), at(r0, mid)]);

export function flatKeepSvg() {
  const eight = Array.from({ length: 8 }, (_, i) => i * 45);
  const bastions = eight.map((a) => `<path class="armour" d="${path([at(0.74, a + 8), at(0.96, a + 13), at(1.1, a + 22.5), at(0.96, a + 32), at(0.74, a + 37)])}"/>`).join('');
  const leaves = eight.map((a) => `<path class="armour" d="${leaf(0.4, 0.62, a + 22.5, 20)}"/>`).join('');
  const towers = eight
    .map((a) => {
      const [x, y] = at(0.74, a);
      return `<path class="tower" d="M${x - 0.045} ${y}L${x - 0.025} ${y - 0.22}H${x + 0.025}L${x + 0.045} ${y}Z"/><path class="cab" d="M${x - 0.04} ${y - 0.22}H${x + 0.04}V${y - 0.265}H${x - 0.04}Z"/>`;
    });
  // the far towers stand behind the core, the near ones in front of it
  const far = eight.map((a, i) => (Math.sin(a * D2R) < 0 ? towers[i] : '')).join('');
  const near = eight.map((a, i) => (Math.sin(a * D2R) >= 0 ? towers[i] : '')).join('');
  return `<svg viewBox="-1.3 -0.95 2.6 1.9" preserveAspectRatio="xMidYMid meet" aria-hidden="true">
<defs><radialGradient id="flat-glow"><stop offset="0.4" stop-color="currentColor" stop-opacity="0.5"/><stop offset="1" stop-color="currentColor" stop-opacity="0"/></radialGradient>
<radialGradient id="flat-core"><stop offset="0" stop-color="#fff"/><stop offset="0.45" stop-color="#fff" stop-opacity="0.9"/><stop offset="1" stop-color="currentColor" stop-opacity="0.25"/></radialGradient></defs>
<ellipse rx="1.3" ry="0.94" fill="url(#flat-glow)"/>
<path class="plinth" d="${octagon(1.18)}"/><path class="slit" d="${octagon(1.1)}"/>
${bastions}<path class="drum" d="${octagon(0.7)}"/>${far}${leaves}
<path class="ring" d="${octagon(0.38)}"/><path d="${octagon(0.29)}" fill="url(#flat-core)"/><path class="slit" d="${octagon(0.17)}"/>${near}
</svg>`;
}

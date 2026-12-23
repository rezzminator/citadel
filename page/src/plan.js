// plan.js: where everything stands. One cut through the ground: Citadel on the high ground, a shaft under it,
// a hall for each project beside the shaft, a seat for each chat in its hall. Pure: sizes in, rectangles out,
// all in CSS pixels. What a chat is doing never moves it. plan() places it all, zoom() says how large it can be
// drawn, route() and between() are the ways light takes through it.

export const NARROW = 720
const SEAT = 232          // a seat is at least this wide, so a name of 20 letters and its words fit
const WIDEST = 380
const ROW = [34, 50]      // the least and the most height of a seat
const TITLE = 40, FOOT = 14 // a hall's rows begin under its name
const CLOSE = { title: 34, foot: 9, gap: 13 } // where the halls would not all fit, they stand closer
const PAD = 16, AISLE = 24
const WALL = 14           // the earth between a hall and its shaft
const STEP = 13           // one terrace of the high ground

const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v))

/** How much of the stage is sky, and how much of it the bedrock at the foot. */
export function horizon(width, height) {
  const sky = Math.round(width < NARROW ? clamp(height * 0.4, 250, 380) : clamp(height * 0.27, 232, 430))
  return { sky, bed: width < NARROW ? 74 : 86 }
}

/** The shafts across a stage: how many, how wide, and how much room a hall has on either side of one. */
function shafts(width) {
  if (width < NARROW) return { count: 1, wide: 26, sides: 1, room: width - 26 - WALL * 2 - 20 }
  const count = clamp(Math.round(width / 1900), 1, 3), wide = clamp(width * 0.04, 40, 64), group = width / count
  return { count, wide, sides: 2, room: group / 2 - wide / 2 - WALL - clamp(group * 0.02, 14, 40) }
}

/** Which column each hall keeps. `kept` is {project: column} from last time; a new hall takes the shortest. */
export function columns(halls, count, across, kept = {}) {
  const tall = new Array(count).fill(0), out = {}
  const add = (hall, c) => { out[hall.project] = c; tall[c] += TITLE + FOOT + 24 + Math.ceil(hall.chats.length / across) * ROW[0] }
  const fresh = []
  for (const hall of halls) {
    const c = kept[hall.project]
    if (Number.isInteger(c) && c >= 0 && c < count) add(hall, c)
    else fresh.push(hall)
  }
  // The largest first, each beside the tower while its column is no taller than the others.
  fresh.sort((a, b) => b.chats.length - a.chats.length)
  for (const hall of fresh) add(hall, tall.indexOf(Math.min(...tall)))
  return out
}

/**
 * The whole plan. `halls` is [{project, chats: [id]}] in the order they stand; `kept` is {how many columns: as in columns()},
 * because a narrow window has fewer of them and must not forget where a wide one put everybody.
 * Returns {width, height, axis, left, right, ground, crown, bed, deep, tall, terraces, tower, shafts, concourse, halls, seats, columns}:
 * `tall` is how far the halls reach below the ground and `deep` how much of that the stage shows.
 */
export function plan({ width, height, halls, kept = {} }) {
  const { sky: ground, bed } = horizon(width, height)
  const s = shafts(width), count = s.count * s.sides
  const across = Math.max(1, Math.floor((s.room - PAD * 2 + AISLE) / (SEAT + AISLE)))
  const seat = Math.min(WIDEST, (s.room - PAD * 2 - AISLE * (across - 1)) / across)
  const keep = columns(halls, count, across, kept[count])
  const deep = height - bed - ground
  const top = ground + (s.count > 1 ? 74 : 34)
  const rows = new Array(count).fill(0), stand = new Array(count).fill(0)
  for (const hall of halls) {
    const c = keep[hall.project]
    rows[c] += Math.ceil(hall.chats.length / across)
    stand[c] += 1
  }
  const roomy = { title: TITLE, foot: FOOT, gap: clamp(height * 0.02, 18, 30) }
  const needs = (one) => rows.map((n, c) => top - ground + 8 + stand[c] * (one.title + one.foot + one.gap) - one.gap + n * ROW[0])
  const air = Math.max(...needs(roomy)) <= deep ? roomy : CLOSE, { title, foot, gap } = air
  const fixed = needs(air).map((all, c) => all - rows[c] * ROW[0])
  const row = clamp(Math.floor(Math.min(...rows.map((n, c) => (n ? (deep - fixed[c]) / n : ROW[1])))), ...ROW)

  const axisOf = i => (s.sides === 1 ? 20 + s.wide / 2 : (i + 0.5) * (width / s.count))
  const wells = Array.from({ length: s.count }, (_, i) => ({ x: axisOf(i) - s.wide / 2, w: s.wide, y: ground, foot: top + 20 }))
  const y = new Array(count).fill(top), out = [], seats = new Map()
  // From the middle outwards, so the first columns are the ones beside the tower.
  const middle = (s.count - 1) / 2
  const place = Array.from({ length: count }, (_, c) => ({ well: Math.floor(c / s.sides), side: s.sides === 1 ? 1 : c % 2 ? 1 : -1 }))
    .sort((a, b) => Math.abs(a.well - middle) - Math.abs(b.well - middle))
  for (const hall of halls) {
    const c = keep[hall.project], { well, side } = place[c], w = wells[well], n = hall.chats.length
    const cols = clamp(n, 1, across), lines = Math.ceil(n / cols)
    const wide = Math.max(PAD * 2 + cols * seat + (cols - 1) * AISLE, SEAT + PAD * 2 > s.room ? s.room : 0)
    const h = title + lines * row + foot
    const x = side < 0 ? w.x - WALL - wide : w.x + w.w + WALL
    const door = { x: side < 0 ? w.x - WALL : w.x + w.w, y: y[c] + 6, w: WALL, h: 28 }
    const at = { project: hall.project, x, y: y[c], w: wide, h, side, well, door, title: { x: x + PAD, y: y[c] + 26, w: wide - PAD * 2 } }
    out.push(at)
    hall.chats.forEach((id, i) => {
      // Down each column, then to the next: a project reads like a list.
      const col = Math.floor(i / lines), line = i % lines
      const sx = x + PAD + col * (seat + AISLE), sy = y[c] + title + line * row
      seats.set(id, { id, hall: at, x: sx, y: sy, w: seat, h: row, name: sy + row - 15, strip: sy + row - 8 })
    })
    y[c] += h + gap
    w.foot = Math.max(w.foot, door.y + door.h + 14)
  }

  const axis = s.sides === 1 ? wells[0].x + s.wide / 2 : width / 2
  const steps = [0.40, 0.27, 0.165, 0.075].map(f => Math.max(f * Math.min(width, 2600), 64))
  const terraces = steps.map((half, i) => ({ x: axis - half, y: ground - STEP * (i + 1), w: half * 2, h: STEP }))
  const crown = ground - STEP * steps.length
  const tall = Math.max(...y, top) - gap - ground
  const slit = 10, pier = clamp(width * 0.018, 18, 30), rise = Math.round((crown - 30) * 0.9)
  const tower = { x: axis - slit / 2 - pier, w: pier * 2 + slit, y: crown - rise, h: rise, slit, pier }
  const concourse = s.count > 1 ? { x: wells[0].x, y: ground + 26, w: wells.at(-1).x + s.wide - wells[0].x, h: 24 } : null
  for (const w of wells) if (concourse && Math.abs(w.x + w.w / 2 - axis) > 1) w.y = concourse.y
  // the words over the land begin where the names in the halls beside the tower do
  const beside = (axis - s.wide / 2 - WALL - s.room + PAD), left = Math.max(beside, axis - 1000), right = axis + s.wide / 2 + WALL + PAD
  return { width, height, axis, left, right, ground, crown, bed, deep, tall, row, terraces, tower, wells, concourse, halls: out, seats, columns: { ...kept, [count]: keep } }
}

/** How large the page can be drawn: the greatest of these at which every hall still stands in view, else 1. */
export const zoom = (width, height, halls, kept) => [1.4, 1.3, 1.2, 1.1].find(u => { const p = plan({ width: width / u, height: height / u, halls, kept }); return p.tall <= p.deep }) ?? 1

/** The way from the tower's foot to a seat, corner by corner: over the hall's name and down beside the seat, never through a word. */
export function route(p, seat) {
  const { hall } = seat, well = p.wells[hall.well], shaft = well.x + well.w / 2, door = hall.y + 9
  const over = p.concourse && Math.abs(shaft - p.axis) > 1 ? [[p.axis, p.concourse.y + p.concourse.h / 2], [shaft, p.concourse.y + p.concourse.h / 2]] : []
  return [[p.axis, p.crown - 6], ...over, [shaft, door], [seat.x - 8, door], [seat.x - 8, seat.y + seat.h - 14]]
}

/** The way from one seat to another, through the shaft and never by the tower. */
export function between(p, a, b) {
  const from = route(p, a), to = route(p, b)
  if (a.hall.project === b.hall.project) return [...from.slice(-2).reverse(), ...to.slice(-2)]
  let same = 0
  while (from[same][0] === to[same][0] && from[same][1] === to[same][1]) same++
  return [...from.slice(from[same][0] === to[same][0] ? same : same - 1).reverse(), ...to.slice(same)]
}

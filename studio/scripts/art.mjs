import { mkdirSync, writeFileSync } from 'node:fs'

const assets = new URL('../../assets/', import.meta.url)
mkdirSync(assets, { recursive: true })
mkdirSync(new URL('../src/art/', import.meta.url), { recursive: true })
function save(file, s) {
  writeFileSync(new URL(file, assets), s + '\n')
}
function svg(w, h, s) {
  return `<svg xmlns="http://www.w3.org/2000/svg" width="${w * 2}" height="${h * 2}" viewBox="0 0 ${w} ${h}">${s}</svg>`
}
const r = (x, y, w, h, c) => `<rect x="${x}" y="${y}" width="${w}" height="${h}" fill="${c}"/>`
const group = (x, y, d, other = '') => `<g transform="translate(${x} ${y})" ${other}>${d}</g>`
const star = (x, y, c) => r(x - 1, y, 3, 1, c) + r(x, y - 1, 1, 3, c)
const rects = (arr) => arr.map((a) => r(...a)).join('')
function random(seed) {
  return (max) => {
    seed = (1664525 * seed + 1013904223) >>> 0
    return Math.floor((max * seed) / 4294967296)
  }
}
const colors = [
  ['#ff8052', '#ffc391', '#c54e43', '#5d2b40'],
  ['#5b9aff', '#bce9ff', '#335eca', '#263163'],
  ['#46d5af', '#b4ffe0', '#189b94', '#18455b'],
]
const ink = '#14132b',
  light = '#fef5d2'
function bot(i) {
  const [mid, hi, lo, deep] = colors[i]
  const ear = [
    rects([
      [4, 2, 5, 7, ink],
      [19, 2, 5, 7, ink],
      [5, 3, 3, 5, mid],
      [20, 3, 3, 5, mid],
      [6, 4, 1, 3, hi],
      [21, 4, 1, 3, hi],
      [8, 5, 3, 3, ink],
      [17, 5, 3, 3, ink],
    ]),
    rects([
      [12, 2, 4, 6, ink],
      [13, 2, 2, 5, lo],
      [11, 0, 6, 4, ink],
      [12, 1, 4, 2, hi],
      [2, 6, 3, 5, mid],
      [23, 6, 3, 5, mid],
    ]),
    rects([
      [13, 3, 2, 5, deep],
      [12, 2, 2, 4, lo],
      [8, 1, 4, 3, ink],
      [7, 0, 5, 3, mid],
      [12, 1, 1, 2, mid],
      [8, 0, 3, 1, hi],
      [15, 2, 5, 3, lo],
      [16, 1, 5, 2, mid],
      [18, 1, 2, 1, hi],
    ]),
  ][i]
  const eyes =
    i === 0
      ? r(9, 13, 3, 2, hi) + r(16, 13, 3, 2, hi) + r(10, 12, 2, 1, hi) + r(16, 12, 2, 1, hi)
      : i === 1
        ? r(9, 12, 2, 4, hi) + r(17, 12, 2, 4, hi)
        : star(10, 14, hi) + star(17, 14, hi)
  return (
    ear +
    rects([
      [5, 6, 18, 16, ink],
      [3, 8, 22, 12, ink],
      [1, 11, 26, 6, ink],
      [2, 12, 24, 4, lo],
      [5, 8, 18, 12, lo],
      [4, 9, 20, 9, mid],
      [6, 7, 16, 12, mid],
      [6, 7, 16, 1, hi],
      [5, 8, 2, 1, hi],
      [22, 9, 1, 9, lo],
      [6, 11, 16, 6, deep],
      [7, 10, 14, 8, deep],
      [7, 11, 14, 6, ink],
      [8, 10, 12, 1, ink],
      [8, 17, 12, 1, lo],
      [7, 20, 14, 8, ink],
      [6, 21, 16, 5, ink],
      [8, 21, 12, 5, lo],
      [9, 21, 10, 4, mid],
      [12, 21, 4, 2, hi],
      [4, 23, 5, 5, ink],
      [19, 23, 5, 5, ink],
      [5, 24, 3, 3, mid],
      [20, 24, 3, 3, mid],
      [5, 24, 3, 1, hi],
      [20, 24, 3, 1, hi],
    ]) +
    eyes
  )
}
function portrait(i, look) {
  const base = bot(i)
  // Distinct silhouettes for two sessions on the same harness.
  if (look === 1)
    return (
      base +
      rects([
        [2, 6, 24, 3, ink],
        [5, 2, 18, 5, ink],
        [6, 3, 16, 3, '#67e0ce'],
        [1, 8, 6, 10, ink],
        [21, 8, 6, 10, ink],
        [2, 9, 4, 8, '#55bfad'],
        [22, 9, 4, 8, '#55bfad'],
        [23, 16, 2, 5, ink],
        [18, 20, 6, 2, ink],
        [17, 20, 4, 2, light],
      ])
    )
  if (look === 2)
    return (
      base +
      rects([
        [4, 3, 19, 6, ink],
        [7, 1, 13, 2, ink],
        [5, 4, 17, 4, '#e38d3d'],
        [8, 2, 11, 4, '#ffbc50'],
        [10, 5, 5, 3, light],
        [1, 8, 23, 3, ink],
        [1, 8, 22, 2, '#ffda7c'],
      ])
    )

  if (look === 3) {
    const [coat, ear, shade] = colors[i]
    return rects([
      [3, 2, 5, 12, ink],
      [20, 2, 5, 12, ink],
      [6, 5, 5, 5, ink],
      [17, 5, 5, 5, ink],
      [4, 4, 3, 7, coat],
      [21, 4, 3, 7, coat],
      [5, 6, 2, 5, ear],
      [21, 6, 2, 5, ear],
      [2, 9, 24, 11, ink],
      [5, 19, 18, 4, ink],
      [9, 23, 10, 2, ink],
      [4, 9, 20, 10, coat],
      [7, 8, 14, 5, coat],
      [10, 7, 8, 2, coat],
      [3, 14, 22, 4, shade],
      [6, 11, 16, 8, coat],
      [7, 12, 3, 4, ink],
      [18, 12, 3, 4, ink],
      [7, 12, 1, 1, light],
      [18, 12, 1, 1, light],
      [3, 16, 5, 2, light],
      [20, 16, 5, 2, light],
      [5, 17, 6, 3, light],
      [17, 17, 6, 3, light],
      [7, 19, 14, 3, light],
      [10, 22, 8, 1, light],
      [12, 17, 4, 3, ink],
      [13, 20, 2, 1, ink],
    ])
  }
  return base
}
for (let i = 0; i < 3; i++)
  for (let look = 0; look < 4; look++) {
    save(
      `../studio/src/art/bot${i}${look ? '-' + look : ''}.svg`,
      svg(28, 28, group(0, 0, portrait(i, look), 'shape-rendering="crispEdges"')),
    )
  }
save(
  'mark.svg',
  `<svg xmlns="http://www.w3.org/2000/svg" width="96" height="96" viewBox="0 0 96 96">
<defs><linearGradient id="p" x2=".6" y2="1"><stop stop-color="#8b98ff"/><stop offset="1" stop-color="#4d50ee"/></linearGradient></defs>
<rect x="3" y="3" width="90" height="90" rx="24" fill="url(#p)"/>
<path d="M20 31h11l45 34H64L20 32zm0 34 44-34h12L32 65z" fill="white"/>
<path d="M20 47V31h16M60 31h16v16M20 49v16h16m24 0h16V49" fill="none" stroke="white" stroke-width="6" stroke-linejoin="round"/>
<path d="M41 48 64 31h12L47 53z" fill="#9ffff0"/><path d="M60 31h16v16" fill="none" stroke="#9ffff0" stroke-width="6" stroke-linejoin="round"/></svg>`,
)

function skyline(base) {
  const rand = random(357)
  let scene = r(0, 0, 480, base, 'url(#sky)')
  for (let i = 0; i < 77; i++) {
    const x = rand(480),
      y = rand(base - 40)
    scene += i % 14 ? r(x, y, 1, 1, '#dbc4ff') : star(x, y, light)
  }
  for (let i = 0; i < 16; i++) {
    const x = rand(490) - 30,
      y = base - 50 - rand(36)
    scene += r(x, y, rand(55) + 10, 1, '#f599b8') + r(x + 6, y - 2, rand(23) + 5, 2, '#d58fc3')
  }
  scene += group(
    371,
    base - 92,
    rects([
      [4, 0, 8, 16, '#ffe3b0'],
      [2, 2, 12, 12, '#ffe3b0'],
      [0, 4, 16, 8, '#ffe3b0'],
      [1, 9, 14, 1, '#ffc6a4'],
      [2, 11, 12, 1, '#ffc6a4'],
    ]),
  )
  for (let j = 0; j < 3; j++) {
    for (let x = -3; x < 480;) {
      const w = 7 + rand(17),
        h = 12 + rand(42 - j * 10) + 12 * (2 - j),
        y = base - h
      const c = ['#a36ba1', '#654d8a', '#363360'][j]
      scene += r(x, y, w, h, c) + r(x + 3, y - 3, w - 6, 3, c)
      if (rand(3) === 0) scene += r(x + 5, y - 12, 1, 10, c) + r(x + 5, y - 12, 1, 1, '#ffab8e')
      for (let k = 3; k < w - 1; k += 4)
        for (let l = y + 3; l < base - 1; l += 5) {
          if (rand(5) < 2)
            scene += r(x + k, l, 2, 2, rand(3) ? ['#e795ac', '#b77fab', '#7e679b'][j] : '#ffca94')
        }
      x += w + rand(5)
    }
  }
  return scene
}
function plant(x, y, scale = 1) {
  let d = ''
  for (let i = 0; i < 5; i++) {
    let h = [11, 17, 22, 14, 9][i],
      dx = i - 2
    for (let k = 0; k < h; k++) {
      const a = Math.round((dx * k) / 3)
      d += r(7 + a, -k, 2, 1, '#244456')
      if (k > h - 7) d += r(6 + a, -k, 4, 1, k > h - 3 ? '#76c6a0' : i % 2 ? '#398982' : '#3a686e')
    }
  }
  const pot = rects([
    [2, 1, 12, 9, '#291c3c'],
    [3, 0, 10, 9, '#a55660'],
    [4, 0, 6, 9, '#d77b69'],
    [1, -1, 14, 3, '#f3a77b'],
    [11, -1, 4, 3, '#b76d63'],
  ])
  return group(x, y, `<g transform="scale(${scale})">${d}${pot}</g>`)
}
function screen(i) {
  const mid = colors[i][0],
    rand = random(i + 99)
  let d = rects([
    [13, 19, 5, 8, '#191931'],
    [10, 24, 11, 2, '#10132a'],
    [0, 0, 32, 22, ink],
    [1, 1, 30, 19, '#635683'],
    [2, 2, 28, 17, '#1e2247'],
    [3, 3, 26, 2, '#353464'],
    [4, 3, 1, 1, mid],
    [6, 3, 1, 1, light],
    [27, 20, 2, 1, mid],
  ])
  for (let k = 0; k < 6; k++) {
    let offset = (k % 3) * 2,
      len = rand(7) + 5
    d +=
      r(5 + offset, 6 + 2 * k, len, 1, k % 3 === 1 ? '#85c8eb' : mid) +
      r(6 + len + offset, 6 + 2 * k, rand(5) + 1, 1, '#ccb1f0')
  }
  return d
}
function desk(id, x, y, empty = false) {
  const i = id % 3
  return group(
    x,
    y,
    rects([
      [-53, 14, 106, 6, '#211934'],
      [-46, 19, 92, 3, '#211934'],
      [-46, 1, 7, 16, ink],
      [39, 1, 7, 16, ink],
      [-45, 2, 4, 12, '#713d51'],
      [40, 2, 4, 12, '#713d51'],
      [-47, 3, 94, 4, '#4e2a45'],
      [21, 6, 17, 12, ink],
      [22, 6, 15, 10, '#4a3454'],
      [23, 6, 2, 8, '#735070'],
      [31, 8, 4, 1, colors[i][0]],
      [31, 10, 4, 1, '#bc84bf'],
      [-51, -2, 102, 6, ink],
      [-50, -1, 100, 4, '#a8595a'],
      [-49, -2, 98, 2, '#f6ae72'],
      [-49, 2, 98, 1, '#753d52'],
    ]) +
      group(-33, -28, screen(i)) +
      (empty ? '' : group(1, -30, bot(id))) +
      rects([
        [-10, -2, 27, 2, '#362e54'],
        [-9, -3, 24, 1, '#c499ae'],
        [31, -9, 8, 7, '#592a4d'],
        [32, -9, 6, 6, colors[i][0]],
        [32, -9, 6, 1, light],
        [39, -8, 2, 4, colors[i][0]],
        [39, -5, 2, 1, light],
      ]),
  )
}
const sky = `<defs><linearGradient id="sky" x2="0" y2="1"><stop stop-color="#27255c"/><stop offset=".38" stop-color="#7863b6"/><stop offset=".76" stop-color="#ff9f92"/><stop offset="1" stop-color="#ffcb98"/></linearGradient></defs>`
function lamp(x, y) {
  return group(
    x,
    0,
    rects([
      [-1, 0, 2, y, ink],
      [-4, y, 8, 4, ink],
      [-7, y + 4, 14, 4, ink],
      [-11, y + 8, 22, 4, ink],
      [-10, y + 11, 20, 2, '#ffb977'],
      [-4, y + 13, 8, 2, '#ffe6a7'],
    ]),
  )
}
function shelf(x, y) {
  const rand = random(x + 21)
  let d = r(0, 0, 42, 59, ink) + r(2, 1, 38, 57, '#362540')
  for (let k = 0; k < 3; k++) {
    d += r(1, 18 + 19 * k, 40, 2, '#935068') + r(2, 18 + 19 * k, 38, 1, '#d38372')
    for (let j = 0; j < 8; j++) {
      const h = rand(7) + 7,
        a = 4 + j * 4,
        b = 18 + 19 * k - h
      if (!rand(5)) continue
      d +=
        r(a, b, 3, h, ['#cc6e62', '#9075a7', '#537b9c', '#b58aa3', '#e3a86f'][rand(5)]) +
        r(a, b + 2, 3, 1, '#ede0b1')
    }
  }
  return group(x, y, d)
}
function meetingTable(x, y) {
  return group(
    x,
    y,
    rects([
      [-59, -15, 118, 50, ink],
      [-64, -9, 128, 38, ink],
      [-60, -10, 120, 40, '#356073'],
      [-55, -14, 110, 47, '#356073'],
      [-52, -11, 104, 41, '#214958'],
      [-57, -7, 114, 33, '#214958'],
      [-36, 6, 72, 14, ink],
      [-33, 4, 66, 13, '#854352'],
      [-40, -6, 80, 17, ink],
      [-44, -1, 88, 9, ink],
      [-38, -6, 76, 13, '#f3ae6b'],
      [-42, -2, 84, 8, '#e08655'],
      [-36, -4, 72, 7, '#e08655'],
      [-14, -4, 10, 6, '#fff4e2'],
      [-12, -3, 5, 1, '#9b9ca4'],
      [14, -6, 6, 6, ink],
      [14, -6, 6, 2, '#fdd67e'],
      [1, 1, 8, 3, '#ffdaa1'],
    ]),
  )
}
function room(mode = 'export') {
  const wide = mode === 'floor'
  let d = skyline(120)
  d +=
    r(0, 108, 480, wide ? 180 : 98, '#2f2c53') + r(0, 108, 480, 4, ink) + r(0, 110, 480, 1, '#98749b')
  for (let x = 0; x < 480; x += 48) d += r(x, 112, 2, 18, '#211f40')
  d += r(0, 129, 480, 7, ink) + r(0, 134, 480, 2, '#82536c')
  for (let i = 0; i < (wide ? 15 : 7); i++) {
    d += r(0, 136 + i * 10, 480, 9, i % 2 ? '#50324e' : '#553654')
    for (let x = (i % 2) * 38; x < 480; x += 80)
      d +=
        r(x, 136 + i * 10, 1, 9, '#392744') +
        r(x + 3, 139 + i * 10, 13, 1, '#64405d') +
        r(x + 53, 142 + i * 10, 8, 1, '#64405d')
  }
  for (let x = 0; x <= 480; x += 80)
    d += r(x - 2, 0, 4, 108, '#201e41') + r(x + 2, 0, 1, 108, '#695381')
  d += r(0, 17, 480, 3, '#211e41') + r(0, 0, 480, 5, ink) + r(0, 5, 480, 1, '#51405f')
  d += lamp(124, 17) + lamp(356, 17) + shelf(-21, 84) + shelf(459, 84)
  d +=
    plant(2, 75) +
    plant(461, 75) +
    plant(22, 153, 1.4) +
    (wide ? plant(456, 193, 1.2) : plant(434, 153, 1.4))
  d += plant(147, 98) + plant(316, 98)
  if (wide) {
    for (let i = 0; i < 5; i++) d += desk(i, 92 + 148 * (i % 3), i < 3 ? 140 : 227, true)
    d += meetingTable(388, 222) + plant(14, 205, 1.6) + plant(295, 213, 1.3) + plant(453, 227)
  } else if (mode === 'search') {
    d += desk(3, 115, 140, true) + desk(4, 365, 140, true) + shelf(219, 86) + plant(204, 118)
  } else for (let i = 0; i < 3; i++) d += desk(i, 92 + 148 * i, 140, mode === 'team')
  for (let x = 12; x <= 480; x += 160) d += r(x, 196, 130, 2, '#805067')
  return `${sky}<g shape-rendering="crispEdges">${d}</g>`
}
save('../studio/src/art/room.svg', svg(480, 196, room('team')))

save('../studio/src/art/floor.svg', svg(480, 274, room('floor')))
save('../studio/src/art/search.svg', svg(480, 196, room('search')))
// A shared table for two to five sessions. Portraits follow the actual invite list.
function roundtable() {
  let d = skyline(96)
  for (let x = 0; x < 480; x += 60) d += r(x, 0, 3, 96, ink) + r(x + 3, 0, 1, 96, '#67508a')
  d += r(0, 88, 480, 6, ink) + r(0, 94, 480, 34, '#50324e') + r(0, 94, 480, 2, '#82536c')
  d += lamp(98, 0) + lamp(382, 0) + plant(36, 106, 1.8) + plant(419, 106, 1.8)
  d += rects([
    [102, 113, 276, 13, ink],
    [106, 114, 268, 10, '#1f394f'],
    [113, 102, 254, 21, ink],
    [117, 104, 246, 16, '#874249'],
    [105, 101, 270, 10, ink],
    [110, 98, 260, 14, ink],
    [110, 103, 260, 5, '#f89d67'],
    [113, 100, 254, 9, '#ea8158'],
    [115, 100, 250, 2, '#ffc382'],
    [172, 102, 15, 5, light],
    [174, 103, 10, 1, '#776077'],
    [284, 103, 17, 5, light],
    [287, 104, 9, 1, '#776077'],
    [235, 96, 10, 9, ink],
    [237, 98, 6, 5, '#acb2ff'],
    [237, 98, 6, 1, light],
  ])
  return sky + group(0, 0, d, 'shape-rendering="crispEdges"')
}
save('../studio/src/art/table.svg', svg(480, 128, roundtable()))

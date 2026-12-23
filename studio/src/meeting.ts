import { useContext, useEffect, useMemo, useRef, useState } from 'react'
import { ReduceMotion } from './preferences'

// Waypoints in the 480 × 274 room. Keep the aisle between both rows of desks clear.
type Point = [number, number]
function route(...points: Point[]) {
  let length = 0
  const segments = points.slice(1).map(([x, y], i) => {
    const [x0, y0] = points[i]
    const start = length
    length += Math.hypot(x - x0, y - y0)
    return { x0, y0, dx: x - x0, dy: y - y0, start, end: length }
  })
  return {
    length,
    at(distance: number) {
      const s = segments.find((s) => s.end >= distance)!
      const fraction = (distance - s.start) / (s.end - s.start)
      return { x: s.x0 + s.dx * fraction, y: s.y0 + s.dy * fraction, dx: s.dx }
    },
  }
}
const paths = [
  route([107, 124], [166, 124], [166, 174], [347, 174], [347, 207]),
  route([255, 124], [314, 124], [314, 174], [388, 174], [388, 193]),
  route([403, 124], [452, 124], [452, 174], [429, 174], [429, 207]),
  route([107, 211], [166, 211], [166, 247], [363, 247], [363, 231]),
  route([255, 211], [314, 211], [314, 241], [412, 241], [412, 231]),
]
const desks = paths.map(() => 0)
const seats = paths.map((p) => p.length)
const speed = 78 // scene pixels per second

export function useMeeting(count: number, participating = 0b111) {
  const reduceMotion = useContext(ReduceMotion)
  const destinations = useMemo(
    () => seats.map((seat, i) => (participating & (1 << i) ? seat : 0)),
    [participating],
  )
  const [turn, setTurn] = useState(-1)
  const playing = turn >= 0
  const [positions, setPositions] = useState(desks)
  const progress = useRef(desks)
  const speaking = playing && positions === destinations
  useEffect(() => {
    const goal = playing ? destinations : desks
    const start = progress.current
    if (start === goal) return
    const motion = window.matchMedia('(prefers-reduced-motion: reduce)')
    const time = performance.now()
    let frame: number
    function advance(now: number) {
      const travel = (Math.max(0, now - time) * speed) / 1000
      const next = start.map((d, i) =>
        playing ? Math.min(d + travel, goal[i]) : Math.max(d - travel, 0),
      )
      if (reduceMotion || motion.matches || next.every((d, i) => d === goal[i])) {
        progress.current = goal
      } else {
        progress.current = next
        frame = requestAnimationFrame(advance)
      }
      setPositions(progress.current)
    }
    advance(time)
    return () => cancelAnimationFrame(frame)
  }, [playing, destinations, reduceMotion])

  useEffect(() => {
    if (!speaking) return
    const timer = window.setTimeout(() => setTurn(turn + 1 < count ? turn + 1 : -1), 3600)
    return () => window.clearTimeout(timer)
  }, [speaking, turn, count])

  function worker(i: number) {
    if (!paths[i]) return { x: 107 + 148 * (i % 3), y: 211, posture: 'home' }
    const d = positions[i]
    const { x, y, dx } = paths[i].at(d)
    const posture =
      d === 0
        ? 'home'
        : d === seats[i]
          ? 'seated'
          : (playing ? dx : -dx) < 0
            ? 'walking left'
            : 'walking'
    return { x, y, posture }
  }
  return { worker, playing, turn: speaking ? turn : -1, toggle: () => setTurn(playing ? -1 : 0) }
}

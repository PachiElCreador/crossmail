import { useId } from 'react'
import './theme.css'

export const themes = [
  ['original', 'Original', 'Midnight with iris accents'],
  ['graphite', 'Graphite', 'Charcoal with violet accents'],
  ['apricot', 'Apricot', 'Warm gray with soft orange'],
  ['sage', 'Sage', 'Deep pine with pale green'],
  ['silver', 'Silver', 'Black and silver'],
  ['lagoon', 'Lagoon', 'Slate with sky blue'],
] as const
export type Theme = (typeof themes)[number][0]

export function StudioMark() {
  const id = useId()
  return (
    <svg className="studio-mark" viewBox="0 0 96 96" aria-hidden="true">
      <defs>
        <linearGradient id={id} x2=".6" y2="1">
          <stop stopColor="var(--mark-top)" />
          <stop offset="1" stopColor="var(--mark-base)" />
        </linearGradient>
      </defs>
      <rect x="3" y="3" width="90" height="90" rx="24" fill={`url(#${id})`} />
      <path d="M20 31h11l45 34H64L20 32zm0 34 44-34h12L32 65z" fill="var(--mark-ink)" />
      <path
        d="M20 47V31h16M60 31h16v16M20 49v16h16m24 0h16V49"
        fill="none"
        stroke="var(--mark-ink)"
        strokeWidth="6"
        strokeLinejoin="round"
      />
      <path d="M41 48 64 31h12L47 53z" fill="var(--mark-fold)" />
      <path
        d="M60 31h16v16"
        fill="none"
        stroke="var(--mark-fold)"
        strokeWidth="6"
        strokeLinejoin="round"
      />
    </svg>
  )
}

import { useId } from 'react'

import { cn } from '@/lib/utils'

const MOTION = 'transition-transform duration-500 ease-[cubic-bezier(0.34,1.6,0.64,1)]'

/** The D: 78 tall, bars 17 thick, a 45-degree chevron whose top is cut by the circle. */
const D_PATH = 'M0 0H65.27A47 47 0 0 0 49.97 17H17V61H59.96L79.71 41.25H103.75L67 78H0Z'

/**
 * The convertly mark: a heavy D with a 45-degree chevron and a brand-coloured circle on its centre
 * line. Above the arrow the circle sits over the D, below it the D's lower arm sits over the
 * circle. One 4.5 gap (a real cut-out, so it works on any background) frees the D from the circle,
 * and the same width cuts the arrow into the circle. On hover of the nearest `group/logo` the
 * whole mark pops: moving any one part would break the equal gaps. `public/favicon.svg` and `public/logo.svg` are the
 * same drawing without the motion, so change all three together.
 */
export function LogoMark({ className }: { className?: string }) {
  const maskId = useId()
  return (
    <svg
      viewBox="0 -28 134 134"
      fill="none"
      aria-hidden="true"
      className={cn('size-8 overflow-visible', MOTION, 'group-hover/logo:scale-110', className)}
    >
      <mask id={maskId} maskUnits="userSpaceOnUse" x="-20" y="-40" width="180" height="160">
        <rect x="-20" y="-40" width="180" height="160" fill="#fff" />
        <path d={D_PATH} fill="#000" stroke="#000" strokeWidth="9" strokeLinejoin="round" />
        <path d="M17 39H81.96L59.96 61H17Z" fill="#000" />
        <path
          d="M44.5 39H109.18M95.75 25.57 109.18 39 95.75 52.43"
          stroke="#000"
          strokeWidth="4.5"
          strokeLinecap="round"
          strokeMiterlimit="10"
        />
      </mask>
      <circle cx="91.5" cy="39" r="42.5" mask={`url(#${maskId})`} className="fill-brand" />
      <path d={D_PATH} fill="currentColor" />
    </svg>
  )
}

/** Mark plus wordmark, for the header. Hovering it plays the motion. */
export function Logo({ className }: { className?: string }) {
  return (
    <span className={cn('group/logo flex items-center gap-2', className)}>
      <LogoMark className="size-8" />
      <span className="font-serif text-2xl tracking-tight">convertly</span>
    </span>
  )
}

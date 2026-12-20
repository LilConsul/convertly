import { CircleAlertIcon, CircleCheckIcon } from 'lucide-react'
import type { ReactNode } from 'react'
import { cn } from '@/lib/utils'

const TONES = {
  success: { className: 'text-success', Icon: CircleCheckIcon },
  error: { className: 'text-destructive', Icon: CircleAlertIcon },
} as const

/** A short status in its tone's colour, led by an icon so the colour is never the only cue. */
export function StatusLabel({ tone, children }: { tone: keyof typeof TONES; children: ReactNode }) {
  const { className, Icon } = TONES[tone]
  return (
    <span className={cn('inline-flex items-center gap-1 font-medium', className)}>
      <Icon aria-hidden="true" className="size-3.5 shrink-0" />
      {children}
    </span>
  )
}

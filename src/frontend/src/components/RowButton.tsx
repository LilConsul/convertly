import type { ReactNode } from 'react'
import { Button } from '@/components/ui/button'

/** A row's small outline action, with the touch target coarse pointers need. */
export function RowButton({
  onClick,
  children,
  disabled,
  'aria-label': ariaLabel,
}: {
  onClick: () => void
  children: ReactNode
  disabled?: boolean
  'aria-label'?: string
}) {
  return (
    <Button
      size="sm"
      variant="outline"
      className="pointer-coarse:min-h-11"
      onClick={onClick}
      disabled={disabled}
      aria-label={ariaLabel}
    >
      {children}
    </Button>
  )
}

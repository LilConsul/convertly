import { buttonVariants } from '@/components/ui/button'
import { cn } from '@/lib/utils'

/**
 * `buttonVariants` filled with `--brand`, for actions that produce something. The text is
 * `--foreground` in light, because `--brand-foreground` on `--brand` is only 2.39:1 there.
 */
export function brandButtonVariants(options?: Parameters<typeof buttonVariants>[0]) {
  return cn(
    buttonVariants(options),
    'bg-brand text-foreground hover:bg-brand/85 dark:text-brand-foreground',
  )
}

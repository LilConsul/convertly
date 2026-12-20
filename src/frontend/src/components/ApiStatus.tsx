import { RotateCw } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { useAppContext } from '@/lib/api/AppContext'
import { cn } from '@/lib/utils'

/** API health from the app context, with a button to check health and readiness again now. */
export function ApiStatus() {
  const { health, ready } = useAppContext()
  const { isFetching, isSuccess, data } = health

  return (
    <div className="flex items-center gap-2 text-sm">
      <span
        aria-hidden="true"
        className={cn(
          'size-2 rounded-full',
          isFetching && 'bg-muted-foreground animate-pulse',
          !isFetching && isSuccess && 'bg-brand',
          !isFetching && !isSuccess && 'bg-destructive',
        )}
      />
      <span className="text-muted-foreground">
        API{' '}
        <span className="text-foreground font-mono">
          {isFetching ? 'checking…' : isSuccess ? data.status : 'unreachable'}
        </span>
      </span>
      <Button
        variant="ghost"
        size="sm"
        onClick={() => {
          void health.refetch()
          void ready.refetch()
        }}
      >
        <RotateCw data-icon="inline-start" />
        Check again
      </Button>
    </div>
  )
}

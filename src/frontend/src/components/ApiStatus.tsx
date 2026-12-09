import { RotateCw } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { $api } from '@/lib/api/client'
import { cn } from '@/lib/utils'

/** Health of the API, checked on mount, on window focus and on demand. */
export function ApiStatus() {
  const { isFetching, isSuccess, refetch, data } = $api.useQuery(
    'get',
    '/api/v1/health',
    undefined,
    {
      // "Check again" is the retry; automatic retries would show "checking…" for seconds.
      retry: false,
    },
  )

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
      <Button variant="ghost" size="sm" onClick={() => void refetch()}>
        <RotateCw data-icon="inline-start" />
        Check again
      </Button>
    </div>
  )
}

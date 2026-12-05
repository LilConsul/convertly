import { RotateCw } from 'lucide-react'
import { useEffect, useState } from 'react'
import { Button } from '@/components/ui/button'
import { api } from '@/lib/api/client'
import { cn } from '@/lib/utils'

/** Health of the API, polled on mount and on demand. */
export function ApiStatus() {
  const [status, setStatus] = useState('checking…')

  const checkApi = () => {
    setStatus('checking…')
    api
      .GET('/api/v1/health')
      .then(({ data }) => setStatus(data?.status ?? 'unreachable'))
      .catch(() => setStatus('unreachable'))
  }

  useEffect(checkApi, [])

  return (
    <div className="flex items-center gap-2 text-sm">
      <span
        aria-hidden="true"
        className={cn(
          'size-2 rounded-full',
          status === 'ok' && 'bg-brand',
          status === 'unreachable' && 'bg-destructive',
          status === 'checking…' && 'bg-muted-foreground animate-pulse',
        )}
      />
      <span className="text-muted-foreground">
        API <span className="text-foreground font-mono">{status}</span>
      </span>
      <Button variant="ghost" size="sm" onClick={checkApi}>
        <RotateCw data-icon="inline-start" />
        Check again
      </Button>
    </div>
  )
}

import { ArrowRight } from 'lucide-react'
import { useEffect, useState } from 'react'
import { Badge } from '@/components/ui/badge'
import { Skeleton } from '@/components/ui/skeleton'
import { api } from '@/lib/api/client'
import type { components } from '@/lib/api/schema'

type FormatRow = components['schemas']['FormatRow']

type State = { kind: 'loading' } | { kind: 'error' } | { kind: 'ready'; rows: Row[] }

type Row = { source: string; targets: string[] }

/** Each source with the targets a live worker can run now; sources with none are left out. */
function availableRows(formats: FormatRow[]): Row[] {
  return formats
    .map(({ format, targets }) => ({
      source: format,
      targets: targets.filter((t) => t.available).map((t) => t.format),
    }))
    .filter((row) => row.targets.length > 0)
}

/** The conversions the live workers can run right now, from `/api/v1/formats`. */
export function FormatList() {
  const [state, setState] = useState<State>({ kind: 'loading' })

  useEffect(() => {
    api
      .GET('/api/v1/formats')
      .then(({ data }) =>
        setState(data ? { kind: 'ready', rows: availableRows(data.formats) } : { kind: 'error' }),
      )
      .catch(() => setState({ kind: 'error' }))
  }, [])

  if (state.kind === 'loading') {
    return (
      <div className="grid gap-3" aria-busy="true">
        <Skeleton className="h-7 w-2/3" />
        <Skeleton className="h-7 w-1/2" />
        <Skeleton className="h-7 w-3/5" />
      </div>
    )
  }

  if (state.kind === 'error') {
    return <p className="text-muted-foreground">Couldn’t load the supported formats.</p>
  }

  if (state.rows.length === 0) {
    return (
      <p className="text-muted-foreground">
        No worker is running right now, so no conversions are available.
      </p>
    )
  }

  return (
    <ul className="divide-border divide-y">
      {state.rows.map(({ source, targets }) => (
        <li key={source} className="grid grid-cols-[3.5rem_1rem_1fr] items-center gap-x-3 py-3">
          <span className="font-mono text-sm uppercase">{source}</span>
          <ArrowRight aria-label="converts to" className="text-brand size-4" />
          <span className="flex flex-wrap gap-1.5">
            {targets.map((target) => (
              <Badge key={target} variant="outline" className="font-mono uppercase">
                {target}
              </Badge>
            ))}
          </span>
        </li>
      ))}
    </ul>
  )
}

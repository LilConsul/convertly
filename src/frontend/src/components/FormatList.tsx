import { ArrowRight } from 'lucide-react'
import { Badge } from '@/components/ui/badge'
import { Skeleton } from '@/components/ui/skeleton'
import { $api } from '@/lib/api/client'
import type { components } from '@/lib/api/schema'

type Format = components['schemas']['FormatOut']

/** Target formats keyed by source format, both sorted alphabetically. */
function groupBySource(formats: Format[]): Array<[string, string[]]> {
  const groups = new Map<string, string[]>()
  for (const { source, target } of formats) {
    groups.set(source, [...(groups.get(source) ?? []), target])
  }
  return [...groups]
    .map(([source, targets]): [string, string[]] => [source, targets.sort()])
    .sort(([a], [b]) => a.localeCompare(b))
}

/** Every conversion the API supports, from `/api/v1/formats`. */
export function FormatList() {
  const { data, isPending, isLoadingError } = $api.useQuery('get', '/api/v1/formats', undefined, {
    // Formats change only when the server is redeployed.
    staleTime: Number.POSITIVE_INFINITY,
  })

  if (isPending) {
    return (
      <div className="grid gap-3" aria-busy="true">
        <Skeleton className="h-7 w-2/3" />
        <Skeleton className="h-7 w-1/2" />
        <Skeleton className="h-7 w-3/5" />
      </div>
    )
  }

  if (isLoadingError) {
    return <p className="text-muted-foreground">Couldn’t load the supported formats.</p>
  }

  if (data.length === 0) {
    return <p className="text-muted-foreground">No conversions are available yet.</p>
  }

  return (
    <ul className="divide-border divide-y">
      {groupBySource(data).map(([source, targets]) => (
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

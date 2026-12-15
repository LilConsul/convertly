import { ArrowRight } from 'lucide-react'
import { useMemo } from 'react'
import { Badge } from '@/components/ui/badge'
import { Skeleton } from '@/components/ui/skeleton'
import { useAppContext } from '@/lib/api/AppContext'

/** The conversions the live workers can run right now, from `/api/v1/formats`. */
export function FormatList() {
  const { data, isPending, isLoadingError } = useAppContext().formats
  // Each source with the targets a live worker can run now; sources with none are left out.
  const rows = useMemo(
    () =>
      (data?.formats ?? [])
        .map(({ format, label, targets }) => ({
          source: { format, label },
          targets: targets.filter((target) => target.available),
        }))
        .filter((row) => row.targets.length > 0),
    [data],
  )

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

  if (rows.length === 0) {
    return (
      <p className="text-muted-foreground">
        No worker is running right now, so no conversions are available.
      </p>
    )
  }

  return (
    <ul className="divide-border divide-y">
      {rows.map(({ source, targets }) => (
        <li
          key={source.format}
          className="grid grid-cols-[3.5rem_1rem_1fr] items-center gap-x-3 py-3"
        >
          <span className="font-mono text-sm">{source.label}</span>
          <ArrowRight aria-label="converts to" className="text-brand size-4" />
          <span className="flex flex-wrap gap-1.5">
            {targets.map((target) => (
              <Badge key={target.format} variant="outline" className="font-mono">
                {target.label}
              </Badge>
            ))}
          </span>
        </li>
      ))}
    </ul>
  )
}

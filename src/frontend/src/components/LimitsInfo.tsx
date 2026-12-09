import { Skeleton } from '@/components/ui/skeleton'
import { $api } from '@/lib/api/client'
import { formatBytes, formatDuration } from '@/lib/format'

/** Upload size limit and file retention, from `/api/v1/limits`. Renders nothing if unavailable. */
export function LimitsInfo() {
  const { data: limits, isLoadingError } = $api.useQuery('get', '/api/v1/limits', undefined, {
    // Limits change only when the server is redeployed.
    staleTime: Number.POSITIVE_INFINITY,
  })

  if (isLoadingError) {
    return null
  }

  const facts = [
    {
      label: 'Largest upload',
      value: limits && formatBytes(limits.max_upload_size),
    },
    {
      label: 'Files deleted after',
      value: limits && formatDuration(limits.file_ttl_seconds),
    },
  ]

  return (
    <dl className="grid grid-cols-2 gap-6">
      {facts.map(({ label, value }) => (
        <div key={label} className="flex flex-col gap-1">
          <dt className="text-muted-foreground text-xs tracking-widest uppercase">{label}</dt>
          <dd className="font-serif text-3xl">{value ?? <Skeleton className="mt-1 h-8 w-24" />}</dd>
        </div>
      ))}
    </dl>
  )
}

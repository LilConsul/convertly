import { useEffect, useState } from 'react'
import { Skeleton } from '@/components/ui/skeleton'
import { api } from '@/lib/api/client'
import type { components } from '@/lib/api/schema'
import { formatBytes, formatDuration } from '@/lib/format'

type Limits = components['schemas']['LimitsOut']

/** Upload size limit and file retention, from `/api/v1/limits`. Renders nothing if unavailable. */
export function LimitsInfo() {
  const [limits, setLimits] = useState<Limits | 'loading' | 'error'>('loading')

  useEffect(() => {
    api
      .GET('/api/v1/limits')
      .then(({ data }) => setLimits(data ?? 'error'))
      .catch(() => setLimits('error'))
  }, [])

  if (limits === 'error') {
    return null
  }

  const facts = [
    {
      label: 'Largest upload',
      value: limits === 'loading' ? null : formatBytes(limits.max_upload_size),
    },
    {
      label: 'Files deleted after',
      value: limits === 'loading' ? null : formatDuration(limits.file_ttl_seconds),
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

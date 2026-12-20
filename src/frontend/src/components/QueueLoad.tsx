import { useAppContext } from '@/lib/api/AppContext'
import { $api } from '@/lib/api/client'
import { queueLoadText } from '@/lib/converter/describe'

/** How busy the service is, from `GET /queue`; nothing while no conversion waits or it fails. */
export function QueueLoad() {
  const { health } = useAppContext()
  // The API gives `/queue` no ETag because it changes every second, so it is polled instead.
  const queue = $api.useQuery('get', '/api/v1/queue', undefined, { refetchInterval: 30_000 })
  const text = queue.data ? queueLoadText(queue.data.queues) : undefined
  if (text === undefined || health.isError) {
    return null
  }
  return <p className="text-muted-foreground text-sm">{text}</p>
}

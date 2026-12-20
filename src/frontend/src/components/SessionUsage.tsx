import { useQuery } from '@tanstack/react-query'
import { useAppContext } from '@/lib/api/AppContext'
import { usageQuery } from '@/lib/api/usage'
import { formatBytes, formatNumber } from '@/lib/format'

/** The session's storage and active conversions against its limits; nothing until both are known. */
export function SessionUsage() {
  const { session, health, limits } = useAppContext()
  const { data: usage } = useQuery(usageQuery(session.isSuccess))
  if (!usage || !limits.data || health.isError) {
    return null
  }
  const storage = `Storage ${formatBytes(usage.storage_used)} of ${formatBytes(limits.data.session_storage_quota)}`
  const active = `${formatNumber(usage.active_conversions)} of ${formatNumber(limits.data.max_active_conversions)} conversions active`
  return <p className="text-muted-foreground text-sm">{`${storage} • ${active}`}</p>
}

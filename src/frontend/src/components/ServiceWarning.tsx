import { useAppContext } from '@/lib/api/AppContext'
import { isErrorResponse, statusOf } from '@/lib/api/errors'

/**
 * The API's reasons when `GET /ready` answers 503, such as a queue without live workers. Only the
 * API's own answer counts: the client's stand-ins for an unreachable API or an nginx error page are
 * 503s too, with an empty `trace`, and health still shows its last success while it retries. It only
 * warns; conversions on a queue that has workers still run.
 */
export function ServiceWarning() {
  const { health, ready } = useAppContext()
  const error = ready.error
  const notReady =
    health.isSuccess && statusOf(error) === 503 && isErrorResponse(error) && error.trace !== ''
  return (
    // Stays mounted, because screen readers skip a live region that appears already filled.
    <p role="status" className="text-muted-foreground empty:hidden">
      {notReady
        ? `Some conversions may not start right now. ${error.errors.map(({ message }) => message).join(' ')}`
        : null}
    </p>
  )
}

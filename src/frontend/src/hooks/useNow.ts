import { useEffect, useState } from 'react'

// `setTimeout` fires at once for a longer delay, so a far instant is reached in steps.
const MAX_TIMEOUT_MS = 2_147_483_647

/**
 * The current time in epoch ms, refreshed when the earliest instant of `wakeAt` that is still in
 * the future passes. Between those instants it does not tick, so render times from it, not
 * countdowns.
 */
export function useNow(wakeAt: readonly number[]): number {
  const [now, setNow] = useState(Date.now)
  const next = Math.min(...wakeAt.filter((instant) => instant > now))

  // biome-ignore lint/correctness/useExhaustiveDependencies: `now` changes after a capped step that fell short of `next`, which needs the next timer.
  useEffect(() => {
    if (!Number.isFinite(next)) {
      return
    }
    // From the clock, not `now`: `now` is from the last wake-up, long ago for an instant added since.
    const timer = setTimeout(() => setNow(Date.now()), Math.min(next - Date.now(), MAX_TIMEOUT_MS))
    return () => clearTimeout(timer)
  }, [next, now])

  return now
}

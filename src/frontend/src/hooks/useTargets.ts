import { useAppContext } from '@/lib/api/AppContext'
import { targetsOf } from '@/lib/converter/targets'

/** The targets `source` converts to now, with the state of the formats query behind them. */
export function useTargets(source: string | undefined) {
  const formats = useAppContext().formats
  return {
    options: targetsOf(source, formats.data?.formats),
    isPending: formats.isPending,
    isLoadingError: formats.isLoadingError,
    refetch: () => void formats.refetch(),
  }
}

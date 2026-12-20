import { act, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { sessionQuery } from '@/lib/api/session'
import { refreshUsage } from '@/lib/api/usage'
import { createTestQueryClient, renderWithClient } from '@/test/queryClient'
import { errorBody, stubApi } from '@/test/stubApi'
import { SessionUsage } from './SessionUsage'

const usage = (storage_used: number, active_conversions: number) => ({
  expires_at: '2999-01-01T00:00:00Z',
  storage_used,
  active_conversions,
})
const limits = { session_storage_quota: 1e9, max_active_conversions: 10 }

const healthy = { '/api/v1/health': () => Response.json({ status: 'ok' }) }

// With the session already known, only the usage query requests `/session`.
function renderUsage() {
  const client = createTestQueryClient()
  client.setQueryData(sessionQuery.queryKey, usage(0, 0))
  renderWithClient(<SessionUsage />, client)
  return client
}

describe('SessionUsage', () => {
  it('shows storage and active conversions against the limits', async () => {
    stubApi({
      ...healthy,
      '/api/v1/session': () => Response.json(usage(12_300_000, 2)),
      '/api/v1/limits': () => Response.json(limits),
    })

    renderUsage()

    expect(
      await screen.findByText('Storage 12.3 MB of 1 GB • 2 of 10 conversions active'),
    ).toBeInTheDocument()
  })

  it('shows nothing until limits load', async () => {
    const fetchMock = stubApi({
      ...healthy,
      '/api/v1/session': () => Response.json(usage(12_300_000, 2)),
      '/api/v1/limits': () => new Promise<Response>(() => undefined),
    })

    renderUsage()

    await act(async () => {
      await Promise.resolve()
    })
    expect(fetchMock).toHaveBeenCalled()
    expect(screen.queryByText(/Storage/)).not.toBeInTheDocument()
  })

  it('shows nothing when usage fails', async () => {
    let answered = false
    stubApi({
      ...healthy,
      '/api/v1/session': () => {
        answered = true
        return Response.json(errorBody('internal_error', 500, 'Boom.'), { status: 500 })
      },
      '/api/v1/limits': () => Response.json(limits),
    })

    renderUsage()

    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 50))
    })
    expect(answered).toBe(true)
    expect(screen.queryByText(/Storage/)).not.toBeInTheDocument()
  })

  it('shows nothing while the API is unreachable', async () => {
    stubApi({
      '/api/v1/health': () => new Response(null, { status: 503 }),
      '/api/v1/session': () => Response.json(usage(1000, 0)),
      '/api/v1/limits': () => Response.json(limits),
    })

    renderUsage()

    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 50))
    })
    expect(screen.queryByText(/Storage/)).not.toBeInTheDocument()
  })

  it('updates after refreshUsage', async () => {
    let current = usage(1000, 0)
    stubApi({
      ...healthy,
      '/api/v1/session': () => Response.json(current),
      '/api/v1/limits': () => Response.json(limits),
    })
    const client = renderUsage()
    expect(
      await screen.findByText('Storage 1 kB of 1 GB • 0 of 10 conversions active'),
    ).toBeInTheDocument()

    current = usage(48_200, 1)
    await act(() => refreshUsage(client))

    expect(
      await screen.findByText('Storage 48.2 kB of 1 GB • 1 of 10 conversions active'),
    ).toBeInTheDocument()
  })
})

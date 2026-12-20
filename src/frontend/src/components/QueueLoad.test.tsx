import { act, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { renderWithClient } from '@/test/queryClient'
import { errorBody, stubApi } from '@/test/stubApi'
import { QueueLoad } from './QueueLoad'

const healthy = () => Response.json({ status: 'ok' })
const queue = (name: string, waiting: number, estimated_wait_seconds: number | null) => ({
  name,
  waiting,
  running: 1,
  workers: 1,
  slots: 1,
  average_wait_seconds: null,
  average_run_seconds: null,
  estimated_wait_seconds,
})

// Long enough for the queries to settle.
const settle = () =>
  act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 50))
  })

describe('QueueLoad', () => {
  it('shows the load while jobs wait', async () => {
    stubApi({
      '/api/v1/health': healthy,
      '/api/v1/queue': () =>
        Response.json({ queues: [queue('fast', 3, 12), queue('slow', 2, 95)] }),
    })

    renderWithClient(<QueueLoad />)

    expect(await screen.findByText('5 conversions waiting • Wait about 1.6 minutes')).toBeVisible()
  })

  it('shows nothing when nothing waits', async () => {
    stubApi({
      '/api/v1/health': healthy,
      '/api/v1/queue': () => Response.json({ queues: [queue('fast', 0, null)] }),
    })

    renderWithClient(<QueueLoad />)
    await settle()

    expect(screen.queryByText(/waiting/)).not.toBeInTheDocument()
  })

  it('shows nothing when /queue fails', async () => {
    stubApi({
      '/api/v1/health': healthy,
      '/api/v1/queue': () =>
        Response.json(errorBody('internal_error', 500, 'Boom.'), { status: 500 }),
    })

    renderWithClient(<QueueLoad />)
    await settle()

    expect(screen.queryByText(/waiting|Boom/)).not.toBeInTheDocument()
  })
})

import { act, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'
import { renderWithClient } from '@/test/queryClient'
import { errorBody, stubApi } from '@/test/stubApi'
import { ApiStatus } from './ApiStatus'
import { ServiceWarning } from './ServiceWarning'

const healthy = () => Response.json({ status: 'ok' })
const notReady =
  (...messages: string[]) =>
  () =>
    Response.json(
      {
        ...errorBody('service_unavailable', 503, messages[0] ?? ''),
        trace: 'req-1',
        errors: messages.map((message) => ({
          code: 'service_unavailable',
          message,
          more_info: '',
        })),
      },
      { status: 503 },
    )

// Long enough for the app context's queries to settle.
const settle = () =>
  act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 50))
  })

describe('ServiceWarning', () => {
  it('warns with the API’s reasons on 503', async () => {
    stubApi({
      '/api/v1/health': healthy,
      '/api/v1/ready': notReady(
        'No worker is live on the slow queue.',
        'The storage volume is full.',
      ),
    })

    renderWithClient(<ServiceWarning />)

    expect(
      await screen.findByText(
        'Some conversions may not start right now. No worker is live on the slow queue. The storage volume is full.',
      ),
    ).toHaveAttribute('role', 'status')
  })

  it('shows nothing when ready', async () => {
    stubApi({
      '/api/v1/health': healthy,
      '/api/v1/ready': () => Response.json({ status: 'ready' }),
    })

    renderWithClient(<ServiceWarning />)
    await settle()

    expect(screen.queryByText(/Some conversions/)).not.toBeInTheDocument()
  })

  it('shows nothing when the API is down', async () => {
    const down = () => Promise.reject(new TypeError('Failed to fetch'))
    stubApi({ '/api/v1/health': down, '/api/v1/ready': down })

    renderWithClient(<ServiceWarning />)
    await settle()

    expect(screen.queryByText(/Some conversions/)).not.toBeInTheDocument()
  })

  it('shows nothing for a 404', async () => {
    stubApi({
      '/api/v1/health': healthy,
      '/api/v1/ready': () =>
        Response.json(errorBody('not_found', 404, 'Not found.'), { status: 404 }),
    })

    renderWithClient(<ServiceWarning />)
    await settle()

    expect(screen.queryByText(/Some conversions/)).not.toBeInTheDocument()
  })

  it('shows nothing when only /ready could not be reached', async () => {
    // Health still holds its last success while its own retries run.
    stubApi({
      '/api/v1/health': healthy,
      '/api/v1/ready': () => Promise.reject(new TypeError('Failed to fetch')),
    })

    renderWithClient(<ServiceWarning />)
    await settle()

    expect(screen.queryByText(/Could not reach the server/)).not.toBeInTheDocument()
  })

  it('announces a warning that appears later in a region already mounted', async () => {
    const user = userEvent.setup()
    let ready = true
    stubApi({
      '/api/v1/health': healthy,
      '/api/v1/ready': () =>
        ready
          ? Response.json({ status: 'ready' })
          : notReady('No worker is live on the slow queue.')(),
    })
    const { container } = renderWithClient(
      <>
        <ApiStatus />
        <ServiceWarning />
      </>,
    )
    await settle()
    const region = container.querySelector('[role="status"]')
    expect(region).toBeEmptyDOMElement()

    ready = false
    await user.click(screen.getByRole('button', { name: 'Check again' }))

    expect(await screen.findByText(/No worker is live on the slow queue/)).toBe(region)
  })
})

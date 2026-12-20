import { screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'
import { renderWithClient } from '@/test/queryClient'
import { requestsTo, stubApi } from '@/test/stubApi'
import { ApiStatus } from './ApiStatus'

describe('ApiStatus', () => {
  it('shows the status from /api/v1/health', async () => {
    const fetchMock = stubApi({ '/api/v1/health': () => Response.json({ status: 'ok' }) })

    renderWithClient(<ApiStatus />)

    expect(await screen.findByText('ok')).toBeInTheDocument()
    expect(requestsTo(fetchMock, '/api/v1/health')).toEqual(['/api/v1/health'])
  })

  it('shows "unreachable" when the API returns an error status', async () => {
    stubApi({ '/api/v1/health': () => new Response(null, { status: 503 }) })

    renderWithClient(<ApiStatus />)

    expect(await screen.findByText('unreachable')).toBeInTheDocument()
  })

  it('shows "unreachable" when the request fails', async () => {
    stubApi({ '/api/v1/health': () => Promise.reject(new TypeError('Failed to fetch')) })

    renderWithClient(<ApiStatus />)

    expect(await screen.findByText('unreachable')).toBeInTheDocument()
  })

  it('checks the API again when the button is clicked', async () => {
    const user = userEvent.setup()
    let calls = 0
    const fetchMock = stubApi({
      '/api/v1/health': () => {
        calls += 1
        return calls === 1
          ? Promise.reject(new TypeError('Failed to fetch'))
          : Response.json({ status: 'ok' })
      },
    })

    renderWithClient(<ApiStatus />)
    expect(await screen.findByText('unreachable')).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: 'Check again' }))

    expect(await screen.findByText('ok')).toBeInTheDocument()
    expect(requestsTo(fetchMock, '/api/v1/health')).toEqual(['/api/v1/health', '/api/v1/health'])
  })

  it('checks readiness again when the button is clicked', async () => {
    const user = userEvent.setup()
    const fetchMock = stubApi({
      '/api/v1/health': () => Response.json({ status: 'ok' }),
      '/api/v1/ready': () => Response.json({ status: 'ready' }),
    })
    renderWithClient(<ApiStatus />)
    expect(await screen.findByText('ok')).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: 'Check again' }))

    await waitFor(() => expect(requestsTo(fetchMock, '/api/v1/ready')).toHaveLength(2))
  })
})

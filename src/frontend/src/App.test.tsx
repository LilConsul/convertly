import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import App from './App'

function mockFetch(...responses: Array<Response | Error>) {
  const fetchMock = vi.fn<typeof fetch>()
  for (const response of responses) {
    if (response instanceof Error) {
      fetchMock.mockRejectedValueOnce(response)
    } else {
      fetchMock.mockResolvedValueOnce(response)
    }
  }
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

/** Path of the n-th request; openapi-fetch calls `fetch` with a `Request`, not a URL string. */
function requestedPath(fetchMock: ReturnType<typeof mockFetch>, call = 0) {
  const input = fetchMock.mock.calls[call]?.[0]
  return input instanceof Request ? new URL(input.url).pathname : undefined
}

describe('App', () => {
  it('renders the heading and the API status from /api/health', async () => {
    const fetchMock = mockFetch(Response.json({ status: 'ok' }))

    render(<App />)

    expect(screen.getByRole('heading', { name: 'convertly' })).toBeInTheDocument()
    expect(await screen.findByText('ok')).toBeInTheDocument()
    expect(requestedPath(fetchMock)).toBe('/api/health')
  })

  it('shows "unreachable" when the API returns an error status', async () => {
    mockFetch(new Response(null, { status: 503 }))

    render(<App />)

    expect(await screen.findByText('unreachable')).toBeInTheDocument()
  })

  it('shows "unreachable" when the request fails', async () => {
    mockFetch(new TypeError('Failed to fetch'))

    render(<App />)

    expect(await screen.findByText('unreachable')).toBeInTheDocument()
  })

  it('checks the API again when the button is clicked', async () => {
    const user = userEvent.setup()
    const fetchMock = mockFetch(new TypeError('Failed to fetch'), Response.json({ status: 'ok' }))

    render(<App />)
    expect(await screen.findByText('unreachable')).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: 'Check again' }))

    expect(await screen.findByText('ok')).toBeInTheDocument()
    expect(fetchMock).toHaveBeenCalledTimes(2)
    expect(requestedPath(fetchMock, 1)).toBe('/api/health')
  })
})

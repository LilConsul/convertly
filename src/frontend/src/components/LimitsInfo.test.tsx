import { render, screen, waitFor } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { stubApi } from '@/test/stubApi'
import { LimitsInfo } from './LimitsInfo'

describe('LimitsInfo', () => {
  it('shows the upload limit and retention in readable units', async () => {
    stubApi({
      '/api/v1/limits': () =>
        Response.json({ max_upload_size: 52_428_800, file_ttl_seconds: 86_400 }),
    })

    render(<LimitsInfo />)

    expect(await screen.findByText('50 MB')).toBeInTheDocument()
    expect(screen.getByText('1 day')).toBeInTheDocument()
  })

  it('renders nothing when the limits cannot be loaded', async () => {
    const fetchMock = stubApi({ '/api/v1/limits': () => new Response(null, { status: 500 }) })

    const { container } = render(<LimitsInfo />)

    await waitFor(() => expect(fetchMock).toHaveBeenCalled())
    await waitFor(() => expect(container).toBeEmptyDOMElement())
  })
})

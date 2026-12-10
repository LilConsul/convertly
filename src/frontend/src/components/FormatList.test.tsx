import { act, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { createTestQueryClient, renderWithClient } from '@/test/queryClient'
import { stubApi } from '@/test/stubApi'
import { FormatList } from './FormatList'

describe('FormatList', () => {
  it('groups targets by source format in API order', async () => {
    stubApi({
      '/api/v1/formats': () =>
        Response.json([
          { converter: 'image', source: 'png', target: 'webp' },
          { converter: 'image', source: 'jpg', target: 'png' },
          { converter: 'image', source: 'png', target: 'jpg' },
        ]),
    })

    renderWithClient(<FormatList />)

    const rows = await screen.findAllByRole('listitem')
    expect(rows.map((row) => row.textContent)).toEqual(['PNGWebPJPEG', 'JPEGPNG'])
  })

  it('says so when no conversions are available', async () => {
    stubApi({ '/api/v1/formats': () => Response.json([]) })

    renderWithClient(<FormatList />)

    expect(await screen.findByText('No conversions are available yet.')).toBeInTheDocument()
  })

  it('keeps the loaded formats when a refetch fails', async () => {
    let calls = 0
    stubApi({
      '/api/v1/formats': () => {
        calls += 1
        return calls === 1
          ? Response.json([{ converter: 'image', source: 'png', target: 'jpg' }])
          : new Response(null, { status: 503 })
      },
    })
    const client = createTestQueryClient()

    renderWithClient(<FormatList />, client)
    expect(await screen.findByText('JPEG')).toBeInTheDocument()
    await act(() => client.refetchQueries())
    // TanStack's notifyManager delivers the result to components on a `setTimeout(0)`.
    await act(() => new Promise((resolve) => setTimeout(resolve, 0)))

    expect(calls).toBe(2)
    expect(screen.getByText('JPEG')).toBeInTheDocument()
    expect(screen.queryByText(/couldn’t load/i)).not.toBeInTheDocument()
  })

  it('shows an error when the formats cannot be loaded', async () => {
    stubApi({ '/api/v1/formats': () => new Response(null, { status: 500 }) })

    renderWithClient(<FormatList />)

    expect(await screen.findByText(/couldn’t load the supported formats/i)).toBeInTheDocument()
  })
})

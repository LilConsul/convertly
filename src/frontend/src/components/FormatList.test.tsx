import { act, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { createTestQueryClient, renderWithClient } from '@/test/queryClient'
import { stubApi } from '@/test/stubApi'
import { FormatList } from './FormatList'

const target = (format: string, available = true) => ({
  format,
  converter: 'image',
  available,
  reason: available ? null : 'No running worker can do this conversion.',
})

const row = (format: string, targets: ReturnType<typeof target>[]) => ({
  format,
  category: 'image',
  aliases: [],
  extensions: [`.${format}`],
  mime: `image/${format}`,
  targets,
})

describe('FormatList', () => {
  it('shows each source with its available targets, in the order the API gives', async () => {
    stubApi({
      '/api/v1/formats': () =>
        Response.json({
          formats: [
            row('jpg', [target('png')]),
            row('png', [target('jpg'), target('webp'), target('gif', false)]),
          ],
          converters: [],
        }),
    })

    renderWithClient(<FormatList />)

    const rows = await screen.findAllByRole('listitem')
    expect(rows.map((r) => r.textContent)).toEqual(['JPEGPNG', 'PNGJPEGWebP'])
  })

  it('leaves out a source whose targets are all unavailable', async () => {
    stubApi({
      '/api/v1/formats': () =>
        Response.json({
          formats: [row('jpg', [target('png', false)]), row('png', [target('jpg')])],
          converters: [],
        }),
    })

    renderWithClient(<FormatList />)

    const rows = await screen.findAllByRole('listitem')
    expect(rows.map((r) => r.textContent)).toEqual(['PNGJPEG'])
  })

  it('says so when no conversions are available', async () => {
    stubApi({
      '/api/v1/formats': () =>
        Response.json({ formats: [row('png', [target('jpg', false)])], converters: [] }),
    })

    renderWithClient(<FormatList />)

    expect(
      await screen.findByText('No worker is running right now, so no conversions are available.'),
    ).toBeInTheDocument()
  })

  it('keeps the loaded formats when a refetch fails', async () => {
    let calls = 0
    stubApi({
      '/api/v1/formats': () => {
        calls += 1
        return calls === 1
          ? Response.json({ formats: [row('png', [target('jpg')])], converters: [] })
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

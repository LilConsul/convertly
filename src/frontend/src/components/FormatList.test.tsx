import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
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

    render(<FormatList />)

    const rows = await screen.findAllByRole('listitem')
    expect(rows.map((r) => r.textContent)).toEqual(['jpgpng', 'pngjpgwebp'])
  })

  it('leaves out a source whose targets are all unavailable', async () => {
    stubApi({
      '/api/v1/formats': () =>
        Response.json({
          formats: [row('jpg', [target('png', false)]), row('png', [target('jpg')])],
          converters: [],
        }),
    })

    render(<FormatList />)

    const rows = await screen.findAllByRole('listitem')
    expect(rows.map((r) => r.textContent)).toEqual(['pngjpg'])
  })

  it('says so when no conversions are available', async () => {
    stubApi({
      '/api/v1/formats': () =>
        Response.json({ formats: [row('png', [target('jpg', false)])], converters: [] }),
    })

    render(<FormatList />)

    expect(
      await screen.findByText('No worker is running right now, so no conversions are available.'),
    ).toBeInTheDocument()
  })

  it('shows an error when the formats cannot be loaded', async () => {
    stubApi({ '/api/v1/formats': () => new Response(null, { status: 500 }) })

    render(<FormatList />)

    expect(await screen.findByText(/couldn’t load the supported formats/i)).toBeInTheDocument()
  })
})

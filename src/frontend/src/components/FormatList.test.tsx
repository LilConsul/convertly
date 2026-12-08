import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { stubApi } from '@/test/stubApi'
import { FormatList } from './FormatList'

describe('FormatList', () => {
  it('groups targets by source format, both sorted', async () => {
    stubApi({
      '/api/v1/formats': () =>
        Response.json([
          { converter: 'image', source: 'png', target: 'webp' },
          { converter: 'image', source: 'jpg', target: 'png' },
          { converter: 'image', source: 'png', target: 'jpg' },
        ]),
    })

    render(<FormatList />)

    const rows = await screen.findAllByRole('listitem')
    expect(rows.map((row) => row.textContent)).toEqual(['jpgpng', 'pngjpgwebp'])
  })

  it('says so when no conversions are available', async () => {
    stubApi({ '/api/v1/formats': () => Response.json([]) })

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

import { screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { renderWithClient } from '@/test/queryClient'
import App from './App'
import { requestedPaths, stubApi } from './test/stubApi'

describe('App', () => {
  it('renders the page and loads health, formats and limits from the API', async () => {
    const fetchMock = stubApi({
      '/api/v1/health': () => Response.json({ status: 'ok' }),
      '/api/v1/formats': () =>
        Response.json({
          formats: [
            {
              format: 'png',
              label: 'PNG',
              category: 'image',
              aliases: [],
              extensions: ['.png'],
              mime: 'image/png',
              targets: [
                { format: 'jpg', label: 'JPEG', converter: 'image', available: true, reason: null },
              ],
            },
          ],
          categories: [],
          converters: [],
        }),
      '/api/v1/limits': () =>
        Response.json({ max_upload_size: 100_000_000, file_ttl_seconds: 3600 }),
    })

    renderWithClient(<App />)

    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('Convert files')
    expect(await screen.findByText('ok')).toBeInTheDocument()
    expect(await screen.findByText('JPEG')).toBeInTheDocument()
    expect(await screen.findByText('100 MB')).toBeInTheDocument()
    expect(requestedPaths(fetchMock).toSorted()).toEqual([
      '/api/v1/formats',
      '/api/v1/health',
      '/api/v1/limits',
    ])
  })

  it('links to the API docs and the GitHub repository', () => {
    stubApi({})

    renderWithClient(<App />)

    expect(screen.getByRole('link', { name: 'API docs' })).toHaveAttribute('href', '/api/docs')
    for (const link of screen.getAllByRole('link', { name: /github/i })) {
      expect(link).toHaveAttribute('href', 'https://github.com/LilConsul/convertly')
    }
  })
})

import { screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { renderWithClient } from '@/test/queryClient'
import App from './App'
import { requestedPaths, stubApi } from './test/stubApi'

describe('App', () => {
  it('loads health, readiness, formats, limits and the queue and starts the session on start', async () => {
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
      '/api/v1/queue': () => Response.json({ queues: [] }),
      '/api/v1/ready': () => Response.json({ status: 'ready' }),
    })

    renderWithClient(<App />)

    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('Convert files')
    expect(await screen.findByText('ok')).toBeInTheDocument()
    expect(requestedPaths(fetchMock).toSorted()).toEqual([
      '/api/v1/formats',
      '/api/v1/health',
      '/api/v1/limits',
      '/api/v1/queue',
      '/api/v1/ready',
      '/api/v1/session',
    ])
  })

  it('shows only the heading and the converter, without the intro sections', () => {
    stubApi({})

    renderWithClient(<App />)

    expect(
      screen.getByRole('button', { name: 'Choose files, or drag and drop them here' }),
    ).toBeInTheDocument()
    expect(screen.queryByRole('heading', { name: 'What it handles' })).not.toBeInTheDocument()
    expect(screen.queryByRole('heading', { name: 'Supported conversions' })).not.toBeInTheDocument()
    expect(screen.queryByRole('listitem')).not.toBeInTheDocument()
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

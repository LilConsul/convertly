import { describe, expect, it } from 'vitest'
import { errorBody, stubApi } from '@/test/stubApi'
import { shareConversion } from './shareConversion'

const shareOut = { url: '/api/v1/shared/tok', expires_at: '2026-12-20T10:10:00Z' }
const answering = (response: () => Response) =>
  stubApi({ '/api/v1/conversions/c1/share': response })

describe('shareConversion', () => {
  it('posts to the conversion’s share path without a body', async () => {
    const fetchMock = answering(() => Response.json(shareOut, { status: 201 }))

    await shareConversion('c1')

    const request = fetchMock.mock.calls[0]?.[0]
    expect(request instanceof Request && new URL(request.url).pathname).toBe(
      '/api/v1/conversions/c1/share',
    )
    expect(request instanceof Request && request.method).toBe('POST')
    expect(request instanceof Request && (await request.text())).toBe('')
  })

  it('returns an absolute url', async () => {
    answering(() => Response.json(shareOut, { status: 201 }))

    await expect(shareConversion('c1', 'https://convertly.example')).resolves.toEqual({
      url: 'https://convertly.example/api/v1/shared/tok',
      expiresAt: '2026-12-20T10:10:00Z',
    })
  })

  it('rejects with the API error', async () => {
    const gone = errorBody('not_found', 404, 'The result is gone.')
    answering(() => Response.json(gone, { status: 404 }))

    await expect(shareConversion('c1')).rejects.toEqual(gone)
  })
})

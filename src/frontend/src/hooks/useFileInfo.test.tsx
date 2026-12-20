import { waitFor } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { fileList, fileOut } from '@/test/fileOut'
import { renderHookWithClient } from '@/test/queryClient'
import { errorBody, requestsTo, stubApi } from '@/test/stubApi'
import { useFileInfo } from './useFileInfo'

const file = fileOut()

describe('useFileInfo', () => {
  it('gives the file the API has', async () => {
    stubApi({
      '/api/v1/files': () => fileList(file),
    })

    const { result } = renderHookWithClient(() => useFileInfo('r1'))

    await waitFor(() => expect(result.current).toEqual(file))
  })

  it('gives null once the API no longer has the file', async () => {
    stubApi({
      '/api/v1/files': () =>
        Response.json(errorBody('not_found', 404, 'Not found.'), { status: 404 }),
    })

    const { result } = renderHookWithClient(() => useFileInfo('r1'))

    await waitFor(() => expect(result.current).toBeNull())
  })

  it('stays unknown when the request fails for another reason', async () => {
    const fetchMock = stubApi({
      '/api/v1/files': () =>
        Response.json(errorBody('service_unavailable', 503, 'Down.'), { status: 503 }),
    })

    const { result } = renderHookWithClient(() => useFileInfo('r1'))

    await waitFor(() => expect(requestsTo(fetchMock, '/api/v1/files')).toHaveLength(1))
    await new Promise((resolve) => setTimeout(resolve, 0))
    expect(result.current).toBeUndefined()
  })

  it('asks nothing without a file id', () => {
    const fetchMock = stubApi({})

    const { result } = renderHookWithClient(() => useFileInfo(null))

    expect(result.current).toBeUndefined()
    expect(requestsTo(fetchMock, '/api/v1/files')).toHaveLength(0)
  })
})

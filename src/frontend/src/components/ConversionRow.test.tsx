import { screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { WorkspaceConversion } from '@/hooks/useWorkspace'
import { conversionQuery } from '@/lib/converter/conversionState'
import type { ConversionState } from '@/lib/converter/types'
import { conversionOut } from '@/test/conversionOut'
import { fileList, fileOut } from '@/test/fileOut'
import { createTestQueryClient, renderWithClient } from '@/test/queryClient'
import { errorBody, requestedPaths, stubApi } from '@/test/stubApi'
import { ConversionRow } from './ConversionRow'

let fetchMock: ReturnType<typeof stubApi>
let resultExpiresAt = '2999-01-01T00:00:00Z'
let resultInfo = () => fileList(fileOut({ expires_at: resultExpiresAt }))
const defaultResultInfo = resultInfo

beforeEach(() => {
  resultExpiresAt = '2999-01-01T00:00:00Z'
  resultInfo = defaultResultInfo
  fetchMock = stubApi({
    '/api/v1/files': () => resultInfo(),
    '/api/v1/formats': () =>
      Response.json({
        categories: [],
        formats: [
          {
            format: 'png',
            extensions: ['.png'],
            targets: [{ format: 'webp', label: 'WebP', available: true }],
          },
        ],
      }),
    '/api/v1/conversions/c1': () => Response.json(conversionOut({ id: 'c1', status: 'cancelled' })),
  })
})

const conversion: WorkspaceConversion = {
  key: 'k1',
  target: 'webp',
  id: 'c1',
  waiting: false,
  error: null,
}

function renderRow(state: ConversionState | undefined, onRetry?: () => void) {
  const client = createTestQueryClient()
  if (state) {
    client.setQueryData(conversionQuery('c1').queryKey, state)
  }
  const rendered = renderWithClient(
    <ul>
      <ConversionRow name="a.png" conversion={conversion} onRetry={onRetry} />
    </ul>,
    client,
  )
  return { ...rendered, client }
}

describe('ConversionRow', () => {
  it('offers the result as a download named after the format', async () => {
    renderRow({ status: 'done', resultFileId: 'r1' })

    expect(await screen.findByRole('link', { name: 'Download WebP' })).toHaveAttribute(
      'href',
      '/api/v1/files/r1/content',
    )
  })

  it('shows a done result as Ready, with the format in the Download text', async () => {
    renderRow({ status: 'done', resultFileId: 'r1' })

    expect(await screen.findByText('Ready')).toHaveClass('text-success')
    expect(await screen.findByRole('link', { name: 'Download WebP' })).toHaveTextContent(
      /^Download WebP$/,
    )
  })

  it('downloads under the name the server gives', async () => {
    renderRow({ status: 'done', resultFileId: 'r1' })

    expect(await screen.findByRole('link', { name: 'Download WebP' })).toHaveAttribute(
      'download',
      '',
    )
  })

  it('shows the result size and when it expires', async () => {
    renderRow({ status: 'done', resultFileId: 'r1' })

    expect(await screen.findByText('Ready')).toBeVisible()
    expect(await screen.findByText(/^48\.2 kB • Expires /)).toBeVisible()
  })

  it('shows Expired and Convert again once the result expired', async () => {
    resultExpiresAt = new Date(Date.now() + 300).toISOString()
    const onRetry = vi.fn<() => void>()
    renderRow({ status: 'done', resultFileId: 'r1' }, onRetry)
    const user = userEvent.setup()
    expect(await screen.findByRole('link', { name: 'Download WebP' })).toBeVisible()

    expect(await screen.findByText('Expired', {}, { timeout: 2000 })).toBeVisible()
    expect(screen.queryByRole('link', { name: 'Download WebP' })).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Convert again' }))
    expect(onRetry).toHaveBeenCalledOnce()
  })

  it('shows Expired when the API no longer has the result', async () => {
    resultInfo = () => Response.json(errorBody('not_found', 404, 'Not found.'), { status: 404 })
    renderRow({ status: 'done', resultFileId: 'r1' }, () => undefined)

    expect(await screen.findByText('Expired')).toBeVisible()
    expect(screen.queryByRole('link', { name: 'Download WebP' })).not.toBeInTheDocument()
  })

  it('keeps Download when the result info cannot be fetched', async () => {
    resultInfo = () =>
      Response.json(errorBody('service_unavailable', 503, 'Down.'), { status: 503 })
    renderRow({ status: 'done', resultFileId: 'r1' })

    await waitFor(() => expect(requestedPaths(fetchMock)).toContain('/api/v1/files'))
    expect(await screen.findByText('Ready')).toBeVisible()
    expect(screen.getByRole('link', { name: 'Download WebP' })).toBeVisible()
  })

  it('never offers Download for a failed or cancelled conversion', async () => {
    const { unmount } = renderRow({ status: 'failed', message: 'Boom' })
    expect(await screen.findByText('Boom')).toBeVisible()
    expect(screen.queryByRole('link')).not.toBeInTheDocument()
    unmount()

    renderRow({ status: 'cancelled' })
    expect(await screen.findByText('Cancelled')).toBeVisible()
    expect(screen.queryByRole('link')).not.toBeInTheDocument()
  })

  it('offers nothing for an expired restored result', async () => {
    resultInfo = () => Response.json(errorBody('not_found', 404, 'Not found.'), { status: 404 })
    renderRow({ status: 'done', resultFileId: 'r1' })

    expect(await screen.findByText('Expired')).toBeVisible()
    expect(screen.queryByRole('button')).not.toBeInTheDocument()
  })

  it('cancels a running conversion', async () => {
    renderRow({ status: 'running', percent: 40 })
    const user = userEvent.setup()

    await user.click(await screen.findByRole('button', { name: 'Cancel' }))

    await waitFor(() => expect(requestedPaths(fetchMock)).toContain('/api/v1/conversions/c1'))
    const deletes = fetchMock.mock.calls.filter(([input]) => (input as Request).method === 'DELETE')
    expect(deletes).toHaveLength(1)
  })

  it('retries a failed conversion', async () => {
    const onRetry = vi.fn<() => void>()
    renderRow({ status: 'failed', message: 'Boom' }, onRetry)
    const user = userEvent.setup()

    expect(await screen.findByText('Boom')).toHaveClass('text-destructive')
    await user.click(screen.getByRole('button', { name: 'Retry' }))
    expect(onRetry).toHaveBeenCalledOnce()
  })

  it('offers no retry for a restored conversion', async () => {
    renderRow({ status: 'cancelled' })

    expect(await screen.findByText('Cancelled')).toBeVisible()
    expect(screen.queryByRole('button', { name: 'Retry' })).not.toBeInTheDocument()
  })

  it('shows a format waiting for a free slot without an action', async () => {
    renderWithClient(
      <ul>
        <ConversionRow
          name="a.png"
          conversion={{ ...conversion, id: null, waiting: true }}
          onRetry={() => undefined}
        />
      </ul>,
    )

    expect(await screen.findByText('Waiting for a free slot')).toBeVisible()
    expect(screen.queryByRole('button')).not.toBeInTheDocument()
  })

  it('announces the outcome with the file and the format', async () => {
    const { client } = renderRow({ status: 'running', percent: 40 })
    await screen.findByText('Converting 40%')

    client.setQueryData(conversionQuery('c1').queryKey, { status: 'done', resultFileId: 'r1' })

    expect(await screen.findByText('a.png to WebP is done')).toBeInTheDocument()
  })
})

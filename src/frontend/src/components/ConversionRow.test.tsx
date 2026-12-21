import { act, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { WorkspaceConversion } from '@/hooks/useWorkspace'
import { conversionQuery } from '@/lib/converter/conversionState'
import type { ConversionState } from '@/lib/converter/types'
import { formatDateTime } from '@/lib/format'
import { conversionOut } from '@/test/conversionOut'
import { fileList, fileOut } from '@/test/fileOut'
import { imageCatalog } from '@/test/formatsOut'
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
        converters: [],
        formats: [
          {
            format: 'png',
            extensions: ['.png'],
            targets: [{ format: 'webp', label: 'WebP', available: true }],
          },
        ],
      }),
    '/api/v1/conversions/c1': () => Response.json(conversionOut({ id: 'c1', status: 'cancelled' })),
    '/api/v1/conversions/c1/share': () =>
      Response.json(
        { url: '/api/v1/shared/tok', expires_at: '2999-01-01T00:00:00Z' },
        { status: 201 },
      ),
  })
})

const conversion: WorkspaceConversion = {
  key: 'k1',
  target: 'webp',
  id: 'c1',
  waiting: false,
  error: null,
  options: {},
  optionErrors: null,
}

function renderRow(
  state: ConversionState | undefined,
  onRetry?: () => void,
  shown: WorkspaceConversion = conversion,
  onOptionsChange?: () => void,
) {
  const client = createTestQueryClient()
  if (state) {
    client.setQueryData(conversionQuery('c1').queryKey, state)
  }
  const rendered = renderWithClient(
    <ul>
      <ConversionRow
        name="a.png"
        source="png"
        conversion={shown}
        uploadLive
        onRetry={onRetry}
        onOptionsChange={onOptionsChange}
      />
    </ul>,
    client,
  )
  return { ...rendered, client }
}

describe('ConversionRow', () => {
  it('shows the position and estimated start of a queued conversion', async () => {
    const start = new Date(Date.now() + 60 * 60_000)
    renderRow({ status: 'queued', position: 3, estimatedStart: start.toISOString() })

    expect(await screen.findByText('Queued, position 3')).toBeVisible()
    expect(screen.getByText(`Starts about ${formatDateTime(start, new Date())}`)).toBeVisible()
  })

  it('shows no estimate when it is null', async () => {
    renderRow({ status: 'queued', position: 3, estimatedStart: null })

    expect(await screen.findByText('Queued, position 3')).toBeVisible()
    expect(screen.queryByText(/Starts/)).not.toBeInTheDocument()
  })

  it('drops an estimate that arrives already passed by the clock', async () => {
    const { client } = renderRow({ status: 'queued', position: 1, estimatedStart: null })
    expect(await screen.findByText('Queued, position 1')).toBeVisible()
    const mounted = Date.now()
    vi.useFakeTimers({ toFake: ['Date'], now: mounted + 20 * 60_000 })

    try {
      const late: ConversionState = {
        status: 'queued',
        position: 2,
        estimatedStart: new Date(mounted + 15 * 60_000).toISOString(),
      }
      act(() => client.setQueryData(conversionQuery('c1').queryKey, late))

      await waitFor(() => expect(screen.getByText('Queued, position 2')).toBeVisible())
    } finally {
      vi.useRealTimers()
    }
  })

  it('drops the estimate once it has passed while still queued', async () => {
    renderRow({
      status: 'queued',
      position: 1,
      estimatedStart: new Date(Date.now() + 300).toISOString(),
    })
    expect(await screen.findByText(/Starts about/)).toBeVisible()

    await waitFor(() => expect(screen.queryByText(/Starts/)).not.toBeInTheDocument(), {
      timeout: 2000,
    })
    expect(screen.getByText('Queued, position 1')).toBeVisible()
  })

  it('shows Share only for a done conversion', async () => {
    renderRow({ status: 'done', resultFileId: 'r1' })

    expect(await screen.findByRole('button', { name: 'Share WebP' })).toBeEnabled()
  })

  it.each<ConversionState>([
    { status: 'running', percent: 40 },
    { status: 'failed', message: 'Broken.' },
    { status: 'cancelled' },
  ])('offers no Share while $status', async (state) => {
    renderRow(state, () => undefined)

    await screen.findByText('WebP')
    expect(screen.queryByRole('button', { name: 'Share WebP' })).not.toBeInTheDocument()
  })

  it('a restored done conversion can share', async () => {
    const user = userEvent.setup()
    renderRow({ status: 'done', resultFileId: 'r1' }, undefined)

    await user.click(await screen.findByRole('button', { name: 'Share WebP' }))

    expect(await screen.findByRole('textbox', { name: 'Share link for WebP' })).toHaveValue(
      `${window.location.origin}/api/v1/shared/tok`,
    )
  })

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

  it('says a zipped result downloads as a ZIP', async () => {
    resultInfo = () => fileList(fileOut({ name: 'a.zip', format: 'zip', category: 'archive' }))
    renderRow({ status: 'done', resultFileId: 'r1' })

    expect(await screen.findByRole('link', { name: 'Download WebP (ZIP)' })).toHaveAttribute(
      'href',
      '/api/v1/files/r1/content',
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
          source="png"
          conversion={{ ...conversion, id: null, waiting: true }}
          uploadLive
          onRetry={() => undefined}
          onOptionsChange={undefined}
        />
      </ul>,
    )

    expect(await screen.findByText('Waiting for a free slot')).toBeVisible()
    expect(screen.queryByRole('button')).not.toBeInTheDocument()
  })

  it('says a format waits for the file to be uploaded again once the upload is gone', async () => {
    renderWithClient(
      <ul>
        <ConversionRow
          name="a.png"
          source="png"
          conversion={{ ...conversion, id: null, waiting: true }}
          uploadLive={false}
          onRetry={() => undefined}
          onOptionsChange={undefined}
        />
      </ul>,
    )

    expect(await screen.findByText('Waiting for the file to be uploaded again')).toBeVisible()
    expect(screen.queryByRole('button')).not.toBeInTheDocument()
  })

  it('announces the outcome with the file and the format', async () => {
    const { client } = renderRow({ status: 'running', percent: 40 })
    await screen.findByText('Converting 40%')

    client.setQueryData(conversionQuery('c1').queryKey, { status: 'done', resultFileId: 'r1' })

    expect(await screen.findByText('a.png to WebP is done')).toBeInTheDocument()
  })

  describe('refused for invalid options', () => {
    const QUALITY_TOO_HIGH = '`options.quality`: Input should be less than or equal to 100.'
    const refused: WorkspaceConversion = {
      ...conversion,
      target: 'jpg',
      id: null,
      error: QUALITY_TOO_HIGH,
      options: { quality: 150 },
      optionErrors: { quality: QUALITY_TOO_HIGH },
    }

    beforeEach(() => {
      stubApi({ '/api/v1/formats': () => Response.json(imageCatalog) })
    })

    it('shows the form open with the value and the error under its field', async () => {
      const user = userEvent.setup()
      const onRetry = vi.fn()
      renderRow(undefined, onRetry, refused, vi.fn())

      const quality = await screen.findByRole('spinbutton', { name: 'Quality' })
      expect(quality).toHaveValue(150)
      expect(quality).toHaveAttribute('aria-invalid', 'true')
      expect(quality).toHaveAccessibleDescription(expect.stringContaining(QUALITY_TOO_HIGH))

      await user.click(screen.getByRole('button', { name: 'Retry' }))
      expect(onRetry).toHaveBeenCalledOnce()
    })

    it('opens the form without a field error when the API named no field', async () => {
      renderRow(undefined, vi.fn(), { ...refused, optionErrors: {} }, vi.fn())

      const quality = await screen.findByRole('spinbutton', { name: 'Quality' })
      expect(quality).not.toHaveAttribute('aria-invalid')
      expect(screen.getByText(QUALITY_TOO_HIGH)).toBeVisible()
    })

    it('shows no form on a restored row', async () => {
      renderRow(undefined, undefined, refused, undefined)

      expect(await screen.findByText(QUALITY_TOO_HIGH)).toBeInTheDocument()
      expect(screen.queryByRole('spinbutton', { name: 'Quality' })).not.toBeInTheDocument()
    })
  })
})

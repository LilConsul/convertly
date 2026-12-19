import { screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { WorkspaceConversion } from '@/hooks/useWorkspace'
import { conversionQuery } from '@/lib/converter/conversionState'
import type { ConversionState } from '@/lib/converter/types'
import { conversionOut } from '@/test/conversionOut'
import { createTestQueryClient, renderWithClient } from '@/test/queryClient'
import { requestedPaths, stubApi } from '@/test/stubApi'
import { ConversionRow } from './ConversionRow'

let fetchMock: ReturnType<typeof stubApi>

beforeEach(() => {
  fetchMock = stubApi({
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

    expect(await screen.findByText('Boom')).toBeVisible()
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

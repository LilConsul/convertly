import { QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { ReactNode } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { FileUpload, FileUploadPreviewContainer } from '@/components/FileUpload'
import { useConversion } from '@/hooks/useConversion'
import { useRestoredConversions } from '@/hooks/useRestoredConversions'
import { useUpload } from '@/hooks/useUpload'
import { useWorkspace, WorkspaceProvider } from '@/hooks/useWorkspace'
import { AppContextProvider } from '@/lib/api/AppContext'
import { startConversion } from '@/lib/converter/startConversion'
import type {
  ConversionState,
  RestoredConversion,
  UploadResult,
  UploadState,
} from '@/lib/converter/types'
import { createTestQueryClient } from '@/test/queryClient'
import { errorBody, stubApi } from '@/test/stubApi'
import { WorkspaceRow } from './WorkspaceRow'

vi.mock('@/hooks/useUpload', () => ({ useUpload: vi.fn() }))
vi.mock('@/hooks/useConversion', () => ({ useConversion: vi.fn() }))
vi.mock('@/hooks/useRestoredConversions', () => ({ useRestoredConversions: vi.fn() }))
vi.mock('@/lib/converter/startConversion', () => ({ startConversion: vi.fn() }))

const upload = vi.fn<(file: File) => Promise<UploadResult>>()
const abort = vi.fn<() => void>()
const cancel = vi.fn<() => void>()
let uploadState: UploadState = { status: 'idle' }
let liveState: ConversionState | undefined
let cancelError: string | null = null
let restored: RestoredConversion[] = []

beforeEach(() => {
  uploadState = { status: 'idle' }
  liveState = undefined
  cancelError = null
  restored = []
  upload.mockReturnValue(new Promise(() => undefined))
  vi.mocked(useUpload).mockImplementation(() => ({ state: uploadState, upload, abort }))
  vi.mocked(useConversion).mockImplementation((id) => ({
    state: id === null ? undefined : liveState,
    cancel,
    cancelError,
  }))
  vi.mocked(useRestoredConversions).mockImplementation(() => restored)
  vi.mocked(startConversion).mockResolvedValue('c1')
  stubApi({
    '/api/v1/formats': () =>
      Response.json({
        formats: [
          {
            format: 'png',
            extensions: ['.png'],
            targets: [{ format: 'jpg', label: 'JPEG', available: true }],
          },
          {
            format: 'jpg',
            extensions: ['.jpg'],
            targets: [{ format: 'png', label: 'PNG', available: true }],
          },
          {
            format: 'webp',
            extensions: ['.webp'],
            targets: [{ format: 'jpg', label: 'JPEG', available: true }],
          },
        ],
      }),
  })
})

function Rows() {
  const { items, add, convert } = useWorkspace()
  return (
    <FileUpload multiple onUpload={add}>
      <button type="button" onClick={() => add([new File(['x'], 'a.jpg')])}>
        Add
      </button>
      <button type="button" onClick={convert}>
        Go
      </button>
      <FileUploadPreviewContainer>
        {items.map((item) => (
          <WorkspaceRow key={item.key} item={item} />
        ))}
      </FileUploadPreviewContainer>
    </FileUpload>
  )
}

// A new element each call, so `rerender` renders the rows again with the mocks' current state.
const tree = () => (
  <WorkspaceProvider>
    <Rows />
  </WorkspaceProvider>
)

// `renderWithClient`'s `rerender` would drop its providers, so they come in as a wrapper here.
function renderTree() {
  const client = createTestQueryClient()
  return render(tree(), {
    wrapper: ({ children }: { children: ReactNode }) => (
      <QueryClientProvider client={client}>
        <AppContextProvider>{children}</AppContextProvider>
      </QueryClientProvider>
    ),
  })
}

async function renderRow() {
  const user = userEvent.setup()
  const { rerender } = renderTree()
  await user.click(screen.getByRole('button', { name: 'Add' }))
  return { user, rerender: () => rerender(tree()) }
}

async function uploadedRow() {
  upload.mockResolvedValue({ fileId: 'f1', format: 'jpg' })
  const rendered = await renderRow()
  await rendered.user.click(await screen.findByRole('radio', { name: 'PNG' }))
  return rendered
}

describe('WorkspaceRow', () => {
  it('uploads a new file once and shows it ready', async () => {
    upload.mockResolvedValue({ fileId: 'f1', format: 'jpg' })
    await renderRow()

    expect(await screen.findByText(/Ready/)).toBeVisible()
    expect(upload).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({ name: 'a.jpg' }))
  })

  it('aborts the upload when the row is removed', async () => {
    const { user } = await renderRow()
    await user.click(screen.getByRole('button', { name: 'Remove a.jpg' }))

    expect(abort).toHaveBeenCalled()
    expect(screen.queryByRole('listitem')).not.toBeInTheDocument()
  })

  it('drops a pick the detected format cannot produce', async () => {
    let finish: (result: UploadResult) => void = () => undefined
    upload.mockReturnValue(
      new Promise((resolve) => {
        finish = resolve
      }),
    )
    const { user } = await renderRow()
    await user.click(await screen.findByRole('radio', { name: 'PNG' }))

    finish({ fileId: 'f1', format: 'webp' })

    expect(await screen.findByRole('radio', { name: 'JPEG' })).not.toBeChecked()
    expect(screen.queryByRole('radio', { name: 'PNG' })).not.toBeInTheDocument()
  })

  it('shows a failed start with a Retry that starts it again', async () => {
    vi.mocked(startConversion).mockRejectedValueOnce(errorBody('unsupported', 400, 'Boom'))
    const { user } = await uploadedRow()

    await user.click(screen.getByRole('button', { name: 'Go' }))
    expect(await screen.findByText(/Boom/)).toBeVisible()

    await user.click(screen.getByRole('button', { name: 'Retry' }))
    await waitFor(() => expect(startConversion).toHaveBeenCalledTimes(2))
    expect(startConversion).toHaveBeenLastCalledWith(
      expect.objectContaining({ fileId: 'f1', target: 'png' }),
    )
  })

  it('shows a running conversion, locks the pick, and cancels it', async () => {
    liveState = { status: 'running', percent: 40 }
    const { user } = await uploadedRow()

    await user.click(screen.getByRole('button', { name: 'Go' }))
    expect(await screen.findByText(/To PNG • Converting 40%/)).toBeVisible()
    expect(screen.getByRole('radio', { name: 'PNG' })).toBeChecked()
    expect(screen.getByRole('radiogroup')).toHaveAttribute('aria-readonly', 'true')

    await user.click(screen.getByRole('button', { name: 'Cancel' }))
    expect(cancel).toHaveBeenCalledOnce()
  })

  it('says a cancel failed and still offers it', async () => {
    liveState = { status: 'running', percent: 40 }
    cancelError = 'Too many requests.'
    const { user } = await uploadedRow()

    await user.click(screen.getByRole('button', { name: 'Go' }))

    expect(await screen.findByText(/Couldn't cancel: Too many requests\./)).toBeVisible()
    expect(screen.getByText(/To PNG • Converting 40%/)).toBeVisible()
    expect(screen.getByRole('button', { name: 'Cancel' })).toBeVisible()
  })

  it('cancels a running conversion before removing its row', async () => {
    liveState = { status: 'running', percent: 40 }
    const { user } = await uploadedRow()
    await user.click(screen.getByRole('button', { name: 'Go' }))
    await screen.findByText(/Converting 40%/)

    await user.click(screen.getByRole('button', { name: 'Remove a.jpg' }))

    expect(cancel).toHaveBeenCalledOnce()
    expect(screen.queryByRole('listitem')).not.toBeInTheDocument()
  })

  it('offers a download once the conversion is done', async () => {
    liveState = { status: 'done', resultFileId: 'r1' }
    const { user } = await uploadedRow()

    await user.click(screen.getByRole('button', { name: 'Go' }))

    expect(await screen.findByRole('link', { name: 'Download' })).toHaveAttribute(
      'href',
      '/api/v1/files/r1/content',
    )
  })

  it('announces the outcome in the row', async () => {
    liveState = { status: 'running', percent: 40 }
    const { user, rerender } = await uploadedRow()
    await user.click(screen.getByRole('button', { name: 'Go' }))
    await screen.findByText(/Converting 40%/)

    liveState = { status: 'done', resultFileId: 'r1' }
    rerender()

    await waitFor(() =>
      expect(
        within(screen.getByRole('listitem')).getByText('a.jpg to PNG is done'),
      ).toBeInTheDocument(),
    )
  })

  it('shows a restored conversion by name, without a remove button or targets', async () => {
    restored = [{ conversionId: 'c9', name: 'old.png', target: 'jpg' }]
    renderTree()

    const row = await screen.findByRole('listitem')
    expect(within(row).getByText('old.png')).toBeVisible()
    expect(await within(row).findByText('To JPEG • Queued')).toBeVisible()
    expect(within(row).queryByRole('button', { name: /Remove/ })).not.toBeInTheDocument()
    expect(within(row).queryByRole('radiogroup')).not.toBeInTheDocument()
    expect(upload).not.toHaveBeenCalled()
  })
})

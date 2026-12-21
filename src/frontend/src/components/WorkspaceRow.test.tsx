import { QueryClientProvider } from '@tanstack/react-query'
import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { ReactNode } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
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
import { fileList, fileOut } from '@/test/fileOut'
import { imageCatalog } from '@/test/formatsOut'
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

afterEach(() => {
  vi.useRealTimers()
})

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
    '/api/v1/files': () => fileList(fileOut()),
    '/api/v1/formats': () =>
      Response.json({
        categories: [],
        converters: [],
        formats: [
          {
            format: 'png',
            extensions: ['.png'],
            targets: [{ format: 'jpg', label: 'JPEG', available: true }],
          },
          {
            format: 'jpg',
            extensions: ['.jpg'],
            targets: [
              { format: 'png', label: 'PNG', available: true },
              { format: 'webp', label: 'WebP', available: true },
            ],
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

async function pick(user: ReturnType<typeof userEvent.setup>, label: string) {
  await user.click(await screen.findByRole('combobox', { name: 'Output formats for a.jpg' }))
  await user.click(await screen.findByRole('option', { name: new RegExp(`^${label}`) }))
  await user.keyboard('{Escape}')
}

async function uploadedRow(...labels: string[]) {
  upload.mockResolvedValue({ fileId: 'f1', format: 'jpg', expiresAt: '2999-01-01T00:00:00Z' })
  const rendered = await renderRow()
  for (const label of labels.length > 0 ? labels : ['PNG']) {
    await pick(rendered.user, label)
  }
  return rendered
}

const fileRow = () => screen.getAllByRole('listitem')[0] as HTMLElement
const formatRows = () =>
  within(screen.getByRole('list', { name: 'Formats for a.jpg' })).getAllByRole('listitem')

describe('WorkspaceRow', () => {
  it('uploads a new file once and shows it ready', async () => {
    upload.mockResolvedValue({ fileId: 'f1', format: 'jpg', expiresAt: '2999-01-01T00:00:00Z' })
    await renderRow()

    expect(await screen.findByText(/Ready/)).toBeVisible()
    expect(upload).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({ name: 'a.jpg' }))
  })

  it('puts the format picker beside the name, before Delete', async () => {
    upload.mockResolvedValue({ fileId: 'f1', format: 'jpg', expiresAt: '2999-01-01T00:00:00Z' })
    await renderRow()

    const picker = await screen.findByRole('combobox', { name: 'Output formats for a.jpg' })
    const remove = screen.getByRole('button', { name: 'Delete a.jpg' })
    expect(picker.compareDocumentPosition(remove) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
  })

  it('shows when the upload expires', async () => {
    upload.mockResolvedValue({ fileId: 'f1', format: 'jpg', expiresAt: '2999-01-01T00:00:00Z' })
    await renderRow()

    expect(await screen.findByText(/Ready • Expires /)).toBeVisible()
  })

  it('offers Upload again once the upload expired, and uploads the file', async () => {
    upload.mockResolvedValueOnce({ fileId: 'f1', format: 'jpg', expiresAt: '2000-01-01T00:00:00Z' })
    const { user } = await renderRow()
    expect(await screen.findByText(/Expired/)).toBeVisible()

    upload.mockResolvedValueOnce({ fileId: 'f2', format: 'jpg', expiresAt: '2999-01-01T00:00:00Z' })
    await user.click(screen.getByRole('button', { name: 'Upload again' }))

    expect(await screen.findByText(/Ready/)).toBeVisible()
    expect(upload).toHaveBeenCalledTimes(2)
    expect(screen.queryByRole('button', { name: 'Upload again' })).not.toBeInTheDocument()
  })

  it('shows the progress and the failure of Upload again', async () => {
    upload.mockResolvedValueOnce({ fileId: 'f1', format: 'jpg', expiresAt: '2000-01-01T00:00:00Z' })
    const { user, rerender } = await renderRow()
    await screen.findByText(/Expired/)
    upload.mockReturnValueOnce(new Promise(() => undefined))

    await user.click(screen.getByRole('button', { name: 'Upload again' }))
    uploadState = { status: 'uploading', progress: 40 }
    rerender()
    expect(await screen.findByText(/Uploading 40%/)).toBeVisible()
    expect(screen.queryByRole('button', { name: 'Upload again' })).not.toBeInTheDocument()

    uploadState = { status: 'error', message: 'The file is too large.' }
    rerender()
    expect(await screen.findByText(/The file is too large\./)).toBeVisible()
    expect(screen.getByRole('button', { name: 'Retry' })).toBeVisible()
  })

  it('keeps the picked formats while the upload is expired', async () => {
    upload.mockResolvedValue({ fileId: 'f1', format: 'jpg', expiresAt: '2000-01-01T00:00:00Z' })
    const { user } = await renderRow()
    await pick(user, 'PNG')

    expect(await screen.findByText(/Expired/)).toBeVisible()
    expect(screen.getByRole('combobox', { name: 'Output formats for a.jpg' })).toBeVisible()
    expect(formatRows().map((row) => row.textContent)).toEqual(['PNG Will convert'])
  })

  it('aborts the upload when the row is removed', async () => {
    const { user } = await renderRow()
    await user.click(screen.getByRole('button', { name: 'Delete a.jpg' }))

    expect(abort).toHaveBeenCalled()
    expect(screen.queryByRole('listitem')).not.toBeInTheDocument()
  })

  it('shows why the file could not be deleted', async () => {
    const inUse = errorBody('file_in_use', 409, 'A conversion still uses this file; retry later.')
    vi.mocked(fetch).mockImplementation(async (input) =>
      input instanceof Request && input.method === 'DELETE'
        ? Response.json(inUse, { status: 409 })
        : fileList(fileOut()),
    )
    upload.mockResolvedValue({ fileId: 'f1', format: 'jpg', expiresAt: '2999-01-01T00:00:00Z' })
    const { user } = await renderRow()
    await screen.findByText(/Ready/)
    vi.useFakeTimers({ shouldAdvanceTime: true })

    await user.click(screen.getByRole('button', { name: 'Delete a.jpg' }))
    await act(() => vi.advanceTimersByTimeAsync(8_000))

    expect(
      await screen.findByText("Couldn't delete: A conversion still uses this file; retry later."),
    ).toBeVisible()
    expect(fileRow()).toBeInTheDocument()
  })

  it('drops a pick the detected format cannot produce', async () => {
    let finish: (result: UploadResult) => void = () => undefined
    upload.mockReturnValue(
      new Promise((resolve) => {
        finish = resolve
      }),
    )
    const { user } = await renderRow()
    await pick(user, 'PNG')
    expect(formatRows().map((row) => row.textContent)).toEqual(['PNG Will convert'])

    finish({ fileId: 'f1', format: 'webp', expiresAt: '2999-01-01T00:00:00Z' })

    await waitFor(() =>
      expect(screen.queryByRole('list', { name: 'Formats for a.jpg' })).not.toBeInTheDocument(),
    )
    await user.click(screen.getByRole('combobox', { name: 'Output formats for a.jpg' }))
    expect(screen.queryByRole('option', { name: /^PNG/ })).not.toBeInTheDocument()
  })

  it('shows one result row per started format and a "Will convert" row per pick', async () => {
    liveState = { status: 'queued', position: null, estimatedStart: null }
    const { user } = await uploadedRow('PNG')
    await user.click(screen.getByRole('button', { name: 'Go' }))
    await pick(user, 'WebP')

    await waitFor(() =>
      expect(formatRows().map((row) => row.textContent)).toEqual([
        'PNG QueuedCancel',
        'WebP Will convert',
      ]),
    )
  })

  it('shows a failed start with a Retry that starts it again', async () => {
    vi.mocked(startConversion).mockRejectedValueOnce(errorBody('unsupported', 400, 'Boom'))
    const { user } = await uploadedRow()

    await user.click(screen.getByRole('button', { name: 'Go' }))
    expect(await screen.findByText('Boom')).toBeVisible()

    await user.click(screen.getByRole('button', { name: 'Retry' }))
    await waitFor(() => expect(startConversion).toHaveBeenCalledTimes(2))
    expect(startConversion).toHaveBeenLastCalledWith(
      expect.objectContaining({ fileId: 'f1', target: 'png' }),
    )
  })

  it('starts a format with the options set under it', async () => {
    const [png] = imageCatalog.formats
    stubApi({
      '/api/v1/files': () => fileList(fileOut()),
      '/api/v1/formats': () =>
        Response.json({
          ...imageCatalog,
          formats: [{ ...png, format: 'jpg', extensions: ['.jpg'] }],
        }),
    })
    const { user } = await uploadedRow('JPEG')

    await user.click(screen.getByRole('button', { name: 'Options for JPEG' }))
    await user.type(screen.getByRole('spinbutton', { name: 'Quality' }), '85')
    await user.click(screen.getByRole('button', { name: 'Go' }))

    await waitFor(() =>
      expect(startConversion).toHaveBeenCalledWith(
        expect.objectContaining({ target: 'jpg', options: { quality: 85 } }),
      ),
    )
  })

  it('retries only the failed format', async () => {
    vi.mocked(startConversion)
      .mockResolvedValueOnce('c1')
      .mockRejectedValueOnce(errorBody('unsupported', 400, 'Boom'))
    liveState = { status: 'done', resultFileId: 'r1' }
    const { user } = await uploadedRow('PNG', 'WebP')
    await user.click(screen.getByRole('button', { name: 'Go' }))
    await screen.findByText('Boom')

    await user.click(within(formatRows()[1] as HTMLElement).getByRole('button', { name: 'Retry' }))

    await waitFor(() => expect(startConversion).toHaveBeenCalledTimes(3))
    expect(startConversion).toHaveBeenLastCalledWith(expect.objectContaining({ target: 'webp' }))
    expect(
      within(formatRows()[0] as HTMLElement).getByRole('link', { name: 'Download PNG' }),
    ).toBeVisible()
  })

  it('shows a running conversion, keeps it in the picker, and cancels it', async () => {
    liveState = { status: 'running', percent: 40 }
    const { user } = await uploadedRow()

    await user.click(screen.getByRole('button', { name: 'Go' }))
    expect(await screen.findByText('Converting 40%')).toBeVisible()
    expect(screen.getByRole('progressbar', { name: 'Converting a.jpg to PNG' })).toBeVisible()
    await user.click(screen.getByRole('combobox', { name: 'Output formats for a.jpg' }))
    expect(await screen.findByRole('option', { name: /^PNG/ })).toHaveAttribute(
      'aria-disabled',
      'true',
    )
    await user.keyboard('{Escape}')

    await user.click(screen.getByRole('button', { name: 'Cancel' }))
    expect(cancel).toHaveBeenCalledOnce()
  })

  it('says a cancel failed and still offers it', async () => {
    liveState = { status: 'running', percent: 40 }
    cancelError = 'Too many requests.'
    const { user } = await uploadedRow()

    await user.click(screen.getByRole('button', { name: 'Go' }))

    expect(await screen.findByText(/Couldn't cancel: Too many requests\./)).toHaveClass(
      'text-destructive',
    )
    expect(screen.getByText('Converting 40%')).toBeVisible()
    expect(screen.getByRole('button', { name: 'Cancel' })).toBeVisible()
  })

  it('offers a download named after the format once the conversion is done', async () => {
    liveState = { status: 'done', resultFileId: 'r1' }
    const { user } = await uploadedRow()

    await user.click(screen.getByRole('button', { name: 'Go' }))

    expect(await screen.findByRole('link', { name: 'Download PNG' })).toHaveAttribute(
      'href',
      '/api/v1/files/r1/content',
    )
  })

  it('announces the outcome in the format row', async () => {
    liveState = { status: 'running', percent: 40 }
    const { user, rerender } = await uploadedRow()
    await user.click(screen.getByRole('button', { name: 'Go' }))
    await screen.findByText('Converting 40%')

    liveState = { status: 'done', resultFileId: 'r1' }
    rerender()

    await waitFor(() =>
      expect(
        within(formatRows()[0] as HTMLElement).getByText('a.jpg to PNG is done'),
      ).toBeInTheDocument(),
    )
  })

  it('a restored item shows its conversions without a picker or Retry', async () => {
    restored = [
      { conversionId: 'c8', fileId: 'f9', name: 'old.png', target: 'jpg' },
      { conversionId: 'c9', fileId: 'f9', name: 'old.png', target: 'webp' },
    ]
    renderTree()

    expect(await screen.findByText('old.png')).toBeVisible()
    const row = fileRow()
    const formats = within(row).getByRole('list', { name: 'Formats for old.png' })
    expect(within(formats).getAllByRole('listitem')).toHaveLength(2)
    expect(within(row).queryByRole('combobox')).not.toBeInTheDocument()
    expect(within(row).queryByRole('button', { name: 'Retry' })).not.toBeInTheDocument()
    expect(upload).not.toHaveBeenCalled()
  })

  it('deletes a restored file and its row', async () => {
    const user = userEvent.setup()
    restored = [{ conversionId: 'c8', fileId: 'f9', name: 'old.png', target: 'jpg' }]
    renderTree()

    await user.click(await screen.findByRole('button', { name: 'Delete old.png' }))

    await waitFor(() => expect(screen.queryByText('old.png')).not.toBeInTheDocument())
    const deleted = vi
      .mocked(fetch)
      .mock.calls.flatMap(([input]) =>
        input instanceof Request && input.method === 'DELETE' ? [new URL(input.url).pathname] : [],
      )
    expect(deleted).toEqual(['/api/v1/files/f9'])
  })

  it('shows a file as deleting, without its remove button, while the delete runs', async () => {
    const user = userEvent.setup()
    // The delete never answers, so the row stays mid-delete.
    vi.mocked(fetch).mockImplementation((input) =>
      input instanceof Request && input.method === 'DELETE'
        ? new Promise(() => undefined)
        : Promise.resolve(fileList(fileOut())),
    )
    restored = [{ conversionId: 'c8', fileId: 'f9', name: 'old.png', target: 'jpg' }]
    renderTree()

    await user.click(await screen.findByRole('button', { name: 'Delete old.png' }))

    expect(await screen.findByText('Deleting…')).toBeVisible()
    expect(screen.queryByRole('button', { name: 'Delete old.png' })).not.toBeInTheDocument()
  })

  it('shows why a restored file could not be deleted', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime })
    const inUse = errorBody('file_in_use', 409, 'A conversion still uses this file; retry later.')
    vi.mocked(fetch).mockImplementation(async (input) =>
      input instanceof Request && input.method === 'DELETE'
        ? Response.json(inUse, { status: 409 })
        : fileList(fileOut()),
    )
    restored = [{ conversionId: 'c8', fileId: 'f9', name: 'old.png', target: 'jpg' }]
    renderTree()

    await user.click(await screen.findByRole('button', { name: 'Delete old.png' }))
    await act(() => vi.advanceTimersByTimeAsync(8_000))

    expect(
      await screen.findByText("Couldn't delete: A conversion still uses this file; retry later."),
    ).toBeVisible()
  })
})

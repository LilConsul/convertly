import { fireEvent, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { useConversion } from '@/hooks/useConversion'
import { useRestoredConversions } from '@/hooks/useRestoredConversions'
import { useUpload } from '@/hooks/useUpload'
import { startConversion } from '@/lib/converter/startConversion'
import type { ConversionState, RestoredConversion, UploadResult } from '@/lib/converter/types'
import { fileDrag } from '@/test/fileDrag'
import { fileList, fileOut } from '@/test/fileOut'
import { renderWithClient } from '@/test/queryClient'
import { errorBody, stubApi } from '@/test/stubApi'
import { ConverterWorkspace } from './ConverterWorkspace'

vi.mock('@/hooks/useUpload', () => ({ useUpload: vi.fn() }))
vi.mock('@/hooks/useConversion', () => ({ useConversion: vi.fn() }))
vi.mock('@/hooks/useRestoredConversions', () => ({ useRestoredConversions: vi.fn() }))
vi.mock('@/lib/converter/startConversion', () => ({ startConversion: vi.fn() }))

const upload = vi.fn<(file: File) => Promise<UploadResult>>()
let liveState: ConversionState | undefined
let restored: RestoredConversion[] = []

beforeEach(() => {
  liveState = undefined
  restored = []
  upload.mockImplementation(async (file) => ({
    fileId: `id-${file.name}`,
    format: 'md',
    expiresAt: '2999-01-01T00:00:00Z',
  }))
  vi.mocked(useUpload).mockImplementation(() => ({
    state: { status: 'idle' },
    upload,
    abort: () => undefined,
  }))
  vi.mocked(useConversion).mockImplementation((id) => ({
    state: id === null ? undefined : liveState,
    cancel: () => undefined,
    cancelError: null,
  }))
  vi.mocked(useRestoredConversions).mockImplementation(() => restored)
  vi.mocked(startConversion).mockImplementation(async ({ fileId }) => `c-${fileId}`)
})

const formatsBody = {
  formats: [
    {
      format: 'md',
      label: 'Markdown',
      category: 'document',
      aliases: [],
      extensions: ['.md'],
      mime: 'text/markdown',
      targets: [
        { format: 'html', label: 'HTML', converter: 'pandoc', available: true, reason: null },
        { format: 'pdf', label: 'PDF', converter: 'pandoc', available: true, reason: null },
      ],
    },
  ],
  categories: [],
  converters: [],
}

function stubWorkspaceApi(
  health = () => Response.json({ status: 'ok' }),
  maxUploadSize = 50_000_000,
  formats: object = formatsBody,
  ready = () => Response.json({ status: 'ready' }),
) {
  return stubApi({
    '/api/v1/health': health,
    '/api/v1/ready': ready,
    '/api/v1/limits': () =>
      Response.json({ max_upload_size: maxUploadSize, file_ttl_seconds: 86_400 }),
    '/api/v1/formats': () => Response.json(formats),
    '/api/v1/files': () => fileList(fileOut({ id: 'out' })),
  })
}

function fileInput() {
  const input = document.querySelector<HTMLInputElement>('input[type="file"]')
  if (!input) {
    throw new Error('No file input rendered')
  }
  return input
}

const markdown = (name: string) => new File(['# hi'], name, { type: 'text/markdown' })

async function addFiles(user: ReturnType<typeof userEvent.setup>, ...names: string[]) {
  await waitFor(() => expect(fileInput()).toBeEnabled())
  await user.upload(fileInput(), names.map(markdown))
}

const render = () => renderWithClient(<ConverterWorkspace />)

async function pick(user: ReturnType<typeof userEvent.setup>, fileName: string, label: string) {
  await user.click(await screen.findByRole('combobox', { name: `Output formats for ${fileName}` }))
  await user.click(await screen.findByRole('option', { name: new RegExp(`^${label}`) }))
  await user.keyboard('{Escape}')
}

describe('ConverterWorkspace', () => {
  it('starts with the drop zone only', () => {
    stubWorkspaceApi()
    render()

    expect(screen.queryByRole('heading', { name: 'Convert a file' })).not.toBeInTheDocument()
    expect(screen.getByText('Choose files')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /^Convert/ })).not.toBeInTheDocument()
  })

  it('says in the empty state when formats can be picked', () => {
    stubWorkspaceApi()
    render()

    expect(
      screen.getByText('Once a file is added, pick the formats to convert it to.'),
    ).toBeInTheDocument()
  })

  it('opens the file dialog from the add-more strip', async () => {
    stubWorkspaceApi()
    const user = userEvent.setup()
    render()
    await addFiles(user, 'a.md')
    const click = vi.spyOn(fileInput(), 'click')

    await user.click(screen.getByRole('button', { name: 'Drop more files anywhere or browse' }))

    expect(click).toHaveBeenCalled()
  })

  it('shows a card per file and uploads each', async () => {
    stubWorkspaceApi()
    const user = userEvent.setup()
    render()

    await addFiles(user, 'a.md', 'b.md')

    expect(await screen.findByText('a.md')).toBeInTheDocument()
    expect(screen.getByText('b.md')).toBeInTheDocument()
    expect(screen.getAllByRole('listitem')).toHaveLength(2)
    expect(upload).toHaveBeenCalledTimes(2)
  })

  it('adds dropped files while files are listed', async () => {
    stubWorkspaceApi()
    const user = userEvent.setup()
    render()
    await addFiles(user, 'a.md')
    const dropped = fileDrag([markdown('b.md')])

    fireEvent.dragEnter(document.body, dropped)
    fireEvent.drop(await screen.findByText(/^Drop to add/), dropped)

    expect(await screen.findByText('b.md')).toBeInTheDocument()
    expect(screen.getByText('a.md')).toBeInTheDocument()
  })

  it('labels the button with the number of formats to convert', async () => {
    stubWorkspaceApi()
    const user = userEvent.setup()
    render()
    await addFiles(user, 'a.md', 'b.md')
    await screen.findAllByRole('combobox')
    expect(screen.getByRole('button', { name: 'Convert' })).toBeDisabled()

    await pick(user, 'a.md', 'HTML')
    expect(await screen.findByRole('button', { name: 'Convert 1 format' })).toBeEnabled()
    await pick(user, 'a.md', 'PDF')
    await pick(user, 'b.md', 'HTML')
    expect(screen.getByRole('button', { name: 'Convert 3 formats' })).toBeEnabled()
  })

  it('does not count a file whose upload has not finished', async () => {
    stubWorkspaceApi()
    upload.mockReturnValue(new Promise(() => undefined))
    const user = userEvent.setup()
    render()
    await addFiles(user, 'a.md')

    await pick(user, 'a.md', 'HTML')

    expect(screen.getByRole('button', { name: 'Convert' })).toBeDisabled()
  })

  it('starts each ready file once, even on a double click', async () => {
    stubWorkspaceApi()
    const user = userEvent.setup()
    render()
    await addFiles(user, 'a.md', 'b.md')
    await pick(user, 'a.md', 'PDF')
    await pick(user, 'b.md', 'PDF')

    await user.dblClick(screen.getByRole('button', { name: 'Convert 2 formats' }))

    await waitFor(() => expect(startConversion).toHaveBeenCalledTimes(2))
    expect(startConversion).toHaveBeenCalledWith(
      expect.objectContaining({ fileId: 'id-a.md', target: 'pdf' }),
    )
    expect(startConversion).toHaveBeenCalledWith(
      expect.objectContaining({ fileId: 'id-b.md', target: 'pdf' }),
    )
    expect(await screen.findAllByText('Queued')).toHaveLength(2)
  })

  it('leaves the drop zone behind when the last file is removed', async () => {
    stubWorkspaceApi()
    const user = userEvent.setup()
    render()
    await addFiles(user, 'a.md')

    await user.click(await screen.findByRole('button', { name: 'Delete a.md' }))

    await waitFor(() => expect(screen.queryByText('a.md')).not.toBeInTheDocument())
    expect(screen.getByText('Choose files')).toBeInTheDocument()
  })

  it('says when the API is unreachable and disables the picker', async () => {
    stubWorkspaceApi(() => new Response(null, { status: 503 }))
    render()

    expect(await screen.findByText('The converter can’t be reached right now.')).toBeInTheDocument()
    expect(fileInput()).toBeDisabled()
  })

  it('Convert stays enabled while the service is not ready', async () => {
    const slowQueueDown = errorBody(
      'service_unavailable',
      503,
      'No worker is live on the slow queue.',
    )
    stubWorkspaceApi(undefined, undefined, undefined, () =>
      Response.json({ ...slowQueueDown, trace: 'req-1' }, { status: 503 }),
    )
    const user = userEvent.setup()
    render()
    await addFiles(user, 'a.md')

    await pick(user, 'a.md', 'HTML')

    expect(await screen.findByText(/No worker is live on the slow queue/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Convert 1 format' })).toBeEnabled()
  })

  it('shows the upload limit and checks file sizes against it', async () => {
    stubWorkspaceApi(undefined, 10)
    const user = userEvent.setup()
    render()

    expect(await screen.findByText(/up to 10 byte/i)).toBeInTheDocument()
    await waitFor(() => expect(fileInput()).toBeEnabled())
    await user.upload(fileInput(), [
      new File(['x'.repeat(11)], 'big.md', { type: 'text/markdown' }),
    ])

    expect(await screen.findByText(/big\.md is .* over the 10 byte limit/)).toBeInTheDocument()
    expect(screen.getByText('Choose files')).toBeInTheDocument()
    expect(upload).not.toHaveBeenCalled()
  })

  it('rejects an empty file with its own message', async () => {
    stubWorkspaceApi()
    const user = userEvent.setup()
    render()
    await waitFor(() => expect(fileInput()).toBeEnabled())

    await user.upload(fileInput(), [new File([], 'empty.md', { type: 'text/markdown' })])

    expect(
      await screen.findByText('empty.md is empty. Choose a file with content.'),
    ).toBeInTheDocument()
  })

  it('shows the API’s label for a format the frontend has never heard of', async () => {
    stubWorkspaceApi(undefined, undefined, {
      formats: [
        {
          format: 'avif',
          label: 'AVIF',
          category: 'image',
          aliases: [],
          extensions: ['.avif'],
          mime: 'image/avif',
          targets: [
            { format: 'jxl', label: 'JPEG XL', converter: 'image', available: true, reason: null },
          ],
        },
      ],
      categories: [],
      converters: [],
    })
    upload.mockImplementation(async (file) => ({
      fileId: `id-${file.name}`,
      format: 'avif',
      expiresAt: '2999-01-01T00:00:00Z',
    }))
    const user = userEvent.setup()
    render()
    await waitFor(() => expect(fileInput()).toBeEnabled())

    await user.upload(
      fileInput(),
      // With no type, react-dropzone guesses image/avif, and jsdom can't decode an image preview.
      new File(['x'], 'photo.avif', { type: 'application/octet-stream' }),
    )

    await user.click(await screen.findByRole('combobox', { name: 'Output formats for photo.avif' }))
    expect(await screen.findByRole('option', { name: 'JPEG XL' })).toBeInTheDocument()
  })

  it('shows a conversion restored after a reload by name, with its download', async () => {
    stubWorkspaceApi()
    restored = [{ conversionId: 'old', fileId: 'f-old', name: 'old.md', target: 'pdf' }]
    liveState = { status: 'done', resultFileId: 'out' }
    render()

    expect(await screen.findByText('old.md')).toBeInTheDocument()
    expect(await screen.findByText('Ready')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Download PDF' })).toHaveAttribute(
      'href',
      '/api/v1/files/out/content',
    )
  })
})

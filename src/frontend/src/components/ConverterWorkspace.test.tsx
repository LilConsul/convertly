import { screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { useConversion } from '@/hooks/useConversion'
import { useRestoredConversions } from '@/hooks/useRestoredConversions'
import { useUpload } from '@/hooks/useUpload'
import { startConversion } from '@/lib/converter/startConversion'
import type { ConversionState, RestoredConversion, UploadResult } from '@/lib/converter/types'
import { renderWithClient } from '@/test/queryClient'
import { stubApi } from '@/test/stubApi'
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
  upload.mockImplementation(async (file) => ({ fileId: `id-${file.name}`, format: 'md' }))
  vi.mocked(useUpload).mockImplementation(() => ({
    state: { status: 'idle' },
    upload,
    abort: () => undefined,
  }))
  vi.mocked(useConversion).mockImplementation((id) => ({
    state: id === null ? undefined : liveState,
    cancel: () => undefined,
  }))
  vi.mocked(useRestoredConversions).mockImplementation(() => restored)
  vi.mocked(startConversion).mockImplementation(async ({ fileId }) => `c-${fileId}`)
})

const formatsBody = {
  formats: [
    {
      format: 'md',
      category: 'document',
      aliases: [],
      extensions: ['.md'],
      mime: 'text/markdown',
      targets: [
        { format: 'html', converter: 'pandoc', available: true, reason: null },
        { format: 'pdf', converter: 'pandoc', available: true, reason: null },
      ],
    },
  ],
  converters: [],
}

function stubWorkspaceApi(
  health = () => Response.json({ status: 'ok' }),
  maxUploadSize = 50_000_000,
) {
  return stubApi({
    '/api/v1/health': health,
    '/api/v1/limits': () =>
      Response.json({ max_upload_size: maxUploadSize, file_ttl_seconds: 86_400 }),
    '/api/v1/formats': () => Response.json(formatsBody),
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

describe('ConverterWorkspace', () => {
  it('starts with the drop zone only', () => {
    stubWorkspaceApi()
    render()

    expect(screen.getByRole('heading', { level: 2, name: 'Convert a file' })).toBeInTheDocument()
    expect(screen.getByText('Choose files')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /^Convert/ })).not.toBeInTheDocument()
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

  it('counts the uploaded files with a chosen target on the Convert button', async () => {
    stubWorkspaceApi()
    const user = userEvent.setup()
    render()
    await addFiles(user, 'a.md', 'b.md')
    const [first, second] = await screen.findAllByRole('radio', { name: 'HTML' })
    expect(screen.getByRole('button', { name: 'Convert' })).toBeDisabled()

    if (!first || !second) {
      throw new Error('Expected two HTML cards')
    }
    await user.click(first)
    expect(await screen.findByRole('button', { name: 'Convert 1 file' })).toBeEnabled()
    await user.click(second)
    expect(screen.getByRole('button', { name: 'Convert 2 files' })).toBeEnabled()
  })

  it('does not count a file whose upload has not finished', async () => {
    stubWorkspaceApi()
    upload.mockReturnValue(new Promise(() => undefined))
    const user = userEvent.setup()
    render()
    await addFiles(user, 'a.md')

    await user.click(await screen.findByRole('radio', { name: 'HTML' }))

    expect(screen.getByRole('button', { name: 'Convert' })).toBeDisabled()
  })

  it('starts each ready file once, even on a double click', async () => {
    stubWorkspaceApi()
    const user = userEvent.setup()
    render()
    await addFiles(user, 'a.md', 'b.md')
    const [first, second] = await screen.findAllByRole('radio', { name: 'PDF' })
    if (!first || !second) {
      throw new Error('Expected two PDF cards')
    }
    await user.click(first)
    await user.click(second)

    await user.dblClick(screen.getByRole('button', { name: 'Convert 2 files' }))

    expect(startConversion).toHaveBeenCalledTimes(2)
    expect(startConversion).toHaveBeenCalledWith({ fileId: 'id-a.md', target: 'pdf' })
    expect(startConversion).toHaveBeenCalledWith({ fileId: 'id-b.md', target: 'pdf' })
    expect(await screen.findAllByText(/To PDF • Queued/)).toHaveLength(2)
  })

  it('leaves the drop zone behind when the last file is removed', async () => {
    stubWorkspaceApi()
    const user = userEvent.setup()
    render()
    await addFiles(user, 'a.md')

    await user.click(await screen.findByRole('button', { name: 'Remove a.md' }))

    expect(screen.queryByText('a.md')).not.toBeInTheDocument()
    expect(screen.getByText('Choose files')).toBeInTheDocument()
  })

  it('says when the API is unreachable and disables the picker', async () => {
    stubWorkspaceApi(() => new Response(null, { status: 503 }))
    render()

    expect(await screen.findByText('The converter can’t be reached right now.')).toBeInTheDocument()
    expect(fileInput()).toBeDisabled()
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

  it('shows a conversion restored after a reload by name, with its download', async () => {
    stubWorkspaceApi()
    restored = [{ conversionId: 'old', name: 'old.png', target: 'jpg' }]
    liveState = { status: 'done', resultFileId: 'out' }
    render()

    expect(await screen.findByText('old.png')).toBeInTheDocument()
    expect(screen.getByText(/To JPEG • Done/)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Download' })).toHaveAttribute(
      'href',
      '/api/v1/files/out/content',
    )
  })
})

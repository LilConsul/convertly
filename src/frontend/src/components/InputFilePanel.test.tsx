import { fireEvent, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useState } from 'react'
import { describe, expect, it } from 'vitest'
import { createTestQueryClient, renderWithClient } from '@/test/queryClient'
import { stubApi } from '@/test/stubApi'
import { InputFilePanel } from './InputFilePanel'

const MB = 1_000_000

function Harness({ detected = true }: { detected?: boolean }) {
  const [file, setFile] = useState<File | null>(null)
  return (
    <InputFilePanel
      file={file}
      source={file && detected ? { format: 'jpg', label: 'JPEG' } : undefined}
      onFileChange={setFile}
    />
  )
}

function stubLimits(maxUploadSize = 50 * MB) {
  return stubApi({
    '/api/v1/limits': () =>
      Response.json({ max_upload_size: maxUploadSize, file_ttl_seconds: 86_400 }),
  })
}

function fileInput() {
  const input = document.querySelector<HTMLInputElement>('input[type="file"]')
  if (!input) {
    throw new Error('No file input rendered')
  }
  return input
}

function fileOfSize(name: string, size: number) {
  const file = new File(['x'], name, { type: 'text/plain' })
  Object.defineProperty(file, 'size', { value: size })
  return file
}

describe('InputFilePanel', () => {
  it('shows a picked file with its size and a remove button', async () => {
    stubLimits()
    const user = userEvent.setup()
    renderWithClient(<Harness />)

    await screen.findByText('up to 50 MB')
    await user.upload(fileInput(), new File(['abc'], 'notes.txt', { type: 'text/plain' }))

    expect(await screen.findByText('notes.txt')).toBeInTheDocument()
    expect(screen.getByText(/3 byte/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Remove notes.txt' })).toBeInTheDocument()
  })

  it('rejects an empty file with a specific message', async () => {
    stubLimits()
    const user = userEvent.setup()
    renderWithClient(<Harness />)

    await screen.findByText('up to 50 MB')
    await user.upload(fileInput(), new File([], 'empty.txt', { type: 'text/plain' }))

    expect(
      await screen.findByText('empty.txt is empty. Choose a file with content.'),
    ).toBeInTheDocument()
  })

  it('says a file just over the limit is over it, not equal to it', async () => {
    stubLimits()
    const user = userEvent.setup()
    renderWithClient(<Harness />)
    await screen.findByText('up to 50 MB')

    await user.upload(fileInput(), fileOfSize('big.mov', 50_040_000))

    expect(
      await screen.findByText(/big\.mov is 50\.1 MB, over the 50 MB limit/),
    ).toBeInTheDocument()
  })

  it('disables the dropzone while the limits are pending, then enables it', async () => {
    let resolveLimits: ((response: Response) => void) | undefined
    const pending = new Promise<Response>((resolve) => {
      resolveLimits = resolve
    })
    stubApi({ '/api/v1/limits': () => pending })
    renderWithClient(<Harness />)

    expect(screen.getByRole('button', { name: /choose file/i })).toHaveAttribute(
      'aria-disabled',
      'true',
    )

    resolveLimits?.(Response.json({ max_upload_size: 50 * MB, file_ttl_seconds: 86_400 }))

    await screen.findByText('up to 50 MB')
    expect(screen.getByRole('button', { name: /choose file/i })).toHaveAttribute(
      'aria-disabled',
      'false',
    )
  })

  it('rejects a drop of more than one file', async () => {
    stubLimits()
    renderWithClient(<Harness />)
    await screen.findByText('up to 50 MB')
    const files = [new File(['a'], 'a.txt'), new File(['b'], 'b.txt')]

    /*
     * user-event has no drop API, and its `upload` keeps only the first file of a single-file
     * input. react-dropzone reads a drop through file-selector, which takes `dataTransfer.items`.
     */
    fireEvent.drop(screen.getByRole('button', { name: /choose file/i }), {
      dataTransfer: {
        types: ['Files'],
        items: files.map((file) => ({ kind: 'file', type: file.type, getAsFile: () => file })),
      },
    })

    expect(await screen.findByText(/Only one file can be added/)).toBeInTheDocument()
  })

  it('clears the file and its errors on Remove', async () => {
    stubLimits()
    const user = userEvent.setup()
    renderWithClient(<Harness />)
    await screen.findByText('up to 50 MB')
    await user.upload(fileInput(), new File([], 'empty.txt', { type: 'text/plain' }))
    await screen.findByText(/empty\.txt is empty/)
    await user.upload(fileInput(), new File(['abc'], 'notes.txt', { type: 'text/plain' }))

    await user.click(screen.getByRole('button', { name: 'Remove notes.txt' }))

    expect(screen.getByRole('button', { name: /choose file/i })).toBeInTheDocument()
    expect(screen.queryByText('notes.txt')).not.toBeInTheDocument()
    expect(screen.queryByText(/empty\.txt is empty/)).not.toBeInTheDocument()
  })

  it('accepts any size when the limits cannot be loaded', async () => {
    stubApi({ '/api/v1/limits': () => new Response(null, { status: 500 }) })
    const client = createTestQueryClient()
    const user = userEvent.setup()
    renderWithClient(<Harness />, client)
    await waitFor(() =>
      expect(client.getQueryState(['get', '/api/v1/limits'])?.status).toBe('error'),
    )

    await user.upload(fileInput(), fileOfSize('huge.mov', 60 * MB))

    expect(await screen.findByText('huge.mov')).toBeInTheDocument()
    expect(screen.queryByText(/up to/)).not.toBeInTheDocument()
  })

  it('drops the current file when a new pick is rejected', async () => {
    stubLimits()
    const user = userEvent.setup()
    renderWithClient(<Harness />)
    await screen.findByText('up to 50 MB')

    await user.upload(fileInput(), fileOfSize('a.png', 1000))
    expect(await screen.findByText('a.png')).toBeInTheDocument()
    await user.upload(fileInput(), fileOfSize('huge.mov', 60 * MB))

    expect(await screen.findByText(/huge\.mov is 60 MB, over the 50 MB limit/)).toBeInTheDocument()
    expect(screen.queryByText('a.png')).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: /choose file/i })).toBeInTheDocument()
  })

  it('shows the estimated type of a picked file', async () => {
    stubLimits()
    const user = userEvent.setup()
    renderWithClient(<Harness />)

    await screen.findByText('up to 50 MB')
    await user.upload(fileInput(), new File(['x'], 'photo.jpeg', { type: 'text/plain' }))

    expect(await screen.findByText('Looks like JPEG (estimated)')).toBeInTheDocument()
  })

  it('shows no type line when the format is unknown', async () => {
    stubLimits()
    const user = userEvent.setup()
    renderWithClient(<Harness detected={false} />)

    await screen.findByText('up to 50 MB')
    await user.upload(fileInput(), new File(['x'], 'README', { type: 'text/plain' }))

    await screen.findByText('README')
    expect(screen.queryByText(/Looks like|detected after upload/)).not.toBeInTheDocument()
  })
})

import { screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'
import { renderWithClient } from '@/test/queryClient'
import { stubApi } from '@/test/stubApi'
import { ConverterWorkspace } from './ConverterWorkspace'

/** A `/api/v1/formats` body where every listed target is available. */
const formatsBody = (targetsBySource: Record<string, string[]>) => ({
  formats: Object.entries(targetsBySource).map(([format, targets]) => ({
    format,
    category: 'document',
    aliases: [],
    extensions: [`.${format}`],
    mime: 'application/octet-stream',
    targets: targets.map((target) => ({
      format: target,
      converter: 'pandoc',
      available: true,
      reason: null,
    })),
  })),
  converters: [],
})

function stubWorkspaceApi(health = () => Response.json({ status: 'ok' })) {
  return stubApi({
    '/api/v1/health': health,
    '/api/v1/limits': () =>
      Response.json({ max_upload_size: 50_000_000, file_ttl_seconds: 86_400 }),
    '/api/v1/formats': () => Response.json(formatsBody({ md: ['html', 'pdf'], html: ['txt'] })),
  })
}

function fileInput() {
  const input = document.querySelector<HTMLInputElement>('input[type="file"]')
  if (!input) {
    throw new Error('No file input rendered')
  }
  return input
}

function markdown(name: string) {
  return new File(['# hi'], name, { type: 'text/markdown' })
}

describe('ConverterWorkspace', () => {
  it('enables Convert once a file and an output format are chosen', async () => {
    stubWorkspaceApi()
    const user = userEvent.setup()
    renderWithClient(<ConverterWorkspace />)

    expect(screen.getByRole('button', { name: 'Convert file' })).toBeDisabled()
    await screen.findByText('up to 50 MB')
    await user.upload(fileInput(), markdown('notes.md'))

    await screen.findByRole('radio', { name: 'HTML' })
    expect(screen.getByRole('button', { name: 'Convert file' })).toBeDisabled()

    await user.click(screen.getByRole('radio', { name: 'HTML' }))

    expect(screen.getByRole('button', { name: 'Convert file' })).toBeEnabled()
  })

  it('clears the chosen format when the file changes', async () => {
    stubWorkspaceApi()
    const user = userEvent.setup()
    renderWithClient(<ConverterWorkspace />)

    await screen.findByText('up to 50 MB')
    await user.upload(fileInput(), markdown('notes.md'))
    await user.click(await screen.findByRole('radio', { name: 'HTML' }))
    await user.click(screen.getByRole('button', { name: 'Remove notes.md' }))
    await user.upload(fileInput(), markdown('other.md'))

    for (const radio of await screen.findAllByRole('radio')) {
      expect(radio).not.toBeChecked()
    }
    expect(screen.getByRole('button', { name: 'Convert file' })).toBeDisabled()
  })

  it('is a level-2 section with Input file and Output format under it', () => {
    stubWorkspaceApi()

    renderWithClient(<ConverterWorkspace />)

    expect(screen.getByRole('heading', { level: 2, name: 'Convert a file' })).toBeInTheDocument()
    expect(screen.getByRole('heading', { level: 3, name: 'Input file' })).toBeInTheDocument()
    expect(screen.getByRole('heading', { level: 3, name: 'Output format' })).toBeInTheDocument()
  })

  it('says when the API is unreachable and keeps Convert disabled', async () => {
    stubWorkspaceApi(() => new Response(null, { status: 503 }))
    const user = userEvent.setup()
    renderWithClient(<ConverterWorkspace />)

    await screen.findByText('up to 50 MB')
    await user.upload(fileInput(), markdown('notes.md'))
    await user.click(await screen.findByRole('radio', { name: 'HTML' }))
    expect(await screen.findByText('The converter can’t be reached right now.')).toBeInTheDocument()

    expect(screen.getByRole('button', { name: 'Convert file' })).toBeDisabled()
  })

  it('offers each target once, in API order', async () => {
    stubApi({
      '/api/v1/health': () => Response.json({ status: 'ok' }),
      '/api/v1/limits': () =>
        Response.json({ max_upload_size: 50_000_000, file_ttl_seconds: 86_400 }),
      '/api/v1/formats': () => Response.json(formatsBody({ md: ['pdf', 'html'], html: ['pdf'] })),
    })
    const user = userEvent.setup()
    renderWithClient(<ConverterWorkspace />)

    await screen.findByText('up to 50 MB')
    await user.upload(fileInput(), new File(['x'], 'notes.xyz'))
    await screen.findByRole('radio', { name: 'PDF' })

    const radios = screen.getAllByRole('radio')
    expect(radios).toHaveLength(2)
    expect(radios[0]).toHaveAccessibleName('PDF')
    expect(radios[1]).toHaveAccessibleName('HTML')
  })
})

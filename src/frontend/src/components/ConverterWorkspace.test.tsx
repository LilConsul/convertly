import { screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'
import { renderWithClient } from '@/test/queryClient'
import { stubApi } from '@/test/stubApi'
import { ConverterWorkspace } from './ConverterWorkspace'

const labels: Record<string, string> = { md: 'Markdown', html: 'HTML', pdf: 'PDF', txt: 'TXT' }

/** A `/api/v1/formats` body where every listed target is available, except `unavailable` ones. */
const formatsBody = (targetsBySource: Record<string, string[]>, unavailable: string[] = []) => ({
  formats: Object.entries(targetsBySource).map(([format, targets]) => ({
    format,
    label: labels[format] ?? format,
    category: 'document',
    aliases: [],
    extensions: [`.${format}`],
    mime: 'application/octet-stream',
    targets: targets.map((target) => ({
      format: target,
      label: labels[target] ?? target,
      converter: 'pandoc',
      available: !unavailable.includes(target),
      reason: null,
    })),
  })),
  categories: [],
  converters: [],
})

function stubWorkspaceApi(
  formats: () => Response | Promise<Response> = () =>
    Response.json(formatsBody({ md: ['html', 'pdf'], html: ['txt'] })),
  health = () => Response.json({ status: 'ok' }),
) {
  return stubApi({
    '/api/v1/health': health,
    '/api/v1/limits': () =>
      Response.json({ max_upload_size: 50_000_000, file_ttl_seconds: 86_400 }),
    '/api/v1/formats': formats,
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
    stubWorkspaceApi(undefined, () => new Response(null, { status: 503 }))
    const user = userEvent.setup()
    renderWithClient(<ConverterWorkspace />)

    await screen.findByText('up to 50 MB')
    await user.upload(fileInput(), markdown('notes.md'))
    await user.click(await screen.findByRole('radio', { name: 'HTML' }))
    expect(await screen.findByText('The converter can’t be reached right now.')).toBeInTheDocument()

    expect(screen.getByRole('button', { name: 'Convert file' })).toBeDisabled()
  })

  it('offers each target once, in API order', async () => {
    stubWorkspaceApi(() => Response.json(formatsBody({ md: ['pdf', 'html'], html: ['pdf'] })))
    const user = userEvent.setup()
    renderWithClient(<ConverterWorkspace />)

    await screen.findByText('up to 50 MB')
    await user.upload(fileInput(), markdown('notes.md'))
    await screen.findByRole('radio', { name: 'PDF' })

    const radios = screen.getAllByRole('radio')
    expect(radios).toHaveLength(2)
    expect(radios[0]).toHaveAccessibleName('PDF')
    expect(radios[1]).toHaveAccessibleName('HTML')
  })

  it('identifies a file picked before the formats load', async () => {
    let release: () => void = () => undefined
    const gate = new Promise<void>((resolve) => {
      release = resolve
    })
    stubWorkspaceApi(async () => {
      await gate
      return Response.json(formatsBody({ md: ['html'] }))
    })
    const user = userEvent.setup()
    renderWithClient(<ConverterWorkspace />)
    await screen.findByText('up to 50 MB')
    await user.upload(fileInput(), markdown('notes.md'))
    release()

    expect(await screen.findByText('Looks like Markdown (estimated)')).toBeInTheDocument()
    expect(await screen.findByRole('radio', { name: 'HTML' })).toBeInTheDocument()
  })

  it('hides unavailable targets and the source itself', async () => {
    stubWorkspaceApi(() => Response.json(formatsBody({ md: ['md', 'html', 'pdf'] }, ['pdf'])))
    const user = userEvent.setup()
    renderWithClient(<ConverterWorkspace />)

    await screen.findByText('up to 50 MB')
    await user.upload(fileInput(), markdown('notes.md'))
    await screen.findByRole('radio', { name: 'HTML' })

    expect(screen.getAllByRole('radio')).toHaveLength(1)
  })

  it('says no formats are available when every target is down', async () => {
    stubWorkspaceApi(() => Response.json(formatsBody({ md: ['html'] }, ['html'])))
    const user = userEvent.setup()
    renderWithClient(<ConverterWorkspace />)

    await screen.findByText('up to 50 MB')
    await user.upload(fileInput(), markdown('notes.md'))

    expect(
      await screen.findByText('No output formats are available right now.'),
    ).toBeInTheDocument()
  })

  it('shows the API’s label for a format the frontend has never heard of', async () => {
    const body = {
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
    }
    stubWorkspaceApi(() => Response.json(body))
    const user = userEvent.setup()
    renderWithClient(<ConverterWorkspace />)

    await screen.findByText('up to 50 MB')
    await user.upload(
      fileInput(),
      // With no type, react-dropzone guesses image/avif, and jsdom can't decode an image preview.
      new File(['x'], 'photo.avif', { type: 'application/octet-stream' }),
    )

    expect(await screen.findByText('Looks like AVIF (estimated)')).toBeInTheDocument()
    expect(await screen.findByRole('radio', { name: 'JPEG XL' })).toBeInTheDocument()
  })

  it('treats an extension two formats share as unknown', async () => {
    const body = formatsBody({ md: ['html'], txt: ['html'] })
    for (const row of body.formats) {
      row.extensions = ['.x']
    }
    stubWorkspaceApi(() => Response.json(body))
    const user = userEvent.setup()
    renderWithClient(<ConverterWorkspace />)

    await screen.findByText('up to 50 MB')
    await user.upload(fileInput(), markdown('notes.x'))

    expect(
      await screen.findByText('Convertly can’t convert this type of file.'),
    ).toBeInTheDocument()
  })

  it.each(['README', 'notes.xyz'])(
    'says a file without a known extension can’t be converted (%s)',
    async (name) => {
      stubWorkspaceApi()
      const user = userEvent.setup()
      renderWithClient(<ConverterWorkspace />)

      await screen.findByText('up to 50 MB')
      await user.upload(fileInput(), markdown(name))

      expect(
        await screen.findByText('Convertly can’t convert this type of file.'),
      ).toBeInTheDocument()
      expect(screen.getByRole('button', { name: 'Convert file' })).toBeDisabled()
    },
  )
})

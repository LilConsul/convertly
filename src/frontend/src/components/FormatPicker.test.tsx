import { screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { ComponentProps } from 'react'
import { describe, expect, it, vi } from 'vitest'
import type { ConversionState } from '@/lib/converter/types'
import { renderWithClient } from '@/test/queryClient'
import { stubApi } from '@/test/stubApi'
import { FormatPicker } from './FormatPicker'

function stubFormats(formats: () => Response = okFormats) {
  stubApi({ '/api/v1/formats': formats })
}

const okFormats = () =>
  Response.json({
    categories: [{ name: 'image', label: 'Image' }],
    formats: [
      {
        format: 'png',
        category: 'image',
        extensions: ['.png'],
        targets: [
          { format: 'bmp', label: 'BMP', available: true },
          { format: 'jpg', label: 'JPEG', available: true },
          { format: 'webp', label: 'WebP', available: true },
          { format: 'gif', label: 'GIF', available: false },
        ],
      },
    ],
  })

function renderPicker(props: Partial<ComponentProps<typeof FormatPicker>> = {}) {
  const onPendingChange = vi.fn<(targets: string[]) => void>()
  renderWithClient(
    <FormatPicker
      fileName="a.png"
      source="png"
      pending={[]}
      started={new Map()}
      onPendingChange={onPendingChange}
      {...props}
    />,
  )
  return onPendingChange
}

async function open() {
  const user = userEvent.setup()
  const input = await screen.findByRole('combobox', { name: 'Output formats for a.png' })
  await user.click(input)
  return { user, input }
}

describe('FormatPicker', () => {
  it('asks for formats while none is picked', async () => {
    stubFormats()
    renderPicker()

    expect(
      await screen.findByRole('combobox', { name: 'Output formats for a.png' }),
    ).toHaveAttribute('placeholder', 'Choose formats')
  })

  it('groups the popular formats of the category first, with their hint', async () => {
    stubFormats()
    renderPicker()
    await open()

    const popular = await screen.findByRole('group', { name: 'Popular for images' })
    expect(
      within(popular)
        .getAllByRole('option')
        .map((option) => option.textContent),
    ).toEqual(['WebPsmall, for the web', 'JPEGphotos, works everywhere'])
    const other = screen.getByRole('group', { name: 'Other' })
    expect(
      within(other)
        .getAllByRole('option')
        .map((option) => option.textContent),
    ).toEqual(['BMP'])
    expect(screen.queryByRole('option', { name: /GIF/ })).not.toBeInTheDocument()
  })

  it('filters by the format name as you type', async () => {
    stubFormats()
    renderPicker()
    const { user } = await open()

    await user.keyboard('jp')
    expect(screen.getAllByRole('option').map((option) => option.textContent)).toEqual([
      'JPEGphotos, works everywhere',
    ])
  })

  it('adds a clicked format to the pending ones', async () => {
    stubFormats()
    const onPendingChange = renderPicker({ pending: ['webp'] })
    const { user } = await open()

    await user.click(await screen.findByRole('option', { name: /JPEG/ }))
    expect(onPendingChange).toHaveBeenLastCalledWith(['webp', 'jpg'])
  })

  it('adds the highlighted format on Enter', async () => {
    stubFormats()
    const onPendingChange = renderPicker()
    const { user } = await open()

    await user.keyboard('bm')
    await user.keyboard('{ArrowDown}{Enter}')
    expect(onPendingChange).toHaveBeenLastCalledWith(['bmp'])
  })

  it('adds the first match on Enter right after typing', async () => {
    stubFormats()
    const onPendingChange = renderPicker()
    const { user } = await open()

    await user.keyboard('bm{Enter}')
    expect(onPendingChange).toHaveBeenLastCalledWith(['bmp'])
  })

  it('shows a started format checked, disabled and with its state', async () => {
    stubFormats()
    const started = new Map<string, ConversionState['status']>([['webp', 'done']])
    const onPendingChange = renderPicker({ started })
    const { user } = await open()

    const option = await screen.findByRole('option', { name: /WebP/ })
    expect(option).toHaveAttribute('aria-selected', 'true')
    expect(option).toHaveAttribute('aria-disabled', 'true')
    expect(option).toHaveTextContent('done')
    await user.click(option)
    expect(onPendingChange).not.toHaveBeenCalled()
  })

  it('removes a pending chip with its button, and offers none on a started one', async () => {
    stubFormats()
    const started = new Map<string, ConversionState['status']>([['webp', 'running']])
    const onPendingChange = renderPicker({ pending: ['jpg'], started })
    const user = userEvent.setup()

    const removes = await screen.findAllByRole('button', { name: /Remove/ })
    expect(removes.map((button) => button.getAttribute('aria-label'))).toEqual(['Remove JPEG'])
    await user.click(removes[0] as HTMLElement)
    expect(onPendingChange).toHaveBeenLastCalledWith([])
  })

  it('removes the last pending chip on Backspace and never a started one', async () => {
    stubFormats()
    const started = new Map<string, ConversionState['status']>([['webp', 'queued']])
    const onPendingChange = renderPicker({ pending: ['jpg'], started })
    const { user } = await open()

    await user.keyboard('{Backspace}')
    expect(onPendingChange).toHaveBeenLastCalledWith([])

    onPendingChange.mockClear()
    await user.keyboard('{Backspace}')
    expect(onPendingChange.mock.calls.every(([targets]) => targets.length === 0)).toBe(true)
  })

  it('closes the list on Escape', async () => {
    stubFormats()
    renderPicker()
    const { user } = await open()
    expect(await screen.findByRole('listbox')).toBeVisible()

    await user.keyboard('{Escape}')
    expect(screen.queryByRole('listbox')).not.toBeInTheDocument()
  })

  it('keeps the picks on Escape, with the list open or closed', async () => {
    stubFormats()
    const onPendingChange = renderPicker({ pending: ['jpg', 'bmp'] })
    const { user } = await open()
    expect(await screen.findByRole('listbox')).toBeVisible()

    await user.keyboard('{Escape}')
    expect(screen.queryByRole('listbox')).not.toBeInTheDocument()
    await user.keyboard('{Escape}')

    expect(onPendingChange).not.toHaveBeenCalled()
  })

  it("leaves the file's own format out of the popular group but offers it", async () => {
    stubFormats(() =>
      Response.json({
        categories: [{ name: 'image', label: 'Image' }],
        formats: [
          {
            format: 'webp',
            category: 'image',
            extensions: ['.webp'],
            targets: [
              { format: 'webp', label: 'WebP', available: true },
              { format: 'jpg', label: 'JPEG', available: true },
            ],
          },
        ],
      }),
    )
    renderPicker({ source: 'webp' })
    await open()

    const popular = await screen.findByRole('group', { name: 'Popular for images' })
    expect(
      within(popular)
        .getAllByRole('option')
        .map((option) => option.textContent),
    ).toEqual(['JPEGphotos, works everywhere'])
    expect(
      within(screen.getByRole('group', { name: 'Other' })).getByRole('option', { name: 'WebP' }),
    ).toBeVisible()
  })

  it('says so for a file type the server does not know', async () => {
    stubFormats()
    renderPicker({ source: undefined })

    expect(await screen.findByText('Convertly can’t convert this type of file.')).toBeVisible()
  })

  it('says so when no target is available', async () => {
    stubFormats(() =>
      Response.json({
        categories: [],
        formats: [
          {
            format: 'png',
            category: 'image',
            extensions: ['.png'],
            targets: [{ format: 'gif', label: 'GIF', available: false }],
          },
        ],
      }),
    )
    renderPicker()

    expect(await screen.findByText('No output formats are available right now.')).toBeVisible()
  })

  it('offers a retry when the formats fail to load', async () => {
    stubFormats(() => new Response(null, { status: 500 }))
    renderPicker()

    expect(await screen.findByText('Couldn’t load the output formats.')).toBeVisible()
    expect(screen.getByRole('button', { name: 'Retry' })).toBeInTheDocument()
  })
})

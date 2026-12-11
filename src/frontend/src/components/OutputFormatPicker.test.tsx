import { screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useState } from 'react'
import { describe, expect, it, vi } from 'vitest'
import { renderWithClient } from '@/test/queryClient'
import { requestsTo, stubApi } from '@/test/stubApi'
import { type FormatOption, OutputFormatPicker } from './OutputFormatPicker'

const options = [{ id: 'jpg' }, { id: 'webp' }, { id: 'tiff', disabled: true }]

const formatsRoute = {
  '/api/v1/formats': () =>
    Response.json({
      formats: [
        {
          format: 'png',
          category: 'image',
          aliases: [],
          extensions: ['.png'],
          mime: 'image/png',
          targets: [{ format: 'jpg', converter: 'image', available: true, reason: null }],
        },
      ],
      converters: [],
    }),
}

function Harness({
  source = 'png',
  hasFile = true,
  pickerOptions = options,
  onChange,
}: {
  source?: 'png' | 'unknown'
  hasFile?: boolean
  pickerOptions?: readonly FormatOption[]
  onChange?: (target: string) => void
}) {
  const [value, setValue] = useState<string | null>(null)
  return (
    <OutputFormatPicker
      source={source === 'unknown' ? undefined : source}
      options={pickerOptions}
      hasFile={hasFile}
      value={value}
      onValueChange={(target) => {
        setValue(target)
        onChange?.(target)
      }}
    />
  )
}

describe('OutputFormatPicker', () => {
  it('asks for a file first', () => {
    stubApi(formatsRoute)

    renderWithClient(<Harness hasFile={false} />)

    expect(screen.getByText('Output formats appear after you choose a file.')).toBeInTheDocument()
    expect(screen.queryByRole('radiogroup')).not.toBeInTheDocument()
  })

  it('offers a card per option and reports the chosen one by its API name', async () => {
    stubApi(formatsRoute)
    const onChange = vi.fn()
    const user = userEvent.setup()

    renderWithClient(<Harness onChange={onChange} />)

    expect(await screen.findAllByRole('radio')).toHaveLength(3)

    await user.click(screen.getByRole('radio', { name: 'JPEG' }))

    expect(screen.getByRole('radio', { name: 'JPEG' })).toBeChecked()
    expect(onChange).toHaveBeenCalledWith('jpg')
  })

  it('keeps a disabled option clickable and describes why it is dimmed', async () => {
    stubApi(formatsRoute)
    const onChange = vi.fn()
    const user = userEvent.setup()

    renderWithClient(<Harness onChange={onChange} />)
    const radio = await screen.findByRole('radio', { name: /TIFF/ })

    expect(radio).toBeEnabled()
    expect(radio).toHaveAccessibleDescription('Not usual for PNG')
    await user.click(radio)
    expect(onChange).toHaveBeenCalledWith('tiff')
  })

  it('selects a format by clicking its card text', async () => {
    stubApi(formatsRoute)
    const onChange = vi.fn()
    const user = userEvent.setup()

    renderWithClient(<Harness onChange={onChange} />)
    await user.click(await screen.findByText('WebP'))

    expect(screen.getByRole('radio', { name: 'WebP' })).toBeChecked()
    expect(onChange).toHaveBeenCalledWith('webp')
  })

  it('offers a retry when the formats cannot be loaded', async () => {
    const fetchMock = stubApi({ '/api/v1/formats': () => new Response(null, { status: 500 }) })
    const user = userEvent.setup()

    renderWithClient(<Harness />)

    expect(await screen.findByText('Couldn’t load the output formats.')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Retry' }))

    expect(requestsTo(fetchMock, '/api/v1/formats')).toEqual(['/api/v1/formats', '/api/v1/formats'])
  })

  it('says so when there are no formats', async () => {
    stubApi({ '/api/v1/formats': () => Response.json({ formats: [], converters: [] }) })

    renderWithClient(<Harness pickerOptions={[]} />)

    expect(
      await screen.findByText('No output formats are available right now.'),
    ).toBeInTheDocument()
  })

  it('says an unknown file type can’t be converted', async () => {
    stubApi(formatsRoute)

    renderWithClient(<Harness source="unknown" />)

    expect(
      await screen.findByText('Convertly can’t convert this type of file.'),
    ).toBeInTheDocument()
    expect(screen.queryByRole('radiogroup')).not.toBeInTheDocument()
  })
})

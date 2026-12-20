import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useState } from 'react'
import { describe, expect, it, vi } from 'vitest'
import { type OptionInfo, type OptionValue, valueOrDefault } from '@/lib/options'
import { optionInfo } from '@/test/formatsOut'
import { OptionField } from './OptionField'

const quality = optionInfo({
  name: 'quality',
  label: 'Quality',
  type: 'integer',
  minimum: 1,
  maximum: 100,
  description: 'JPEG quality.',
})
const minSsim = optionInfo({
  name: 'min_ssim',
  label: 'Min SSIM',
  type: 'number',
  minimum: 0.5,
  maximum: 1,
})
const stripMetadata = optionInfo({
  name: 'strip_metadata',
  label: 'Strip metadata',
  type: 'boolean',
  default: true,
  has_default: true,
})
const mode = optionInfo({
  name: 'mode',
  label: 'Mode',
  type: 'choice',
  default: 'auto',
  has_default: true,
  choices: [
    { value: 'auto', label: 'Auto' },
    { value: 'lossy', label: 'Lossy' },
    { value: 'lossless', label: 'Lossless' },
  ],
})
const resize = optionInfo({ name: 'resize', label: 'Resize' })

/** Shows and keeps values the way `OptionsForm` does, and hands each change to `onChange`. */
function Controlled({
  option,
  onChange,
  initial,
  error,
}: {
  option: OptionInfo
  onChange: (value: OptionValue | undefined) => void
  initial?: OptionValue
  error?: string
}) {
  const [value, setValue] = useState(initial ?? valueOrDefault(option, {}))
  return (
    <OptionField
      option={option}
      value={value}
      error={error}
      onChange={(next) => {
        setValue(next)
        onChange(next)
      }}
    />
  )
}

describe('OptionField', () => {
  it('bounds an integer and describes its range', () => {
    render(<Controlled option={quality} onChange={vi.fn()} />)

    const input = screen.getByRole('spinbutton', { name: 'Quality' })
    expect(input).toHaveAttribute('min', '1')
    expect(input).toHaveAttribute('max', '100')
    expect(input).toHaveAttribute('step', '1')
    expect(screen.getByText(/JPEG quality\. 1–100/)).toBeInTheDocument()
  })

  it('reports a typed number and undefined once cleared', async () => {
    const user = userEvent.setup()
    const onChange = vi.fn()
    render(<Controlled option={quality} onChange={onChange} />)
    const input = screen.getByRole('spinbutton', { name: 'Quality' })

    await user.type(input, '85')
    expect(onChange).toHaveBeenLastCalledWith(85)
    await user.clear(input)
    expect(onChange).toHaveBeenLastCalledWith(undefined)
  })

  it('never rewrites a decimal while it is typed', async () => {
    const user = userEvent.setup()
    const onChange = vi.fn()
    render(<Controlled option={minSsim} onChange={onChange} />)
    const input = screen.getByRole('spinbutton', { name: 'Min SSIM' })

    await user.type(input, '0.95')
    expect(input).toHaveValue(0.95)
    expect(input).toHaveAttribute('step', 'any')
    expect(onChange).toHaveBeenLastCalledWith(0.95)
  })

  it('shows a boolean default and reports the change', async () => {
    const user = userEvent.setup()
    const onChange = vi.fn()
    render(<Controlled option={stripMetadata} onChange={onChange} />)
    const box = screen.getByRole('checkbox', { name: 'Strip metadata' })

    expect(box).toBeChecked()
    await user.click(box)
    expect(onChange).toHaveBeenLastCalledWith(false)
    expect(box).not.toBeChecked()
  })

  it('shows a choice default by its label and reports the picked value', async () => {
    const user = userEvent.setup()
    const onChange = vi.fn()
    render(<Controlled option={mode} onChange={onChange} />)
    const trigger = screen.getByRole('combobox', { name: 'Mode' })

    expect(trigger).toHaveTextContent('Auto')
    await user.click(trigger)
    await user.click(await screen.findByRole('option', { name: 'Lossless' }))
    expect(onChange).toHaveBeenLastCalledWith('lossless')
  })

  it('reports typed text and undefined once cleared', async () => {
    const user = userEvent.setup()
    const onChange = vi.fn()
    render(<Controlled option={resize} onChange={onChange} />)
    const input = screen.getByRole('textbox', { name: 'Resize' })

    await user.type(input, '800x600')
    expect(onChange).toHaveBeenLastCalledWith('800x600')
    await user.clear(input)
    expect(onChange).toHaveBeenLastCalledWith(undefined)
  })

  it('starts from the value it is given', () => {
    render(<Controlled option={quality} onChange={vi.fn()} initial={150} />)
    expect(screen.getByRole('spinbutton', { name: 'Quality' })).toHaveValue(150)
  })

  it('marks the field invalid and shows the error', () => {
    render(<Controlled option={resize} onChange={vi.fn()} error="Bad size." />)
    expect(screen.getByRole('textbox', { name: 'Resize' })).toHaveAttribute('aria-invalid', 'true')
    expect(screen.getByText('Bad size.')).toBeInTheDocument()
  })

  it('describes the field with its error', () => {
    render(<Controlled option={resize} onChange={vi.fn()} error="Bad size." />)
    expect(screen.getByRole('textbox', { name: 'Resize' })).toHaveAccessibleDescription(
      expect.stringContaining('Bad size.'),
    )
  })
})

import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { optionInfo } from '@/test/formatsOut'
import { OptionsForm } from './OptionsForm'

const options = [
  optionInfo({ name: 'resize', label: 'Resize' }),
  optionInfo({ name: 'quality', label: 'Quality', type: 'integer' }),
]

describe('OptionsForm', () => {
  it('names its group by the legend', () => {
    render(
      <OptionsForm
        legend="Options for JPEG"
        options={options}
        values={{}}
        errors={{}}
        onChange={vi.fn()}
      />,
    )
    const group = screen.getByRole('group', { name: 'Options for JPEG' })
    expect(within(group).getByRole('textbox', { name: 'Resize' })).toBeInTheDocument()
  })

  it('keeps the other values when one field changes', async () => {
    const user = userEvent.setup()
    const onChange = vi.fn()
    render(
      <OptionsForm
        legend="Options"
        options={options}
        values={{ resize: '800x600' }}
        errors={{}}
        onChange={onChange}
      />,
    )

    await user.type(screen.getByRole('spinbutton', { name: 'Quality' }), '8')
    expect(onChange).toHaveBeenLastCalledWith({ resize: '800x600', quality: 8 })
  })

  it('shows an error under its own field only', () => {
    render(
      <OptionsForm
        legend="Options"
        options={options}
        values={{}}
        errors={{ resize: 'Bad size.' }}
        onChange={vi.fn()}
      />,
    )
    expect(screen.getByRole('textbox', { name: 'Resize' })).toHaveAttribute('aria-invalid', 'true')
    expect(screen.getByRole('spinbutton', { name: 'Quality' })).not.toHaveAttribute('aria-invalid')
    expect(screen.getByText('Bad size.')).toBeInTheDocument()
  })
})

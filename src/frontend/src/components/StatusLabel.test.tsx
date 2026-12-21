import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { StatusLabel } from './StatusLabel'

describe('StatusLabel', () => {
  it.each([
    ['success', 'text-success'],
    ['error', 'text-destructive'],
  ] as const)('renders %s text in its colour with a hidden icon', (tone, colour) => {
    render(<StatusLabel tone={tone}>Ready</StatusLabel>)
    const label = screen.getByText('Ready')
    expect(label).toHaveClass(colour)
    expect(label.querySelector('svg[aria-hidden="true"]')).not.toBeNull()
  })
})

import { screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { ComponentProps } from 'react'
import { describe, expect, it, vi } from 'vitest'
import { renderWithClient } from '@/test/queryClient'
import { stubApi } from '@/test/stubApi'
import { TargetCards } from './TargetCards'

function stubFormats(formats: () => Response = okFormats) {
  stubApi({ '/api/v1/formats': formats })
}

const okFormats = () =>
  Response.json({
    formats: [
      {
        format: 'png',
        extensions: ['.png'],
        targets: [
          { format: 'jpg', label: 'JPEG', available: true },
          { format: 'webp', label: 'WebP', available: true },
          { format: 'gif', label: 'GIF', available: false },
        ],
      },
      {
        format: 'jpg',
        extensions: ['.jpg', '.jpeg'],
        targets: [{ format: 'png', label: 'PNG', available: true }],
      },
    ],
  })

function renderCards(props: Partial<ComponentProps<typeof TargetCards>> = {}) {
  const onValueChange = vi.fn<(target: string) => void>()
  renderWithClient(
    <TargetCards
      fileName="a.png"
      source="png"
      value={null}
      locked={false}
      onValueChange={onValueChange}
      {...props}
    />,
  )
  return onValueChange
}

describe('TargetCards', () => {
  it('offers only the available targets of the source and reports a pick', async () => {
    stubFormats()
    const user = userEvent.setup()
    const onValueChange = renderCards()

    await user.click(await screen.findByRole('radio', { name: 'JPEG' }))
    expect(screen.getByRole('radio', { name: 'WebP' })).toBeInTheDocument()
    expect(screen.queryByRole('radio', { name: 'GIF' })).not.toBeInTheDocument()
    expect(onValueChange).toHaveBeenCalledExactlyOnceWith('jpg')
  })

  it('names the file in the group label and checks the value', async () => {
    stubFormats()
    renderCards({ value: 'webp' })

    expect(await screen.findByRole('radiogroup', { name: 'Output format for a.png' })).toBeVisible()
    expect(screen.getByRole('radio', { name: 'WebP' })).toBeChecked()
  })

  it('says so for a file type the server does not know', async () => {
    stubFormats()
    renderCards({ source: undefined })

    expect(await screen.findByText('Convertly can’t convert this type of file.')).toBeVisible()
  })

  it('says so when no target is available', async () => {
    stubFormats(() =>
      Response.json({
        formats: [
          {
            format: 'png',
            extensions: ['.png'],
            targets: [{ format: 'gif', label: 'GIF', available: false }],
          },
        ],
      }),
    )
    renderCards()

    expect(await screen.findByText('No output formats are available right now.')).toBeVisible()
  })

  it('offers a retry when the formats fail to load', async () => {
    stubFormats(() => new Response(null, { status: 500 }))
    renderCards()

    expect(await screen.findByText('Couldn’t load the output formats.')).toBeVisible()
    expect(screen.getByRole('button', { name: 'Retry' })).toBeInTheDocument()
  })

  it('ignores picks while locked', async () => {
    stubFormats()
    const user = userEvent.setup()
    const onValueChange = renderCards({ value: 'jpg', locked: true })

    await user.click(await screen.findByRole('radio', { name: 'WebP' }))
    expect(screen.getByRole('radiogroup')).toHaveAttribute('aria-readonly', 'true')
    expect(screen.getByRole('radio', { name: 'JPEG' })).toBeChecked()
    expect(onValueChange).not.toHaveBeenCalled()
  })
})

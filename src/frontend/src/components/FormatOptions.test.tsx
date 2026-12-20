import { screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { imageCatalog } from '@/test/formatsOut'
import { createTestQueryClient, renderWithClient } from '@/test/queryClient'
import { stubApi } from '@/test/stubApi'
import { FormatOptions } from './FormatOptions'

beforeEach(() => {
  stubApi({ '/api/v1/formats': () => Response.json(imageCatalog) })
})

function renderOptions(target: string, onChange = vi.fn(), client = createTestQueryClient()) {
  renderWithClient(
    <FormatOptions source="png" target={target} values={{}} onChange={onChange} />,
    client,
  )
  return onChange
}

describe('FormatOptions', () => {
  it('opens to the options of the target', async () => {
    const user = userEvent.setup()
    renderOptions('jpg')

    await user.click(await screen.findByRole('button', { name: 'Options for JPEG' }))

    expect(screen.getByRole('spinbutton', { name: 'Quality' })).toBeVisible()
    expect(screen.getByRole('textbox', { name: 'Resize' })).toBeVisible()
    expect(screen.getByRole('checkbox', { name: 'Strip metadata' })).toBeVisible()
  })

  it('leaves out an option of another target', async () => {
    const user = userEvent.setup()
    renderOptions('webp')

    await user.click(await screen.findByRole('button', { name: 'Options for WebP' }))

    expect(screen.getByRole('combobox', { name: 'Mode' })).toBeVisible()
    expect(screen.queryByRole('spinbutton', { name: 'Quality' })).not.toBeInTheDocument()
  })

  it('reports a changed value', async () => {
    const user = userEvent.setup()
    const onChange = renderOptions('jpg')

    await user.click(await screen.findByRole('button', { name: 'Options for JPEG' }))
    await user.type(screen.getByRole('spinbutton', { name: 'Quality' }), '7')

    expect(onChange).toHaveBeenLastCalledWith({ quality: 7 })
  })

  it('shows nothing for a target without options', async () => {
    stubApi({
      '/api/v1/formats': () =>
        Response.json({
          ...imageCatalog,
          converters: imageCatalog.converters.map((converter) => ({ ...converter, options: [] })),
        }),
    })
    const client = createTestQueryClient()
    renderOptions('jpg', vi.fn(), client)

    await waitFor(() =>
      expect(client.getQueriesData({ queryKey: ['get', '/api/v1/formats'] })[0]?.[1]).toBeDefined(),
    )
    expect(screen.queryByRole('button', { name: /^Options/ })).not.toBeInTheDocument()
  })
})

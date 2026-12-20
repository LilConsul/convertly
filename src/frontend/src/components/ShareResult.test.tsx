import { screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { formatDateTime } from '@/lib/format'
import { renderWithClient } from '@/test/queryClient'
import { errorBody, stubApi } from '@/test/stubApi'
import { ShareResult } from './ShareResult'

const link = `${window.location.origin}/api/v1/shared/tok`
let shareAnswer: () => Response

beforeEach(() => {
  shareAnswer = () =>
    Response.json(
      { url: '/api/v1/shared/tok', expires_at: '2999-01-01T10:10:00Z' },
      { status: 201 },
    )
  stubApi({ '/api/v1/conversions/c1/share': () => shareAnswer() })
})

async function share() {
  const user = userEvent.setup()
  renderWithClient(<ShareResult conversionId="c1" label="WebP" />)
  await user.click(screen.getByRole('button', { name: 'Share WebP' }))
  return user
}

describe('ShareResult', () => {
  it('shares and shows the absolute link and its expiry', async () => {
    await share()

    expect(await screen.findByRole('textbox', { name: 'Share link for WebP' })).toHaveValue(link)
    const expires = formatDateTime(new Date('2999-01-01T10:10:00Z'), new Date())
    expect(screen.getByText(`Link expires ${expires}`)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Share WebP' })).not.toBeInTheDocument()
  })

  it('copies the link', async () => {
    const user = await share()

    await user.click(await screen.findByRole('button', { name: 'Copy share link for WebP' }))

    await expect(navigator.clipboard.readText()).resolves.toBe(link)
    expect(screen.getByRole('button', { name: 'Copy share link for WebP' })).toHaveTextContent(
      'Copied',
    )
    expect(screen.getByText('Link copied')).toHaveAttribute('aria-live', 'polite')
  })

  it('keeps the link when copying fails', async () => {
    const user = await share()
    vi.spyOn(navigator.clipboard, 'writeText').mockRejectedValue(new Error('Denied'))

    await user.click(await screen.findByRole('button', { name: 'Copy share link for WebP' }))

    expect(await screen.findByText("Couldn't copy. Select the link and copy it.")).toHaveAttribute(
      'aria-live',
      'polite',
    )
    expect(screen.getByRole('textbox', { name: 'Share link for WebP' })).toHaveValue(link)
  })

  it('shows the refusal and offers Share again', async () => {
    shareAnswer = () =>
      Response.json(errorBody('not_found', 404, 'The result is gone.'), { status: 404 })

    await share()

    expect(await screen.findByText("Couldn't share: The result is gone.")).toHaveAttribute(
      'aria-live',
      'polite',
    )
    expect(screen.getByRole('button', { name: 'Share WebP' })).toBeEnabled()
  })

  it('offers Share again once the link expired', async () => {
    const soon = new Date(Date.now() + 300).toISOString()
    shareAnswer = () =>
      Response.json({ url: '/api/v1/shared/tok', expires_at: soon }, { status: 201 })

    await share()
    expect(await screen.findByRole('textbox', { name: 'Share link for WebP' })).toBeInTheDocument()

    expect(await screen.findByRole('button', { name: 'Share WebP' })).toBeEnabled()
    expect(screen.queryByRole('textbox', { name: 'Share link for WebP' })).not.toBeInTheDocument()
  })
})

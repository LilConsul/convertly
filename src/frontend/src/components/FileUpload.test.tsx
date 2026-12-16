import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { FileUpload, FileUploadPreviewItem } from './FileUpload'

const text = (name = 'notes.txt') => new File(['four'], name, { type: 'text/plain' })

function renderItem(item: React.ReactNode) {
  return render(
    <FileUpload multiple onUpload={() => undefined}>
      {item}
    </FileUpload>,
  )
}

describe('FileUploadPreviewItem', () => {
  it('describes a file by its type and size', () => {
    renderItem(<FileUploadPreviewItem file={text()} />)

    expect(screen.getByText('notes.txt')).toBeInTheDocument()
    expect(screen.getByText('Text • 4 byte')).toBeInTheDocument()
  })

  it('renders from a name alone, without a type or size', () => {
    renderItem(<FileUploadPreviewItem name="old.png" onRemove={() => undefined} />)

    expect(screen.getByText('old.png')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Remove old.png' })).toBeInTheDocument()
    expect(screen.getByText('old.png').nextElementSibling).toBeEmptyDOMElement()
  })

  it('passes the derived type and size to getDescription', () => {
    const getDescription = vi.fn(
      ({ type, size }: { type?: string | undefined; size?: string | undefined }) => {
        return `${type} / ${size} / extra`
      },
    )
    renderItem(<FileUploadPreviewItem file={text()} getDescription={getDescription} />)

    expect(screen.getByText('Text / 4 byte / extra')).toBeInTheDocument()
    expect(getDescription).toHaveBeenCalledWith({ type: 'Text', size: '4 byte' })
  })

  it('announces a measured, an indeterminate or no progress', () => {
    const { rerender } = renderItem(<FileUploadPreviewItem file={text()} progress={40} />)
    expect(screen.getByRole('progressbar', { name: 'notes.txt progress' })).toHaveAttribute(
      'aria-valuenow',
      '40',
    )

    rerender(
      <FileUpload multiple onUpload={() => undefined}>
        <FileUploadPreviewItem file={text()} progress={null} progressLabel="Working" />
      </FileUpload>,
    )
    expect(screen.getByRole('progressbar', { name: 'Working' })).not.toHaveAttribute(
      'aria-valuenow',
    )

    rerender(
      <FileUpload multiple onUpload={() => undefined}>
        <FileUploadPreviewItem file={text()} />
      </FileUpload>,
    )
    expect(screen.queryByRole('progressbar')).not.toBeInTheDocument()
  })

  it('keeps the remove button usable while the progress fill covers the card', async () => {
    const onRemove = vi.fn()
    const user = userEvent.setup()
    renderItem(<FileUploadPreviewItem file={text()} progress={50} onRemove={onRemove} />)

    expect(screen.getByRole('progressbar')).toHaveClass('pointer-events-none')
    await user.click(screen.getByRole('button', { name: 'Remove notes.txt' }))

    expect(onRemove).toHaveBeenCalledTimes(1)
  })

  it('renders children in a row under the item', () => {
    renderItem(
      <FileUploadPreviewItem file={text()}>
        <p>Below</p>
      </FileUploadPreviewItem>,
    )

    expect(screen.getByText('Below').parentElement).toHaveAttribute('data-slot', 'item-footer')
  })

  it('labels the remove button with the given getRemoveLabel', async () => {
    const onRemove = vi.fn()
    const user = userEvent.setup()
    renderItem(
      <FileUploadPreviewItem
        file={text()}
        onRemove={onRemove}
        getRemoveLabel={(name) => `Drop ${name}`}
      />,
    )

    await user.click(screen.getByRole('button', { name: 'Drop notes.txt' }))

    expect(onRemove).toHaveBeenCalledTimes(1)
  })

  it('appends the error label after the description', () => {
    renderItem(<FileUploadPreviewItem file={text()} status="error" errorLabel="Too big" />)

    expect(screen.getByText(/Too big/)).toBeInTheDocument()
  })
})

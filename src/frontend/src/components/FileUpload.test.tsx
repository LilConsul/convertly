import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { fileDrag, textDrag } from '@/test/fileDrag'
import {
  FileUpload,
  FileUploadDropOverlay,
  FileUploadErrors,
  FileUploadPreviewItem,
} from './FileUpload'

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

  it('shows the progress as a bar under the description', () => {
    renderItem(<FileUploadPreviewItem file={text()} progress={50} />)

    const content = screen.getByText('Text • 4 byte').parentElement
    expect(content).toContainElement(screen.getByRole('progressbar'))
  })

  it('shows the extension on the thumbnail of a file that is not an image', () => {
    renderItem(<FileUploadPreviewItem file={new File(['x'], 'report.docx')} />)

    expect(screen.getByText('DOCX')).toBeInTheDocument()
  })

  it('shows the extension on the thumbnail of a name-only item', () => {
    renderItem(<FileUploadPreviewItem name="old.md" />)

    expect(screen.getByText('MD')).toBeInTheDocument()
  })

  it('puts the aside before the remove button in tab order', async () => {
    const user = userEvent.setup()
    renderItem(
      <FileUploadPreviewItem
        file={text()}
        aside={<button type="button">Pick</button>}
        onRemove={() => undefined}
      />,
    )

    await user.tab()
    expect(screen.getByRole('button', { name: 'Pick' })).toHaveFocus()
    await user.tab()
    expect(screen.getByRole('button', { name: 'Remove notes.txt' })).toHaveFocus()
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

describe('FileUploadDropOverlay', () => {
  const small = new File(['four'], 'small.txt')
  const big = new File(['far too long'], 'big.txt')

  function renderOverlay(props: { disabled?: boolean } = {}) {
    const onUpload = vi.fn()
    render(
      <FileUpload
        multiple
        maxSize={10}
        onUpload={onUpload}
        getFileTooLargeMessage={(file) => `${file.name} is too big`}
        {...props}
      >
        <FileUploadDropOverlay />
        <FileUploadErrors />
      </FileUpload>,
    )
    return onUpload
  }

  it('shows the number of dragged files while they are over the page', async () => {
    renderOverlay()

    fireEvent.dragEnter(document.body, fileDrag([small, big]))
    fireEvent.dragEnter(await screen.findByText('Drop to add files'), fileDrag([small, big]))

    expect(await screen.findByText('Drop to add 2 files')).toBeInTheDocument()
    expect(screen.getByText('anywhere on the page')).toBeInTheDocument()
  })

  it('stays while the pointer moves from the page onto it', async () => {
    renderOverlay()

    fireEvent.dragEnter(document.body, fileDrag([small]))
    fireEvent.dragEnter(await screen.findByText(/^Drop to add/), fileDrag([small]))
    fireEvent.dragLeave(document.body, fileDrag([small]))

    expect(screen.getByText(/^Drop to add/)).toBeInTheDocument()
  })

  it('shows nothing for a drag that carries no files', () => {
    renderOverlay()

    fireEvent.dragEnter(document.body, textDrag())

    expect(screen.queryByText(/^Drop to add/)).not.toBeInTheDocument()
  })

  it('adds the dropped files that pass validation and reports the rest', async () => {
    const onUpload = renderOverlay()

    fireEvent.dragEnter(document.body, fileDrag([small, big]))
    fireEvent.drop(await screen.findByText(/^Drop to add/), fileDrag([small, big]))

    await waitFor(() => expect(onUpload).toHaveBeenCalledExactlyOnceWith([small]))
    expect(screen.getByText('big.txt is too big')).toBeInTheDocument()
  })

  it('hides after a drop, and the next drag that leaves hides it again', async () => {
    renderOverlay()
    fireEvent.dragEnter(document.body, fileDrag([small]))
    const title = await screen.findByText(/^Drop to add/)
    fireEvent.dragEnter(title, fileDrag([small]))
    fireEvent.drop(title, fileDrag([small]))
    await waitFor(() => expect(screen.queryByText(/^Drop to add/)).not.toBeInTheDocument())

    fireEvent.dragEnter(document.body, fileDrag([small]))
    expect(await screen.findByText(/^Drop to add/)).toBeInTheDocument()
    fireEvent.dragLeave(document.body, fileDrag([small]))

    await waitFor(() => expect(screen.queryByText(/^Drop to add/)).not.toBeInTheDocument())
  })

  it('says uploads are unavailable while disabled and keeps the browser from opening the file', async () => {
    const onUpload = renderOverlay({ disabled: true })

    fireEvent.dragEnter(document.body, fileDrag([small]))
    const title = await screen.findByText('Uploads are unavailable right now')
    const opened = fireEvent.drop(title, fileDrag([small]))

    expect(opened).toBe(false)
    expect(onUpload).not.toHaveBeenCalled()
  })
})

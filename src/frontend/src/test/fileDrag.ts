type DragItem = { kind: 'file' | 'string'; type: string; getAsFile: () => File | null }

function dragInit(types: string[], items: DragItem[], files: File[]) {
  return { dataTransfer: { types, items, files, dropEffect: 'none' } }
}

/** `fireEvent` init for a drag of `files`, as a browser describes one: type `Files`, one item each. */
export const fileDrag = (files: File[]) =>
  dragInit(
    ['Files'],
    files.map((file) => ({ kind: 'file', type: file.type, getAsFile: () => file })),
    files,
  )

/** `fireEvent` init for a drag of selected text, which carries no files. */
export const textDrag = () =>
  dragInit(['text/plain'], [{ kind: 'string', type: 'text/plain', getAsFile: () => null }], [])

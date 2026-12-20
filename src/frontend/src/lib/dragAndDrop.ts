/**
 * The number of files in a drag; `null` when the browser lists no items, as some do until the
 * drop.
 */
export function draggedFileCount(
  dataTransfer: { items?: ArrayLike<{ kind: string }> } | null,
): number | null {
  const items = Array.from(dataTransfer?.items ?? [])
  return items.length === 0 ? null : items.filter(({ kind }) => kind === 'file').length
}

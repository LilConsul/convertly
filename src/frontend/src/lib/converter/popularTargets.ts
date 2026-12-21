/**
 * The formats most people convert to, by the source's category, each with a short reason to pick
 * it. The API has no notion of popularity, so the picker's first group comes from here.
 */
export const POPULAR_TARGETS: Readonly<
  Record<string, readonly { format: string; hint: string }[]>
> = {
  image: [
    { format: 'webp', hint: 'small, for the web' },
    { format: 'jpg', hint: 'photos, works everywhere' },
    { format: 'png', hint: 'sharp edges, transparency' },
  ],
  document: [
    { format: 'pdf', hint: 'looks the same everywhere' },
    { format: 'docx', hint: 'editable in Word' },
  ],
  audio: [
    { format: 'mp3', hint: 'plays everywhere' },
    { format: 'flac', hint: 'lossless' },
  ],
  video: [
    { format: 'mp4', hint: 'plays everywhere' },
    { format: 'webm', hint: 'for the web' },
  ],
}

type Option = { format: string; label: string }

/**
 * Splits `options` into the popular ones for `category`, in the table's order and with their hint,
 * and the rest in their own order. The `source` format itself is never popular: converting a PDF
 * to PDF is rarely what the user came for, so it stays among the rest.
 */
export function groupTargets(
  options: Option[],
  category: string | undefined,
  source: string | undefined,
) {
  const popular = (category === undefined ? [] : (POPULAR_TARGETS[category] ?? [])).flatMap(
    ({ format, hint }) => {
      const option = options.find((candidate) => candidate.format === format)
      return option && format !== source ? [{ ...option, hint }] : []
    },
  )
  const other = options.filter(({ format }) => !popular.some((pick) => pick.format === format))
  return { popular, other }
}

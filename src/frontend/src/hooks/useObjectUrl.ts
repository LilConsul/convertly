import { useEffect, useState } from 'react'

/**
 * Gives a `blob:` URL for a local `Blob` or `File`, so an `<img>`, `<video>` or download link can
 * show it without uploading it or reading it into memory as a data URL. The hook owns the URL's
 * lifetime: an object URL keeps its blob alive until it is revoked, so this revokes the previous
 * one whenever `blob` changes and on unmount.
 *
 * @param blob - The content to expose, or `null` for none. The URL is tied to this reference, so
 *   pass a stable one: a new `Blob` on every render creates and revokes a URL on every render.
 * @returns The object URL, or `null` when `blob` is `null`. It is also `null` on the first render
 *   for a new blob, because the URL is created in an effect.
 *
 * @example
 * const url = useObjectUrl(file)
 * return url ? <a href={url} download={file.name}>Download</a> : null
 */
export function useObjectUrl(blob: Blob | null) {
  const [url, setUrl] = useState<string | null>(null)

  useEffect(() => {
    if (!blob) {
      setUrl(null)
      return
    }
    const objectUrl = URL.createObjectURL(blob)
    setUrl(objectUrl)
    return () => URL.revokeObjectURL(objectUrl)
  }, [blob])

  return url
}

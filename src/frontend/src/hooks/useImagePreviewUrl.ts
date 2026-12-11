import { useEffect, useState } from 'react'
import { useObjectUrl } from './useObjectUrl'

/**
 * Gives a thumbnail URL for `file` only once the browser has proven it can render it, so an
 * `<img>` never shows a broken image. A file whose MIME type is `image/*` can still fail to
 * decode (HEIC in Chrome, for example). For those, and for any file that isn't an image, the
 * caller shows a fallback such as a file-type icon. `FileUploadPreviewItem` uses it this way.
 *
 * The URL comes from `useObjectUrl`, so it is revoked when `file` changes or on unmount; don't
 * keep it beyond that.
 *
 * @param file - The file to preview, or `null` for none.
 * @returns The object URL once `HTMLImageElement.decode()` succeeds. Otherwise `null`: while
 *   decoding, for a non-image, for an image the browser can't decode, and for `null`. A decode
 *   that finishes after `file` has changed is ignored.
 *
 * @example
 * const previewUrl = useImagePreviewUrl(file)
 * return previewUrl ? <img src={previewUrl} alt="" /> : <FileIcon />
 */
export function useImagePreviewUrl(file: File | null) {
  const url = useObjectUrl(file?.type.startsWith('image/') ? file : null)
  const [decodedUrl, setDecodedUrl] = useState<string | null>(null)

  useEffect(() => {
    setDecodedUrl(null)
    if (!url) {
      return
    }
    let current = true
    const image = new Image()
    image.src = url
    image.decode().then(
      () => current && setDecodedUrl(url),
      () => current && setDecodedUrl(null),
    )
    return () => {
      current = false
    }
  }, [url])

  return decodedUrl
}

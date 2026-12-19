import { useCallback, useRef, useState } from 'react'
import { messageOf } from '@/lib/api/errors'
import type { UploadResult, UploadState } from '@/lib/converter/types'
import { uploadFile } from '@/lib/converter/uploadFile'

/**
 * Uploads one file: `upload` resolves with the server's file id and detected format and rejects
 * when the upload fails, `state` follows its progress, `abort` stops it and does nothing when no
 * upload runs. An aborted upload never writes `state` again, and its promise rejects or never
 * settles; the next `upload` owns `state` from its call on. In development StrictMode runs the
 * row's effect twice, so every upload starts as upload, abort, upload. `upload` and `abort` keep
 * their identity across renders, because that effect depends on them.
 */
export function useUpload(): {
  state: UploadState
  upload(file: File): Promise<UploadResult>
  abort(): void
} {
  const [state, setState] = useState<UploadState>({ status: 'idle' })
  const current = useRef<AbortController | null>(null)

  const abort = useCallback(() => {
    current.current?.abort()
    current.current = null
  }, [])

  const upload = useCallback(async (file: File) => {
    current.current?.abort()
    const controller = new AbortController()
    current.current = controller
    const owns = () => current.current === controller
    const report = (next: UploadState) => {
      if (owns()) {
        setState(next)
      }
    }
    try {
      const result = await uploadFile(file, controller.signal, report)
      report({ status: 'ready', ...result })
      return result
    } catch (error) {
      report({ status: 'error', message: messageOf(error) })
      throw error
    }
  }, [])

  return { state, upload, abort }
}

import type { components } from '@/lib/api/schema'

type FileOut = components['schemas']['FileOut']

/** A WebP result `r1` that expires in 2999, with `overrides` applied. */
export function fileOut(overrides: Partial<FileOut> = {}): FileOut {
  return {
    id: 'r1',
    name: 'a.webp',
    size: 48_200,
    format: 'webp',
    category: 'image',
    sha256: 'ab',
    created_at: '2026-12-19T00:00:00Z',
    expires_at: '2999-01-01T00:00:00Z',
    ...overrides,
  }
}

/** A `GET /files` answer listing `files`. */
export const fileList = (...files: FileOut[]) =>
  Response.json({ items: files, limit: 20, first: '', next: null, prev: null })

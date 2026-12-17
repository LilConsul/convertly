import { describe, expect, it } from 'vitest'
import { sha256Hex } from './sha256'

describe('sha256Hex', () => {
  it('hashes like the standard vector', async () => {
    expect(await sha256Hex(new Blob(['abc']))).toBe(
      'ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad',
    )
  })

  it('gives the same hash across chunk boundaries and reports progress up to 100', async () => {
    const progress: number[] = []

    const chunked = await sha256Hex(new Blob(['abcdefg']), (percent) => progress.push(percent), 3)

    expect(chunked).toBe(await sha256Hex(new Blob(['abcdefg'])))
    expect(progress).toEqual([42, 85, 100])
  })
})

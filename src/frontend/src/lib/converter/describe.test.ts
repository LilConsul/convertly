import { describe, expect, it } from 'vitest'
import { conversionStatusText, detectedLabel, uploadStatusText } from './describe'
import type { ConversionState, UploadState } from './types'

describe('conversionStatusText', () => {
  it.each([
    [{ status: 'submitting' }, 'Starting…'],
    [{ status: 'queued', position: 3 }, 'Queued, position 3'],
    [{ status: 'queued', position: null }, 'Queued'],
    [{ status: 'running', percent: 40 }, 'Converting 40%'],
    [{ status: 'running', percent: null }, 'Converting…'],
    [{ status: 'cancelling' }, 'Cancelling…'],
    [{ status: 'done', resultFileId: 'out' }, 'Done'],
    [{ status: 'failed', message: 'No tool.' }, 'No tool.'],
    [{ status: 'cancelled' }, 'Cancelled'],
  ] satisfies [ConversionState, string][])('maps %j to "%s"', (state, text) => {
    expect(conversionStatusText(state)).toBe(text)
  })
})

describe('uploadStatusText', () => {
  it('says an upload that has not started is waiting', () => {
    expect(uploadStatusText({ status: 'idle' })).toBe('Waiting to upload')
  })

  it('names the phase and the percentage', () => {
    expect(uploadStatusText({ status: 'hashing', progress: 35 })).toBe('Preparing 35%')
    expect(uploadStatusText({ status: 'uploading', progress: 63 })).toBe('Uploading 63%')
    expect(uploadStatusText({ status: 'uploading', progress: null })).toBe('Uploading')
  })

  it('adds the detected format to Ready', () => {
    const ready: UploadState = { status: 'ready', fileId: 'f1', format: 'jpg' }
    expect(uploadStatusText(ready)).toBe('Ready')
    expect(uploadStatusText(ready, 'JPEG')).toBe('Ready • Detected JPEG')
  })

  it('has no text for a failed upload, whose reason is the error label', () => {
    expect(uploadStatusText({ status: 'error', message: 'Nope.' })).toBeUndefined()
  })
})

describe('detectedLabel', () => {
  const rows = [
    { format: 'png', extensions: ['.png'] },
    { format: 'jpg', extensions: ['.jpg', '.jpeg'] },
  ]

  it('names the format only when the extension disagrees', () => {
    expect(detectedLabel('photo.png', 'jpg', rows)).toBe('JPEG')
    expect(detectedLabel('photo.png', 'png', rows)).toBeUndefined()
  })

  it('names nothing before the upload detects a format or without format rows', () => {
    expect(detectedLabel('photo.png', undefined, rows)).toBeUndefined()
    expect(detectedLabel('photo.png', 'jpg', undefined)).toBeUndefined()
  })
})

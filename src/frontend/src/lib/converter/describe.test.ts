import { describe, expect, it } from 'vitest'
import {
  conversionStatusText,
  detectedLabel,
  downloadLabel,
  estimatedStartText,
  queueLoadText,
  targetLabel,
  uploadStatusText,
} from './describe'
import type { ConversionState, UploadState } from './types'

describe('conversionStatusText', () => {
  it.each([
    [{ status: 'waiting', for: 'slot' }, 'Waiting for a free slot'],
    [{ status: 'waiting', for: 'upload' }, 'Waiting for the file to be uploaded again'],
    [{ status: 'submitting' }, 'Starting…'],
    [{ status: 'queued', position: 3, estimatedStart: null }, 'Queued, position 3'],
    [{ status: 'queued', position: null, estimatedStart: null }, 'Queued'],
    [{ status: 'running', percent: 40 }, 'Converting 40%'],
    [{ status: 'running', percent: null }, 'Converting…'],
    [{ status: 'cancelling' }, 'Cancelling…'],
    [{ status: 'done', resultFileId: 'out' }, 'Ready'],
    [{ status: 'failed', message: 'No tool.' }, 'No tool.'],
    [{ status: 'cancelled' }, 'Cancelled'],
  ] satisfies [ConversionState, string][])('maps %j to "%s"', (state, text) => {
    expect(conversionStatusText(state)).toBe(text)
  })
})

describe('uploadStatusText', () => {
  it('says an upload that has not started is waiting', () => {
    expect(uploadStatusText({ status: 'idle' }, new Date())).toBe('Waiting to upload')
  })

  it('names the phase and the percentage', () => {
    expect(uploadStatusText({ status: 'hashing', progress: 35 }, new Date())).toBe('Preparing 35%')
    expect(uploadStatusText({ status: 'uploading', progress: 63 }, new Date())).toBe(
      'Uploading 63%',
    )
    expect(uploadStatusText({ status: 'uploading', progress: null }, new Date())).toBe('Uploading')
  })

  it('adds the detected format and the expiry to Ready', () => {
    const now = new Date(2026, 11, 19, 9)
    const ready: UploadState = {
      status: 'ready',
      fileId: 'f1',
      format: 'jpg',
      expiresAt: new Date(2026, 11, 19, 14, 30).toISOString(),
    }
    expect(uploadStatusText(ready, now)).toBe('Ready • Expires 2:30 PM')
    expect(uploadStatusText(ready, now, 'JPEG')).toBe('Ready • Detected JPEG • Expires 2:30 PM')
  })

  it('says an upload that expired is expired', () => {
    expect(uploadStatusText({ status: 'expired' }, new Date())).toBe('Expired')
  })

  it('has no text for a failed upload, whose reason is the error label', () => {
    expect(uploadStatusText({ status: 'error', message: 'Nope.' }, new Date())).toBeUndefined()
  })
})

describe('detectedLabel', () => {
  const rows = [
    { format: 'png', label: 'PNG', extensions: ['.png'] },
    { format: 'jpg', label: 'JPEG', extensions: ['.jpg', '.jpeg'] },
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

describe('downloadLabel', () => {
  it('adds ZIP to the label of a zipped result', () => {
    expect(downloadLabel('PNG', 'zip')).toBe('PNG (ZIP)')
  })

  it('keeps the label of any other result, or before its format is known', () => {
    expect(downloadLabel('JPEG', 'jpeg')).toBe('JPEG')
    expect(downloadLabel('PNG', undefined)).toBe('PNG')
  })
})

describe('targetLabel', () => {
  const rows = [
    {
      format: 'avif',
      label: 'AVIF',
      category: 'image',
      aliases: [],
      extensions: ['.avif'],
      mime: 'image/avif',
      targets: [
        { format: 'jxl', label: 'JPEG XL', converter: 'image', available: false, reason: null },
      ],
    },
  ]

  it('takes the label of a target from any format that converts to it', () => {
    expect(targetLabel('jxl', rows)).toBe('JPEG XL')
  })

  it('falls back to the key for an unknown target or without format rows', () => {
    expect(targetLabel('bmp', rows)).toBe('bmp')
    expect(targetLabel('jxl', undefined)).toBe('jxl')
  })
})

describe('estimatedStartText', () => {
  const now = new Date(2026, 11, 20, 10)
  const at = new Date(2026, 11, 20, 10, 5).toISOString()

  it('says when a queued conversion starts', () => {
    expect(estimatedStartText({ status: 'queued', position: 3, estimatedStart: at }, now)).toBe(
      'Starts about 10:05 AM',
    )
  })

  it.each([
    [{ status: 'queued', position: 3, estimatedStart: null }],
    [
      {
        status: 'queued',
        position: 3,
        estimatedStart: new Date(2026, 11, 20, 9, 59).toISOString(),
      },
    ],
    [{ status: 'running', percent: 40 }],
  ] satisfies [ConversionState][])('says nothing for %j', (state) => {
    expect(estimatedStartText(state, now)).toBeUndefined()
  })
})

describe('queueLoadText', () => {
  const queue = (waiting: number, estimated_wait_seconds: number | null) => ({
    name: 'fast',
    waiting,
    running: 0,
    workers: 1,
    slots: 1,
    average_wait_seconds: null,
    average_run_seconds: null,
    estimated_wait_seconds,
  })

  it('totals the waiting conversions and gives the longest wait', () => {
    expect(queueLoadText([queue(12, 8.4), queue(0, null)])).toBe(
      '12 conversions waiting • Wait about 9 seconds',
    )
  })

  it('leaves the wait out when no queue estimates it', () => {
    expect(queueLoadText([queue(1, null), queue(0, null)])).toBe('1 conversion waiting')
  })

  it('leaves the wait out when a queue with waiting conversions has no estimate', () => {
    expect(queueLoadText([queue(3, 2), queue(2, null)])).toBe('5 conversions waiting')
  })

  it('rounds a zero wait up to a second', () => {
    expect(queueLoadText([queue(2, 0)])).toBe('2 conversions waiting • Wait about 1 second')
  })

  it('says nothing when nothing waits', () => {
    expect(queueLoadText([queue(0, 5), queue(0, null)])).toBeUndefined()
  })
})

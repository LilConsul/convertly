import type { components } from '@/lib/api/schema'

type ConversionOut = components['schemas']['ConversionOut']

/** A queued `ConversionOut` of `f1` to JPEG, with `overrides` applied. */
export function conversionOut(overrides: Partial<ConversionOut> = {}): ConversionOut {
  return {
    id: 'c1',
    href: '/api/v1/conversions/c1',
    batch_id: null,
    status: 'not_started',
    attempts: 0,
    cancel_requested: false,
    progress: { stage: 'queued', step: null, percent: null },
    queue: { name: 'fast', position: null, estimated_start: null },
    source: { file_id: 'f1', format: 'png' },
    target: 'jpg',
    converter: 'image',
    options: {},
    result: null,
    errors: [],
    report: null,
    created_at: '2026-12-17T10:00:00Z',
    started_at: null,
    finished_at: null,
    expires_at: '2026-12-18T10:00:00Z',
    trace: null,
    ...overrides,
  }
}

import { describe, expect, it } from 'vitest'
import type { components } from '@/lib/api/schema'
import { conversionOut } from '@/test/conversionOut'
import {
  isCancellable,
  isFinished,
  stateOfConversion,
  stateOfDone,
  stateOfProgress,
} from './conversionState'
import type { ConversionState } from './types'

type ConversionOut = components['schemas']['ConversionOut']
type DoneEventOut = components['schemas']['DoneEventOut']
type ProgressEventOut = components['schemas']['ProgressEventOut']

const result = { file_id: 'r1', href: '/api/v1/files/r1' }
const boom = { code: 'internal_error', message: 'Boom', more_info: '' } as const

describe('stateOfProgress', () => {
  it.each([
    [
      { stage: 'queued', percent: null, queue_position: 2 },
      { status: 'queued', position: 2, estimatedStart: null },
    ],
    [
      { stage: 'converting', percent: 40, queue_position: null },
      { status: 'running', percent: 40 },
    ],
    [
      { stage: 'packaging', percent: null, queue_position: null },
      { status: 'running', percent: null },
    ],
  ] satisfies [Pick<ProgressEventOut, 'stage' | 'percent' | 'queue_position'>, ConversionState][])(
    'maps %j to %j',
    (event, state) => {
      expect(stateOfProgress(event)).toEqual(state)
    },
  )

  it('keeps the estimated start of a queued progress event', () => {
    expect(
      stateOfProgress({
        stage: 'queued',
        percent: null,
        queue_position: 2,
        estimated_start: '2026-12-20T10:05:00Z',
      }),
    ).toEqual({ status: 'queued', position: 2, estimatedStart: '2026-12-20T10:05:00Z' })
  })

  it('a progress event without estimated_start has none', () => {
    expect(stateOfProgress({ stage: 'queued', percent: null, queue_position: 2 })).toEqual({
      status: 'queued',
      position: 2,
      estimatedStart: null,
    })
  })
})

describe('stateOfDone', () => {
  it.each([
    [
      { status: 'succeeded', result, errors: [] },
      { status: 'done', resultFileId: 'r1' },
    ],
    [
      { status: 'failed', result: null, errors: [boom] },
      { status: 'failed', message: 'Boom' },
    ],
    [
      { status: 'failed', result: null, errors: [] },
      { status: 'failed', message: 'The conversion failed.' },
    ],
    [{ status: 'cancelled', result: null, errors: [] }, { status: 'cancelled' }],
    [
      { status: 'succeeded', result: null, errors: [] },
      { status: 'failed', message: 'The conversion finished without a result.' },
    ],
  ] satisfies [Pick<DoneEventOut, 'status' | 'result' | 'errors'>, ConversionState][])(
    'maps %j to %j',
    (event, state) => {
      expect(stateOfDone(event)).toEqual(state)
    },
  )
})

describe('stateOfConversion', () => {
  it.each([
    [
      conversionOut({
        status: 'not_started',
        queue: { name: 'fast', position: 3, estimated_start: null },
      }),
      { status: 'queued', position: 3, estimatedStart: null },
    ],
    [
      conversionOut({
        status: 'in_progress',
        progress: { stage: 'converting', step: 'encode', percent: 40 },
      }),
      { status: 'running', percent: 40 },
    ],
    [
      conversionOut({
        status: 'in_progress',
        cancel_requested: true,
        progress: { stage: 'converting', step: null, percent: 40 },
      }),
      { status: 'cancelling' },
    ],
    [
      conversionOut({
        status: 'succeeded',
        result,
        progress: { stage: 'succeeded', step: null, percent: 100 },
      }),
      { status: 'done', resultFileId: 'r1' },
    ],
  ] satisfies [ConversionOut, ConversionState][])('maps a %s conversion', (conversion, state) => {
    expect(stateOfConversion(conversion)).toEqual(state)
  })

  it('takes the estimated start from ConversionOut.queue', () => {
    const conversion = conversionOut({
      status: 'not_started',
      queue: { name: 'slow', position: 1, estimated_start: '2026-12-20T10:05:00Z' },
    })

    expect(stateOfConversion(conversion)).toEqual({
      status: 'queued',
      position: 1,
      estimatedStart: '2026-12-20T10:05:00Z',
    })
  })
})

const states: [ConversionState | undefined, { finished: boolean; cancellable: boolean }][] = [
  [undefined, { finished: false, cancellable: false }],
  [
    { status: 'waiting', for: 'slot' },
    { finished: false, cancellable: false },
  ],
  [{ status: 'submitting' }, { finished: false, cancellable: false }],
  [
    { status: 'queued', position: null, estimatedStart: null },
    { finished: false, cancellable: true },
  ],
  [
    { status: 'running', percent: 40 },
    { finished: false, cancellable: true },
  ],
  [{ status: 'cancelling' }, { finished: false, cancellable: false }],
  [
    { status: 'done', resultFileId: 'r1' },
    { finished: true, cancellable: false },
  ],
  [
    { status: 'failed', message: 'Boom' },
    { finished: true, cancellable: false },
  ],
  [{ status: 'cancelled' }, { finished: true, cancellable: false }],
]

describe('isFinished and isCancellable', () => {
  it.each(states)('read %j as %j', (state, { finished, cancellable }) => {
    expect(isFinished(state)).toBe(finished)
    expect(isCancellable(state)).toBe(cancellable)
  })
})

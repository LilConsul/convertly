import type { components } from '@/lib/api/schema'
import { formatNumber } from '@/lib/format'

export type OptionInfo = components['schemas']['OptionInfo']
export type OptionValue = string | number | boolean
export type OptionValues = Readonly<Record<string, OptionValue>>

/**
 * The value the user set, else the option's default; `undefined` when neither is a string, number
 * or boolean, since the API types a default as any JSON value.
 */
export function valueOrDefault(option: OptionInfo, values: OptionValues): OptionValue | undefined {
  const value = values[option.name] ?? option.default
  return typeof value === 'string' || typeof value === 'number' || typeof value === 'boolean'
    ? value
    : undefined
}

/** The option's allowed range as a hint, `"1–100"` or `"> 0, ≤ 1"`; `undefined` without bounds. */
export function rangeText(option: OptionInfo): string | undefined {
  const { minimum, maximum, exclusive_minimum, exclusive_maximum } = option
  if (minimum !== null && maximum !== null && !exclusive_minimum && !exclusive_maximum) {
    return `${formatNumber(minimum)}–${formatNumber(maximum)}`
  }
  const parts = [
    minimum === null ? null : `${exclusive_minimum ? '>' : '≥'} ${formatNumber(minimum)}`,
    maximum === null ? null : `${exclusive_maximum ? '<' : '≤'} ${formatNumber(maximum)}`,
  ].filter((part) => part !== null)
  return parts.length > 0 ? parts.join(', ') : undefined
}

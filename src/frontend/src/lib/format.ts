const BYTE_UNITS = ['B', 'KB', 'MB', 'GB', 'TB'] as const

const decimal = new Intl.NumberFormat('en', { maximumFractionDigits: 1 })

/** Human-readable size in binary units: `formatBytes(104857600)` is `"100 MB"`. */
export function formatBytes(bytes: number): string {
  let value = bytes
  let unit = 0
  while (value >= 1024 && unit < BYTE_UNITS.length - 1) {
    value /= 1024
    unit += 1
  }
  return `${decimal.format(value)} ${BYTE_UNITS[unit]}`
}

const alternatives = new Intl.ListFormat('en', { type: 'disjunction' })

/** Items as an "or" list: `formatOr(['PNG', 'JPG', 'GIF'])` is `"PNG, JPG, or GIF"`. */
export function formatOr(items: readonly string[]): string {
  return alternatives.format(items)
}

const DURATION_UNITS = [
  ['day', 86_400],
  ['hour', 3600],
  ['minute', 60],
  ['second', 1],
] as const

/** Human-readable duration in the largest whole unit: `formatDuration(3600)` is `"1 hour"`. */
export function formatDuration(seconds: number): string {
  for (const [name, size] of DURATION_UNITS) {
    if (seconds >= size) {
      const value = Math.round((seconds / size) * 10) / 10
      return `${decimal.format(value)} ${name}${value === 1 ? '' : 's'}`
    }
  }
  return `${decimal.format(seconds)} seconds`
}

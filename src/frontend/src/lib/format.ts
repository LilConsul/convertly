const BYTE_UNITS = ['byte', 'kilobyte', 'megabyte', 'gigabyte', 'terabyte', 'petabyte'] as const

type ByteFormatOptions = Pick<
  Intl.NumberFormatOptions,
  'minimumFractionDigits' | 'maximumFractionDigits' | 'roundingMode'
>

/**
 * Human-readable size in decimal units (1 kB = 1000 B): `formatBytes(2e8)` is `"200 MB"`.
 * `options` tune the number as in `Intl.NumberFormat`; by default one decimal at most.
 */
export function formatBytes(bytes: number, options: ByteFormatOptions = {}): string {
  let value = bytes
  let unit = 0
  while (value >= 1000 && unit < BYTE_UNITS.length - 1) {
    value /= 1000
    unit += 1
  }
  const number = {
    // Intl throws when the minimum exceeds the maximum, so the default maximum yields to it.
    maximumFractionDigits: Math.max(1, options.minimumFractionDigits ?? 0),
    ...options,
  }
  if (unit === 0) {
    // Intl's short `byte` is the whole word ("0 byte"), so the symbol is added here.
    return `${new Intl.NumberFormat('en', number).format(value)} B`
  }
  return new Intl.NumberFormat('en', {
    style: 'unit',
    unit: BYTE_UNITS[unit],
    unitDisplay: 'short',
    ...number,
  }).format(value)
}

const alternatives = new Intl.ListFormat('en', { type: 'disjunction' })

/** Items as an "or" list: `formatOr(['PNG', 'JPG', 'GIF'])` is `"PNG, JPG, or GIF"`. */
export function formatOr(items: readonly string[]): string {
  return alternatives.format(items)
}

const numberFormat = new Intl.NumberFormat('en')

/** A number as English text: `formatNumber(12500)` is `"12,500"`. */
export function formatNumber(value: number): string {
  return numberFormat.format(value)
}

const decimal = new Intl.NumberFormat('en', { maximumFractionDigits: 1 })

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

const time = new Intl.DateTimeFormat('en', { timeStyle: 'short' })
const dateTime = new Intl.DateTimeFormat('en', {
  month: 'short',
  day: 'numeric',
  hour: 'numeric',
  minute: '2-digit',
})

/** A moment in local time, without its date on `now`'s day: `"2:30 PM"` or `"Dec 20, 2:30 PM"`. */
export function formatDateTime(date: Date, now: Date): string {
  return date.toDateString() === now.toDateString() ? time.format(date) : dateTime.format(date)
}

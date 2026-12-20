export { cn } from 'cn'

export function unique<T extends readonly unknown[]>(array: T): T[number][] {
  return [...new Set(array)]
}

export function isObject(value: unknown): value is object {
  return typeof value === 'object' && value !== null
}

/** A copy of `record` with `key` set to `value`. */
export function withEntry<T>(
  record: Readonly<Record<string, T>>,
  key: string,
  value: T,
): Record<string, T> {
  return { ...record, [key]: value }
}

/** A copy of `record` without `key`. */
export function withoutEntry<T>(
  record: Readonly<Record<string, T>>,
  key: string,
): Record<string, T> {
  const { [key]: _removed, ...rest } = record
  return rest
}

/** A copy of `record` with only those of `keys` it has. */
export function pickEntries<T>(
  record: Readonly<Record<string, T>>,
  keys: readonly string[],
): Record<string, T> {
  return Object.fromEntries(Object.entries(record).filter(([key]) => keys.includes(key)))
}

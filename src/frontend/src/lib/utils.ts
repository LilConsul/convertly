export { cn } from 'cn'

export function unique<T extends readonly unknown[]>(array: T): T[number][] {
  return [...new Set(array)]
}

/**
 * `{ key: [value, …] }` becomes `{ value: key }`. A value listed under two keys has no single key:
 * by default that throws, and with `onDuplicate: 'omit'` the value is left out.
 */
export function invertGroups<K extends string, V extends PropertyKey>(
  groups: Readonly<Record<K, readonly V[]>>,
  { onDuplicate = 'throw' }: { onDuplicate?: 'throw' | 'omit' } = {},
): Partial<Record<V, K>> {
  const isKey = (key: string): key is K => Object.hasOwn(groups, key)
  // No prototype, so values such as `constructor` don't find inherited members.
  const inverted = Object.create(null) as Partial<Record<V, K>>
  const shared = new Set<V>()
  for (const [key, values] of Object.entries<readonly V[]>(groups)) {
    if (!isKey(key)) {
      continue
    }
    for (const value of values) {
      if (shared.has(value)) {
        continue
      }
      const existing = inverted[value]
      if (existing !== undefined) {
        if (onDuplicate === 'throw') {
          throw new Error(`"${String(value)}" is listed under both "${existing}" and "${key}"`)
        }
        shared.add(value)
        delete inverted[value]
        continue
      }
      inverted[value] = key
    }
  }
  return inverted
}

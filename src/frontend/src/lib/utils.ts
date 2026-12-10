export { cn } from 'cn'

export function unique<T extends readonly unknown[]>(array: T): T[number][] {
  return [...new Set(array)]
}

/**
 * Groups `items` by `toKey(item)` into the `toValue(item)` of every item with that key, in input
 * order. Like any object, integer-like keys are listed first, in numeric order.
 */
export function groupBy<T, K extends PropertyKey, V>(
  items: Iterable<T>,
  toKey: (item: T) => K,
  toValue: (item: T) => V,
): Partial<Record<K, V[]>> {
  // No prototype, so keys such as `toString` don't find inherited members.
  const groups = Object.create(null) as Partial<Record<K, V[]>>
  for (const item of items) {
    const key = toKey(item)
    const values = groups[key] ?? []
    values.push(toValue(item))
    groups[key] = values
  }
  return groups
}

/**
 * The inverse of `groupBy`: `{ key: [value, …] }` becomes `{ value: key }`. Throws if two keys
 * list the same value, since that value would have no single key.
 */
export function invertGroups<K extends string, V extends PropertyKey>(
  groups: Readonly<Record<K, readonly V[]>>,
): Partial<Record<V, K>> {
  const isKey = (key: string): key is K => Object.hasOwn(groups, key)
  // No prototype, so values such as `constructor` don't find inherited members.
  const inverted = Object.create(null) as Partial<Record<V, K>>
  for (const [key, values] of Object.entries<readonly V[]>(groups)) {
    if (!isKey(key)) {
      continue
    }
    for (const value of values) {
      const existing = inverted[value]
      if (existing !== undefined) {
        throw new Error(`"${String(value)}" is listed under both "${existing}" and "${key}"`)
      }
      inverted[value] = key
    }
  }
  return inverted
}

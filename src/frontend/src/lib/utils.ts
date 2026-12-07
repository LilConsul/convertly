export { cn } from 'cn'

export function unique<T extends readonly unknown[]>(array: T): T[number][] {
  return [...new Set(array)]
}

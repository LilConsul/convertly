import { vi } from 'vitest'

/**
 * Stands in for `EventSource`, which jsdom lacks; `setup.ts` installs it for every test.
 * `instances` lists the streams opened since, `open` connects one, `emit` delivers a server event
 * and `fail` closes the stream for good, as a browser does after an error response.
 */
export class FakeEventSource extends EventTarget {
  static readonly CONNECTING = 0
  static readonly OPEN = 1
  static readonly CLOSED = 2
  static instances: FakeEventSource[] = []
  readonly url: string
  readyState: number = FakeEventSource.CONNECTING
  close = vi.fn()

  constructor(url: string | URL) {
    super()
    this.url = String(url)
    FakeEventSource.instances.push(this)
  }

  emit(type: string, data: unknown) {
    this.dispatchEvent(new MessageEvent(type, { data: JSON.stringify(data) }))
  }

  open() {
    this.readyState = FakeEventSource.OPEN
    this.dispatchEvent(new Event('open'))
  }

  fail() {
    this.readyState = FakeEventSource.CLOSED
    this.dispatchEvent(new Event('error'))
  }
}

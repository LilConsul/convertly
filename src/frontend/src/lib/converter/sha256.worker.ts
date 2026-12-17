import type { HashMessage } from './hashFile'
import { sha256Hex } from './sha256'

const post = (message: HashMessage) => self.postMessage(message)

self.onmessage = ({ data }: MessageEvent<File>) => {
  sha256Hex(data, (percent) => post({ type: 'progress', percent }))
    .then((hex) => post({ type: 'done', hex }))
    .catch(() => post({ type: 'error', message: 'Could not read the file.' }))
}

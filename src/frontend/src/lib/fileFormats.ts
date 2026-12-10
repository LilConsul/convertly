import { invertGroups } from '@/lib/utils'

/** Canonical format names, as registered in `src/backend/core/convertly_core/formats/`. */
const FileFormat = {
  Png: 'png',
  Jpg: 'jpg',
  Gif: 'gif',
  Bmp: 'bmp',
  Tiff: 'tiff',
  Webp: 'webp',
  Pdf: 'pdf',
  Docx: 'docx',
  Xlsx: 'xlsx',
  Odt: 'odt',
  Csv: 'csv',
  Json: 'json',
  Md: 'md',
  Html: 'html',
  Txt: 'txt',
  Mp4: 'mp4',
  Webm: 'webm',
  Mkv: 'mkv',
  Mp3: 'mp3',
  Wav: 'wav',
  Ogg: 'ogg',
  Flac: 'flac',
} as const

export type FileFormat = (typeof FileFormat)[keyof typeof FileFormat]

/**
 * Mirrors the `extensions` of every format in `src/backend/core/convertly_core/formats/`; keep the
 * two in step. The server detects the format again on upload, and its answer wins.
 */
const EXTENSION_TO_FORMAT = new Map(
  Object.entries(
    invertGroups<FileFormat, string>({
      [FileFormat.Png]: ['png'],
      [FileFormat.Jpg]: ['jpg', 'jpeg', 'jpe'],
      [FileFormat.Gif]: ['gif'],
      [FileFormat.Bmp]: ['bmp'],
      [FileFormat.Tiff]: ['tiff', 'tif'],
      [FileFormat.Webp]: ['webp'],
      [FileFormat.Pdf]: ['pdf'],
      [FileFormat.Docx]: ['docx'],
      [FileFormat.Xlsx]: ['xlsx'],
      [FileFormat.Odt]: ['odt'],
      [FileFormat.Csv]: ['csv'],
      [FileFormat.Json]: ['json'],
      [FileFormat.Md]: ['md', 'markdown'],
      [FileFormat.Html]: ['html', 'htm'],
      [FileFormat.Txt]: ['txt'],
      [FileFormat.Mp4]: ['mp4'],
      [FileFormat.Webm]: ['webm'],
      [FileFormat.Mkv]: ['mkv'],
      [FileFormat.Mp3]: ['mp3'],
      [FileFormat.Wav]: ['wav'],
      [FileFormat.Ogg]: ['ogg'],
      [FileFormat.Flac]: ['flac'],
    } as const satisfies Record<FileFormat, readonly string[]>),
  ),
)

/** Format named by the last extension, in any letter case; `undefined` if none matches. */
export function fileFormatOf(fileName: string): FileFormat | undefined {
  const dot = fileName.lastIndexOf('.')
  if (dot <= 0) {
    return undefined
  }
  const extension = fileName.slice(dot + 1).toLowerCase()
  return EXTENSION_TO_FORMAT.get(extension)
}

const FILE_FORMATS: ReadonlySet<string> = new Set(Object.values(FileFormat))

/** Whether `value` is a format the frontend knows; the API may name formats added later. */
export function isFileFormat(value: string): value is FileFormat {
  return FILE_FORMATS.has(value)
}

/** Display name, e.g. JPEG for `jpg`; send the format itself to the API, not this. */
export function labelOfFileFormat(format: FileFormat): string {
  switch (format) {
    case FileFormat.Png:
      return 'PNG'
    case FileFormat.Jpg:
      return 'JPEG'
    case FileFormat.Gif:
      return 'GIF'
    case FileFormat.Bmp:
      return 'BMP'
    case FileFormat.Tiff:
      return 'TIFF'
    case FileFormat.Webp:
      return 'WebP'
    case FileFormat.Pdf:
      return 'PDF'
    case FileFormat.Docx:
      return 'DOCX'
    case FileFormat.Xlsx:
      return 'XLSX'
    case FileFormat.Odt:
      return 'ODT'
    case FileFormat.Csv:
      return 'CSV'
    case FileFormat.Json:
      return 'JSON'
    case FileFormat.Md:
      return 'Markdown'
    case FileFormat.Html:
      return 'HTML'
    case FileFormat.Txt:
      return 'TXT'
    case FileFormat.Mp4:
      return 'MP4'
    case FileFormat.Webm:
      return 'WebM'
    case FileFormat.Mkv:
      return 'MKV'
    case FileFormat.Mp3:
      return 'MP3'
    case FileFormat.Wav:
      return 'WAV'
    case FileFormat.Ogg:
      return 'Ogg'
    case FileFormat.Flac:
      return 'FLAC'
  }
}

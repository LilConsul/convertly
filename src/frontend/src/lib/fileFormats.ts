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
 * Last extension, lower-cased and with the dot like the API's (`.jpeg`); `''` when there is none,
 * including a leading-dot name such as `.env`.
 */
export function extensionOf(fileName: string): string {
  const dot = fileName.lastIndexOf('.')
  return dot <= 0 ? '' : fileName.slice(dot).toLowerCase()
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

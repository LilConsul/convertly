import type { LucideIcon } from 'lucide-react'
import {
  FileArchiveIcon,
  FileAudioIcon,
  FileCodeIcon,
  FileSpreadsheetIcon,
  FileTextIcon,
  FileVideoIcon,
  ImageIcon,
  PresentationIcon,
} from 'lucide-react'

const FileType = {
  Image: 'image',
  Audio: 'audio',
  Video: 'video',
  Pdf: 'pdf',
  Text: 'text',
  Spreadsheet: 'spreadsheet',
  Document: 'document',
  Presentation: 'presentation',
  Code: 'code',
  Archive: 'archive',
} as const

type FileType = (typeof FileType)[keyof typeof FileType]

const FILE_TYPES_TO_MIME_TYPES = {
  [FileType.Image]: ['image/*'],
  [FileType.Audio]: ['audio/*'],
  [FileType.Video]: ['video/*'],
  [FileType.Pdf]: ['application/pdf'],
  [FileType.Text]: ['text/plain', 'text/markdown'],
  [FileType.Spreadsheet]: [
    'text/csv',
    'application/vnd.ms-excel',
    'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
  ],
  [FileType.Document]: [
    'application/msword',
    'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
  ],
  [FileType.Presentation]: [
    'application/vnd.ms-powerpoint',
    'application/vnd.openxmlformats-officedocument.presentationml.presentation',
  ],
  [FileType.Code]: [
    'text/html',
    'text/css',
    'text/javascript',
    'application/json',
    'application/xml',
    'application/javascript',
    'application/x-typescript',
  ],
  [FileType.Archive]: [
    'application/zip',
    'application/x-7z-compressed',
    'application/x-rar-compressed',
    'application/x-tar',
    'application/gzip',
  ],
} as const satisfies Record<FileType, readonly string[]>

function isFileType(file: File, type: FileType): boolean {
  return FILE_TYPES_TO_MIME_TYPES[type].some((pattern) =>
    pattern.endsWith('/*') ? file.type.startsWith(pattern.slice(0, -1)) : file.type === pattern,
  )
}

function getFileType(file: File): FileType | undefined {
  return Object.values(FileType).find((type) => isFileType(file, type))
}

/** Category icon matched from `file.type` (MIME type); `undefined` for an unrecognised type. */
export function fileTypeIcon(file: File): LucideIcon | undefined {
  switch (getFileType(file)) {
    case FileType.Image:
      return ImageIcon
    case FileType.Audio:
      return FileAudioIcon
    case FileType.Video:
      return FileVideoIcon
    case FileType.Pdf:
      return FileTextIcon
    case FileType.Text:
      return FileTextIcon
    case FileType.Spreadsheet:
      return FileSpreadsheetIcon
    case FileType.Document:
      return FileTextIcon
    case FileType.Presentation:
      return PresentationIcon
    case FileType.Code:
      return FileCodeIcon
    case FileType.Archive:
      return FileArchiveIcon
    case undefined:
      return undefined
  }
}

/** Category label matched from `file.type` (MIME type); `undefined` for an unrecognised type. */
export function fileTypeLabel(file: File): string | undefined {
  switch (getFileType(file)) {
    case FileType.Image:
      return 'Image'
    case FileType.Audio:
      return 'Audio'
    case FileType.Video:
      return 'Video'
    case FileType.Pdf:
      return 'PDF'
    case FileType.Text:
      return 'Text'
    case FileType.Spreadsheet:
      return 'Spreadsheet'
    case FileType.Document:
      return 'Document'
    case FileType.Presentation:
      return 'Presentation'
    case FileType.Code:
      return 'Code'
    case FileType.Archive:
      return 'Archive'
    case undefined:
      return undefined
  }
}

import {
  FileUpload,
  FileUploadDropzone,
  FileUploadErrors,
  FileUploadPreviewItem,
} from '@/components/FileUpload'
import { useAppContext } from '@/lib/api/AppContext'
import { type FileFormat, labelOfFileFormat } from '@/lib/fileFormats'

const getEmptyFileMessage = (file: File) => `${file.name} is empty. Choose a file with content.`

type InputFilePanelProps = {
  file: File | null
  source: FileFormat | undefined
  onFileChange: (file: File | null) => void
}

/**
 * Chooses the one input file, checked against the upload limit from `/api/v1/limits`. The
 * dropzone is disabled until the limit loads; if it fails to, any size is accepted and the server
 * enforces its own limit.
 */
export function InputFilePanel({ file, source, onFileChange }: InputFilePanelProps) {
  const { data: limits, isPending } = useAppContext().limits

  return (
    <FileUpload
      disabled={isPending}
      minSize={1}
      maxSize={limits?.max_upload_size ?? Number.POSITIVE_INFINITY}
      onUpload={onFileChange}
      // A rejected pick replaces the current file, so its error never sits beside a ready file.
      onValidationError={() => onFileChange(null)}
      getFileTooSmallMessage={getEmptyFileMessage}
    >
      {file ? (
        <>
          <FileUploadPreviewItem file={file} onRemove={() => onFileChange(null)} />
          <p className="text-muted-foreground text-sm">
            {source === undefined
              ? 'Type will be detected after upload'
              : `Looks like ${labelOfFileFormat(source)} (estimated)`}
          </p>
        </>
      ) : (
        <FileUploadDropzone
          buttonLabel="Choose file"
          aria-label="Choose file, or drag and drop one here"
        />
      )}
      <FileUploadErrors />
    </FileUpload>
  )
}

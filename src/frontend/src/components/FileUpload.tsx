import { AlertCircleIcon, CloudUpload, FileTypeIcon, XIcon } from 'lucide-react'
import { createContext, useCallback, useContext, useMemo, useState } from 'react'
import type {
  Accept,
  DropzoneOptions,
  DropzoneState,
  FileError,
  FileRejection,
} from 'react-dropzone'
import { ErrorCode, useDropzone } from 'react-dropzone'
import { Button, buttonVariants } from '@/components/ui/button'
import {
  Empty,
  EmptyContent,
  EmptyDescription,
  EmptyHeader,
  EmptyMedia,
  EmptyTitle,
} from '@/components/ui/empty'
import {
  Item,
  ItemActions,
  ItemContent,
  ItemDescription,
  ItemFooter,
  ItemGroup,
  ItemMedia,
  ItemTitle,
} from '@/components/ui/item'
import { Progress } from '@/components/ui/progress'
import { useImagePreviewUrl } from '@/hooks/useImagePreviewUrl'
import { fileTypeIcon, fileTypeLabel } from '@/lib/fileTypes'
import { formatBytes, formatOr } from '@/lib/format'
import { cn, unique } from '@/lib/utils'

type FileUploadContextValue = Pick<
  DropzoneState,
  'isDragActive' | 'isDragReject' | 'isFocused' | 'getRootProps' | 'open'
> & {
  accept: Accept | undefined
  errors: string[]
  clearErrors: () => void
  disabled: boolean
  minSize: number
  maxSize: number
}

const FileUploadContext = createContext<FileUploadContextValue | null>(null)

/** Dropzone state and errors of the enclosing `FileUpload`; throws outside one. */
export function useFileUpload() {
  const context = useContext(FileUploadContext)
  if (!context) {
    throw new Error('useFileUpload must be used within <FileUpload>')
  }
  return context
}

type FileUploadProps = React.ComponentProps<'div'> &
  Pick<DropzoneOptions, 'minSize' | 'maxSize' | 'maxFiles' | 'validator' | 'disabled'> & {
    accept?: Accept
    onValidationError?: (fileRejections: FileRejection[]) => void
    getTooManyFilesMessage?: (limit: number) => string
    getFileTooLargeMessage?: (file: File, maxSize: number) => string
    getFileTooSmallMessage?: (file: File, minSize: number) => string
    getInvalidTypeMessage?: (file: File) => string
  } & (
    | { onUpload: (file: File) => void; multiple?: false }
    | { onUpload: (files: File[]) => void; multiple: true }
  )

const defaultGetTooManyFilesMessage = (limit: number) =>
  limit === 1
    ? 'Only one file can be added. Drop one file at a time.'
    : `Up to ${limit} files can be added at once.`

const defaultGetFileTooLargeMessage = (file: File, maxSize: number) =>
  `${file.name} is ${formatBytes(file.size, { roundingMode: 'ceil' })}, over the ${formatBytes(maxSize)} limit. Choose a smaller file.`

const defaultGetFileTooSmallMessage = (file: File, minSize: number) =>
  `${file.name} is ${formatBytes(file.size)}, under the ${formatBytes(minSize)} minimum. Choose a larger file.`

const defaultGetInvalidTypeMessage = (file: File) =>
  `${file.name} is not a supported file type. Choose a different file.`

const defaultGetSizeLimitLabel = (maxSize: number) => `up to ${formatBytes(maxSize)}`

const defaultGetRemoveLabel = (name: string) => `Remove ${name}`

/**
 * File picker built from parts that share state through this root. It only selects files:
 * uploading them and reporting progress through `status` is up to the caller.
 *
 * - `FileUpload` checks every picked or dropped file against `accept`, `minSize`, `maxSize`,
 *   `maxFiles` and `validator`, then calls `onUpload` with the accepted ones: one `File`, or
 *   `File[]` when `multiple`. A pick with more files than the limit is rejected as a whole.
 * - `FileUploadDropzone` is the click, keyboard and drag-and-drop target.
 * - `FileUploadPreviewItem` shows one file, with an optional `status`, `progress` bar, remove
 *   button and `children` row. `getDescription` rewrites the line under the name, and `name`
 *   replaces `file` when only a name is known. Lay out several in `FileUploadPreviewContainer`.
 * - `FileUploadErrors` lists why files were rejected. Each pick replaces the list, and removing a
 *   file clears it. The `get*Message` props reword the messages.
 * - `useFileUpload()` gives custom parts the same state, e.g. `open()` for a "Replace" button,
 *   which still works after the dropzone has unmounted.
 *
 * Every part except `FileUploadPreviewContainer` throws outside a `FileUpload`.
 *
 * @example One file
 * <FileUpload maxSize={maxUploadSize} onUpload={setFile}>
 *   {file ? (
 *     <FileUploadPreviewItem file={file} onRemove={() => setFile(null)} />
 *   ) : (
 *     <FileUploadDropzone />
 *   )}
 *   <FileUploadErrors />
 * </FileUpload>
 *
 * @example Several files
 * <FileUpload multiple maxFiles={5} maxSize={maxUploadSize} onUpload={setFiles}>
 *   <FileUploadDropzone />
 *   <FileUploadPreviewContainer>
 *     {files.map((file) => (
 *       <FileUploadPreviewItem
 *         key={file.name}
 *         file={file}
 *         status={statusOf(file)}
 *         onRemove={() => setFiles(files.filter((f) => f !== file))}
 *       />
 *     ))}
 *   </FileUploadPreviewContainer>
 *   <FileUploadErrors />
 * </FileUpload>
 */
export function FileUpload(props: FileUploadProps) {
  const {
    accept,
    minSize = 0,
    maxSize = Number.POSITIVE_INFINITY,
    maxFiles = 0,
    validator,
    multiple,
    onUpload,
    onValidationError,
    getTooManyFilesMessage = defaultGetTooManyFilesMessage,
    getFileTooLargeMessage = defaultGetFileTooLargeMessage,
    getFileTooSmallMessage = defaultGetFileTooSmallMessage,
    getInvalidTypeMessage = defaultGetInvalidTypeMessage,
    disabled = false,
    className,
    children,
    ...rest
  } = props
  const [errors, setErrors] = useState<string[]>([])

  const limit = multiple ? (maxFiles >= 1 ? maxFiles : Number.POSITIVE_INFINITY) : 1

  const getRejectionMessage = useCallback(
    (error: FileError, file: File) => {
      switch (error.code) {
        case ErrorCode.FileTooLarge:
          return getFileTooLargeMessage(file, maxSize)
        case ErrorCode.FileTooSmall:
          return getFileTooSmallMessage(file, minSize)
        case ErrorCode.FileInvalidType:
          return getInvalidTypeMessage(file)
        default:
          return error.message
      }
    },
    [minSize, maxSize, getFileTooLargeMessage, getFileTooSmallMessage, getInvalidTypeMessage],
  )

  const onDrop = useCallback(
    (acceptedFiles: File[], fileRejections: FileRejection[]) => {
      if (fileRejections.length > 0) {
        onValidationError?.(fileRejections)
      }

      // react-dropzone keeps the first maxFiles of an oversized drop; reject all of it instead.
      if (acceptedFiles.length + fileRejections.length > limit) {
        setErrors([getTooManyFilesMessage(limit)])
        return
      }

      const messages = fileRejections.flatMap((rejection) =>
        rejection.errors.map((error) => getRejectionMessage(error, rejection.file)),
      )
      setErrors(unique(messages))
      const [file] = acceptedFiles
      if (!file) {
        return
      }
      if (multiple) {
        onUpload(acceptedFiles)
      } else {
        onUpload(file)
      }
    },
    [multiple, limit, onUpload, onValidationError, getTooManyFilesMessage, getRejectionMessage],
  )

  const onError = useCallback((error: Error) => {
    setErrors((previous) => unique([...previous, error.message]))
  }, [])

  const clearErrors = useCallback(() => setErrors([]), [])

  const { isDragActive, isDragReject, isFocused, getRootProps, getInputProps, open } = useDropzone({
    noDragEventsBubbling: true,
    ...(accept ? { accept } : {}),
    ...(validator ? { validator } : {}),
    minSize,
    maxSize,
    maxFiles,
    multiple: Boolean(multiple),
    onDrop,
    onError,
    disabled,
  })

  const context = useMemo(
    () => ({
      isDragActive,
      isDragReject,
      isFocused,
      getRootProps,
      open,
      accept,
      errors,
      clearErrors,
      disabled,
      minSize,
      maxSize,
    }),
    [
      isDragActive,
      isDragReject,
      isFocused,
      getRootProps,
      open,
      accept,
      errors,
      clearErrors,
      disabled,
      minSize,
      maxSize,
    ],
  )

  return (
    <FileUploadContext.Provider value={context}>
      <div className={cn('flex flex-col gap-2', className)} {...rest}>
        <input {...getInputProps()} />
        {children}
      </div>
    </FileUploadContext.Provider>
  )
}

type FileUploadDropzoneProps = React.ComponentProps<'div'> & {
  title?: string
  buttonLabel?: string
  getSizeLimitLabel?: (maxSize: number) => string
}

export function FileUploadDropzone({
  className,
  'aria-invalid': ariaInvalid,
  'aria-label': ariaLabel = 'Choose a file, or drag and drop one here',
  title = 'Drag and drop',
  buttonLabel = 'Click to choose',
  getSizeLimitLabel = defaultGetSizeLimitLabel,
  ...props
}: FileUploadDropzoneProps) {
  const { isDragActive, isDragReject, isFocused, getRootProps, accept, disabled, maxSize } =
    useFileUpload()
  const invalid = isDragReject || Boolean(ariaInvalid)
  const extensions = Object.values(accept ?? {})
    .flat()
    .map((extension) => extension.replace(/^\./, '').toUpperCase())
  const description = [
    extensions.length > 0 ? formatOr(extensions) : null,
    Number.isFinite(maxSize) ? getSizeLimitLabel(maxSize) : null,
  ]
    .filter(Boolean)
    .join(', ')

  return (
    <Empty
      {...getRootProps({
        role: 'button',
        'aria-label': ariaLabel,
        ...props,
      })}
      aria-disabled={disabled}
      aria-invalid={ariaInvalid}
      className={cn(
        'hover:bg-accent dark:hover:bg-accent/50 border-muted-foreground/40 hover:border-muted-foreground/60 cursor-pointer border-2 transition-all outline-none',
        isFocused && 'border-ring ring-ring/50 ring-3',
        disabled && 'pointer-events-none cursor-not-allowed opacity-50',
        isDragActive && 'border-brand bg-brand/5',
        invalid &&
          'border-destructive text-destructive ring-destructive/20 dark:ring-destructive/40',
        className,
      )}
    >
      <EmptyHeader>
        <EmptyMedia variant="icon" className={cn(invalid && 'text-destructive')}>
          <CloudUpload />
        </EmptyMedia>
        <EmptyTitle>{title}</EmptyTitle>
      </EmptyHeader>
      <EmptyContent>
        <span className={buttonVariants({ variant: 'outline', size: 'sm' })}>{buttonLabel}</span>
        {description ? <EmptyDescription>{description}</EmptyDescription> : null}
      </EmptyContent>
    </Empty>
  )
}

export function FileUploadPreviewContainer({
  className,
  ...props
}: React.ComponentProps<typeof ItemGroup>) {
  return <ItemGroup className={cn('gap-2', className)} {...props} />
}

type PreviewItemDescription = { type?: string | undefined; size?: string | undefined }

const defaultGetDescription = ({ type, size }: PreviewItemDescription) =>
  [type, size].filter(Boolean).join(' • ')

type FileUploadPreviewItemProps = Omit<React.ComponentProps<typeof Item>, 'children'> & {
  status?: 'uploading' | 'success' | 'error' | undefined
  /** 0-100, shaded across the card from the left; `null` is indeterminate (nothing drawn), leaving it out shows none. */
  progress?: number | null | undefined
  progressLabel?: string
  onRemove?: () => void
  actions?: React.ReactNode
  /** A full-width row under the item. */
  children?: React.ReactNode
  errorLabel?: string | undefined
  /** Builds the line under the name from what the item derives from its file. */
  getDescription?: (info: PreviewItemDescription) => string
  getRemoveLabel?: (name: string) => string
} & ({ file: File; name?: never } | { file?: never; name: string })

function PreviewItemMedia({
  file,
  status,
}: {
  file: File | undefined
  status: FileUploadPreviewItemProps['status']
}) {
  const previewUrl = useImagePreviewUrl(status === 'error' ? null : (file ?? null))
  const TypeIcon = (file && fileTypeIcon(file)) ?? FileTypeIcon

  return (
    <ItemMedia variant={previewUrl ? 'image' : 'icon'}>
      {status === 'error' ? (
        <AlertCircleIcon className="text-destructive" />
      ) : previewUrl ? (
        <img src={previewUrl} alt="" />
      ) : (
        <TypeIcon />
      )}
    </ItemMedia>
  )
}

export function FileUploadPreviewItem({
  file,
  name,
  status,
  progress,
  progressLabel,
  onRemove,
  actions,
  children,
  errorLabel = 'Upload failed',
  getDescription = defaultGetDescription,
  getRemoveLabel = defaultGetRemoveLabel,
  className,
  ...props
}: FileUploadPreviewItemProps) {
  const { clearErrors } = useFileUpload()
  const title = file?.name ?? name ?? ''

  return (
    <Item
      className={cn(
        'relative isolate overflow-hidden',
        status === 'uploading' && 'animate-pulse',
        status === 'error' && 'border-destructive',
        className,
      )}
      variant="outline"
      size="sm"
      {...props}
    >
      {progress === undefined ? null : (
        <Progress
          value={progress}
          aria-label={progressLabel ?? `${title} progress`}
          className={cn(
            'pointer-events-none absolute inset-0 -z-10',
            '[&_[data-slot=progress-track]]:h-full [&_[data-slot=progress-track]]:rounded-none [&_[data-slot=progress-track]]:bg-transparent',
            '[&_[data-slot=progress-indicator]]:bg-primary/10',
            progress === null && '[&_[data-slot=progress-indicator]]:hidden',
          )}
        />
      )}

      <PreviewItemMedia file={file} status={status} />

      <ItemContent className="min-w-0">
        <ItemTitle className="line-clamp-none w-full wrap-anywhere">{title}</ItemTitle>
        <ItemDescription>
          {getDescription({
            type: file && fileTypeLabel(file),
            size: file && formatBytes(file.size),
          })}
          {status === 'error' ? <span className="text-destructive"> • {errorLabel}</span> : null}
        </ItemDescription>
      </ItemContent>

      {onRemove || actions ? (
        <ItemActions>
          {actions}
          {onRemove ? (
            <Button
              size="icon"
              variant="ghost"
              className="pointer-coarse:size-11"
              onClick={() => {
                clearErrors()
                onRemove()
              }}
              aria-label={getRemoveLabel(title)}
            >
              <XIcon />
            </Button>
          ) : null}
        </ItemActions>
      ) : null}

      {children ? <ItemFooter className="flex-col items-stretch">{children}</ItemFooter> : null}
    </Item>
  )
}

export function FileUploadErrors({ className, ...props }: React.ComponentProps<'div'>) {
  const { errors } = useFileUpload()

  return (
    <div
      role="alert"
      className={cn('text-destructive flex flex-col gap-1 text-sm', className)}
      {...props}
    >
      {errors.map((message) => (
        <span key={message}>{message}</span>
      ))}
    </div>
  )
}

import { brandButtonVariants } from '@/components/BrandButton'
import {
  FileUpload,
  FileUploadDropOverlay,
  FileUploadDropzone,
  FileUploadErrors,
  FileUploadPreviewContainer,
  useFileUpload,
} from '@/components/FileUpload'
import { QueueLoad } from '@/components/QueueLoad'
import { ServiceWarning } from '@/components/ServiceWarning'
import { SessionUsage } from '@/components/SessionUsage'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { WorkspaceRow } from '@/components/WorkspaceRow'
import { useWorkspace, WorkspaceProvider } from '@/hooks/useWorkspace'
import { useAppContext } from '@/lib/api/AppContext'
import { formatBytes } from '@/lib/format'
import { cn } from '@/lib/utils'

const getEmptyFileMessage = (file: File) => `${file.name} is empty. Choose a file with content.`

const getSizeLimitLabel = (maxSize: number) => `Up to ${formatBytes(maxSize)} each`

function AddMoreButton() {
  const { open, disabled } = useFileUpload()
  return (
    <Button
      type="button"
      variant="ghost"
      className="text-muted-foreground border-border m-4 h-auto border border-dashed py-3 whitespace-normal pointer-coarse:min-h-11"
      disabled={disabled}
      onClick={open}
    >
      <span>
        Drop more files anywhere or <span className="text-foreground underline">browse</span>
      </span>
    </Button>
  )
}

function Workspace() {
  const { health, limits } = useAppContext()
  const { items, convertible, add, convert } = useWorkspace()
  const empty = items.length === 0

  return (
    <section className="flex flex-col gap-6">
      <div className="flex flex-col gap-3 empty:hidden">
        {health.isError ? (
          <p className="text-muted-foreground">The converter can’t be reached right now.</p>
        ) : null}
        <ServiceWarning />
        <QueueLoad />
        <SessionUsage />
      </div>

      <Card className="gap-0 py-0 shadow-sm">
        <FileUpload
          multiple
          disabled={limits.isPending || health.isError}
          minSize={1}
          maxSize={limits.data?.max_upload_size ?? Number.POSITIVE_INFINITY}
          onUpload={add}
          getFileTooSmallMessage={getEmptyFileMessage}
          className="gap-0"
        >
          {empty ? (
            <div className="flex flex-col gap-3 p-4">
              <FileUploadDropzone
                title="Drop files here"
                buttonLabel="Choose files"
                aria-label="Choose files, or drag and drop them here"
                getSizeLimitLabel={getSizeLimitLabel}
              />
              <p className="text-muted-foreground text-center text-sm">
                Once a file is added, pick the formats to convert it to.
              </p>
            </div>
          ) : (
            <>
              <FileUploadPreviewContainer className="gap-0">
                {items.map((item) => (
                  <WorkspaceRow key={item.key} item={item} />
                ))}
              </FileUploadPreviewContainer>
              <AddMoreButton />
            </>
          )}
          <FileUploadDropOverlay />
          <FileUploadErrors className="px-4 not-empty:pb-4" />
        </FileUpload>
      </Card>

      {empty ? null : (
        <div className="flex justify-end">
          <Button
            className={cn(brandButtonVariants(), 'max-sm:w-full pointer-coarse:min-h-11')}
            disabled={convertible === 0 || health.isError}
            onClick={convert}
          >
            {convertible === 0
              ? 'Convert'
              : `Convert ${convertible} ${convertible === 1 ? 'format' : 'formats'}`}
          </Button>
        </div>
      )}
    </section>
  )
}

export function ConverterWorkspace() {
  return (
    <WorkspaceProvider>
      <Workspace />
    </WorkspaceProvider>
  )
}

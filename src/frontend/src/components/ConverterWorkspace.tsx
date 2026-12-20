import { Plus } from 'lucide-react'
import {
  FileUpload,
  FileUploadDropzone,
  FileUploadErrors,
  FileUploadPreviewContainer,
  useFileUpload,
} from '@/components/FileUpload'
import { QueueLoad } from '@/components/QueueLoad'
import { ServiceWarning } from '@/components/ServiceWarning'
import { SessionUsage } from '@/components/SessionUsage'
import { Button } from '@/components/ui/button'
import { WorkspaceRow } from '@/components/WorkspaceRow'
import { useWorkspace, WorkspaceProvider } from '@/hooks/useWorkspace'
import { useAppContext } from '@/lib/api/AppContext'

const getEmptyFileMessage = (file: File) => `${file.name} is empty. Choose a file with content.`

function AddMoreButton() {
  const { open, disabled } = useFileUpload()
  return (
    <Button type="button" variant="outline" disabled={disabled} onClick={open}>
      <Plus />
      Add more files
    </Button>
  )
}

function Workspace() {
  const { health, limits } = useAppContext()
  const { items, convertible, add, convert } = useWorkspace()
  const empty = items.length === 0

  return (
    <section className="flex flex-col gap-6">
      <div className="flex flex-col gap-3">
        <h2 className="font-serif text-3xl tracking-tight">Convert a file</h2>
        {health.isError ? (
          <p className="text-muted-foreground">The converter can’t be reached right now.</p>
        ) : null}
        <ServiceWarning />
        <QueueLoad />
        <SessionUsage />
      </div>

      <FileUpload
        multiple
        disabled={limits.isPending || health.isError}
        minSize={1}
        maxSize={limits.data?.max_upload_size ?? Number.POSITIVE_INFINITY}
        onUpload={add}
        getFileTooSmallMessage={getEmptyFileMessage}
      >
        {empty ? (
          <FileUploadDropzone
            buttonLabel="Choose files"
            aria-label="Choose files, or drag and drop them here"
          />
        ) : (
          <>
            <FileUploadPreviewContainer>
              {items.map((item) => (
                <WorkspaceRow key={item.key} item={item} />
              ))}
            </FileUploadPreviewContainer>
            <AddMoreButton />
          </>
        )}
        <FileUploadErrors />
      </FileUpload>

      {empty ? null : (
        <div className="flex justify-end">
          <Button
            className="max-sm:w-full pointer-coarse:min-h-11"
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

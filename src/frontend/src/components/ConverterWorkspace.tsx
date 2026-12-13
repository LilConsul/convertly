import { useId, useMemo, useState } from 'react'
import { InputFilePanel } from '@/components/InputFilePanel'
import { OutputFormatPicker } from '@/components/OutputFormatPicker'
import { Button } from '@/components/ui/button'
import { useAppContext } from '@/lib/api/AppContext'
import { extensionOf } from '@/lib/fileFormats'
import { invertGroups, unique } from '@/lib/utils'

export function ConverterWorkspace() {
  const [file, setFile] = useState<File | null>(null)
  const [target, setTarget] = useState<string | null>(null)
  const { health, formats } = useAppContext()
  // A shared extension names no single format, so it is left out rather than crashing the page.
  const formatByExtension = useMemo(
    () =>
      new Map(
        Object.entries(
          invertGroups(
            Object.fromEntries(
              (formats.data?.formats ?? []).map((row) => [row.format, row.extensions]),
            ),
            { onDuplicate: 'omit' },
          ),
        ),
      ),
    [formats.data],
  )
  const source = file === null ? undefined : formatByExtension.get(extensionOf(file.name))
  // Only targets a live worker can run now; the rest would fail on submit.
  const targetsBySource = useMemo(
    () =>
      Object.fromEntries(
        (formats.data?.formats ?? []).map((row) => [
          row.format,
          row.targets.filter((t) => t.available).map((t) => t.format),
        ]),
      ),
    [formats.data],
  )
  const allTargets = useMemo(() => unique(Object.values(targetsBySource).flat()), [targetsBySource])
  const targets = (source && targetsBySource[source]) ?? []
  // With no known pairs for the file, dimming every card would look like a dead end.
  const options = allTargets
    .filter((name) => name !== source)
    .map((id) => ({ id, disabled: targets.length > 0 && !targets.includes(id) }))
  const inputHeadingId = useId()
  const outputHeadingId = useId()

  return (
    <section className="flex flex-col gap-6">
      <div className="flex flex-col gap-3">
        <h2 className="font-serif text-3xl tracking-tight">Convert a file</h2>
        {health.isError ? (
          <p className="text-muted-foreground">The converter can’t be reached right now.</p>
        ) : null}
      </div>

      <form
        className="flex flex-col gap-6"
        onSubmit={(event) => {
          event.preventDefault()
          // TODO(#62): upload the file and start the conversion.
        }}
      >
        <div className="grid gap-6 lg:grid-cols-2">
          <section aria-labelledby={inputHeadingId} className="flex min-w-0 flex-col gap-3">
            <h3 id={inputHeadingId} className="text-lg font-medium">
              Input file
            </h3>
            <InputFilePanel
              file={file}
              source={source}
              onFileChange={(next) => {
                setFile(next)
                setTarget(null)
              }}
            />
          </section>

          <section aria-labelledby={outputHeadingId} className="flex min-w-0 flex-col gap-3">
            <h3 id={outputHeadingId} className="text-lg font-medium">
              Output format
            </h3>
            <OutputFormatPicker
              source={source}
              options={options}
              hasFile={file !== null}
              value={target}
              onValueChange={setTarget}
            />
          </section>
        </div>

        <div className="border-border flex justify-end border-t pt-6">
          <Button
            type="submit"
            className="pointer-coarse:min-h-11"
            disabled={file === null || target === null || health.isError}
          >
            Convert file
          </Button>
        </div>
      </form>
    </section>
  )
}

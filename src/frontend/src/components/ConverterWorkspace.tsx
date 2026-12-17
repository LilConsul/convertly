import { useId, useMemo, useState } from 'react'
import { InputFilePanel } from '@/components/InputFilePanel'
import { OutputFormatPicker } from '@/components/OutputFormatPicker'
import { Button } from '@/components/ui/button'
import { useAppContext } from '@/lib/api/AppContext'
import type { components } from '@/lib/api/schema'
import { extensionOf } from '@/lib/fileFormats'

type FormatRow = components['schemas']['FormatRow']

export function ConverterWorkspace() {
  const [file, setFile] = useState<File | null>(null)
  const [target, setTarget] = useState<string | null>(null)
  const { health, formats } = useAppContext()
  // An extension two formats share names neither, so it maps to null and matches nothing.
  const rowByExtension = useMemo(() => {
    const rows = new Map<string, FormatRow | null>()
    for (const row of formats.data?.formats ?? []) {
      for (const extension of row.extensions) {
        rows.set(extension, rows.has(extension) ? null : row)
      }
    }
    return rows
  }, [formats.data])
  const source =
    file === null ? undefined : (rowByExtension.get(extensionOf(file.name)) ?? undefined)
  // Only targets a live worker can run now; the rest would fail on submit.
  const options = (source?.targets ?? [])
    .filter((t) => t.available && t.format !== source?.format)
    .map((t) => ({ id: t.format, label: t.label }))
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

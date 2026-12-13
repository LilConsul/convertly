import { useId } from 'react'
import { Button } from '@/components/ui/button'
import {
  Field,
  FieldContent,
  FieldDescription,
  FieldLabel,
  FieldTitle,
} from '@/components/ui/field'
import { RadioGroup, RadioGroupItem } from '@/components/ui/radio-group'
import { Skeleton } from '@/components/ui/skeleton'
import { useAppContext } from '@/lib/api/AppContext'
import { isFileFormat, labelOfFileFormat } from '@/lib/fileFormats'
import { cn } from '@/lib/utils'

/** One output card; `disabled` only dims it, since the server has the final say on the pair. */
export type FormatOption = { id: string; disabled?: boolean }

/**
 * Output format cards from `options`; the app context's formats query sets only the loading,
 * error and empty states.
 */
export function OutputFormatPicker({
  source,
  options,
  hasFile,
  value,
  onValueChange,
}: {
  source: string | undefined
  options: readonly FormatOption[]
  hasFile: boolean
  value: string | null
  onValueChange: (target: string) => void
}) {
  const idPrefix = useId()
  const { isPending, isLoadingError, refetch } = useAppContext().formats

  if (!hasFile) {
    return <p className="text-muted-foreground">Output formats appear after you choose a file.</p>
  }

  if (isPending) {
    return (
      <div className="grid grid-cols-2 gap-2 sm:grid-cols-3" aria-busy="true">
        <Skeleton className="h-14" />
        <Skeleton className="h-14" />
        <Skeleton className="h-14" />
      </div>
    )
  }

  if (isLoadingError) {
    return (
      <div className="flex items-center gap-3">
        <p className="text-muted-foreground">Couldn’t load the output formats.</p>
        <Button
          variant="ghost"
          size="sm"
          className="pointer-coarse:min-h-11"
          onClick={() => void refetch()}
        >
          Retry
        </Button>
      </div>
    )
  }

  if (source === undefined) {
    return <p className="text-muted-foreground">Convertly can’t convert this type of file.</p>
  }

  if (options.length === 0) {
    return <p className="text-muted-foreground">No output formats are available right now.</p>
  }

  const sourceLabel = isFileFormat(source) ? labelOfFileFormat(source) : source

  return (
    <RadioGroup
      aria-label="Output format"
      value={value}
      onValueChange={onValueChange}
      className="grid-cols-2 sm:grid-cols-3"
    >
      {options.map((option) => {
        const id = `${idPrefix}-${option.id}`
        const note = option.disabled === true
        const label = isFileFormat(option.id) ? labelOfFileFormat(option.id) : option.id
        return (
          <FieldLabel
            key={option.id}
            htmlFor={id}
            className={cn('pointer-coarse:min-h-11', option.disabled && 'opacity-60')}
          >
            <Field orientation="horizontal">
              <FieldContent>
                <FieldTitle className="font-mono">{label}</FieldTitle>
                {note ? (
                  <FieldDescription id={`${id}-note`}>Not usual for {sourceLabel}</FieldDescription>
                ) : null}
              </FieldContent>
              <RadioGroupItem
                value={option.id}
                id={id}
                aria-describedby={note ? `${id}-note` : undefined}
              />
            </Field>
          </FieldLabel>
        )
      })}
    </RadioGroup>
  )
}

import { useId } from 'react'
import { Button } from '@/components/ui/button'
import { Field, FieldContent, FieldLabel, FieldTitle } from '@/components/ui/field'
import { RadioGroup, RadioGroupItem } from '@/components/ui/radio-group'
import { Skeleton } from '@/components/ui/skeleton'
import { useAppContext } from '@/lib/api/AppContext'
import type { components } from '@/lib/api/schema'

type FormatRow = components['schemas']['FormatRow']

/** One output card: `id` is the format sent to the API, `label` what the card shows. */
export type FormatOption = { id: string; label: string }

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
  source: Pick<FormatRow, 'format' | 'label'> | undefined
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

  return (
    <RadioGroup
      aria-label="Output format"
      value={value}
      onValueChange={onValueChange}
      className="grid-cols-2 sm:grid-cols-3"
    >
      {options.map((option) => {
        const id = `${idPrefix}-${option.id}`
        return (
          <FieldLabel key={option.id} htmlFor={id} className="pointer-coarse:min-h-11">
            <Field orientation="horizontal">
              <FieldContent>
                <FieldTitle className="font-mono">{option.label}</FieldTitle>
              </FieldContent>
              <RadioGroupItem value={option.id} id={id} />
            </Field>
          </FieldLabel>
        )
      })}
    </RadioGroup>
  )
}

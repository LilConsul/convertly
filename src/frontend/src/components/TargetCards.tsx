import { useId } from 'react'
import { Button } from '@/components/ui/button'
import { Field, FieldContent, FieldLabel, FieldTitle } from '@/components/ui/field'
import { RadioGroup, RadioGroupItem } from '@/components/ui/radio-group'
import { Skeleton } from '@/components/ui/skeleton'
import { useTargets } from '@/hooks/useTargets'
import { isFileFormat, labelOfFileFormat } from '@/lib/fileFormats'
import { cn } from '@/lib/utils'

const labelOf = (format: string) => (isFileFormat(format) ? labelOfFileFormat(format) : format)

/** The output format of one file, picked from choice cards; `locked` ignores picks. */
export function TargetCards({
  fileName,
  source,
  value,
  locked,
  onValueChange,
}: {
  fileName: string
  /** The file's format; `undefined` when Convertly does not know it. */
  source: string | undefined
  value: string | null
  locked: boolean
  onValueChange: (target: string) => void
}) {
  const { options, isPending, isLoadingError, refetch } = useTargets(source)
  const groupId = useId()

  if (isPending) {
    return (
      <div className="grid grid-cols-2 gap-2 sm:grid-cols-3" aria-busy="true">
        <Skeleton className="h-11" />
        <Skeleton className="h-11" />
        <Skeleton className="h-11" />
      </div>
    )
  }

  if (isLoadingError) {
    return (
      <div className="flex items-center gap-3">
        <p className="text-muted-foreground text-sm">Couldn’t load the output formats.</p>
        <Button variant="ghost" size="sm" className="pointer-coarse:min-h-11" onClick={refetch}>
          Retry
        </Button>
      </div>
    )
  }

  if (source === undefined) {
    return (
      <p className="text-muted-foreground text-sm">Convertly can’t convert this type of file.</p>
    )
  }

  if (options.length === 0) {
    return (
      <p className="text-muted-foreground text-sm">No output formats are available right now.</p>
    )
  }

  return (
    <RadioGroup
      aria-label={`Output format for ${fileName}`}
      className="grid-cols-2 sm:grid-cols-3"
      readOnly={locked}
      value={value}
      onValueChange={(target) => onValueChange(String(target))}
    >
      {options.map((format) => (
        <FieldLabel
          key={format}
          htmlFor={`${groupId}-${format}`}
          className={cn(locked && 'cursor-not-allowed opacity-50 has-data-checked:opacity-100')}
        >
          <Field orientation="horizontal">
            <FieldContent>
              <FieldTitle className="font-mono">{labelOf(format)}</FieldTitle>
            </FieldContent>
            <RadioGroupItem value={format} id={`${groupId}-${format}`} />
          </Field>
        </FieldLabel>
      ))}
    </RadioGroup>
  )
}

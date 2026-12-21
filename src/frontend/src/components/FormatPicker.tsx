import { Combobox as ComboboxPrimitive } from '@base-ui/react'
import { XIcon } from 'lucide-react'
import { Button } from '@/components/ui/button'
import {
  Combobox,
  ComboboxChip,
  ComboboxChips,
  ComboboxChipsInput,
  ComboboxCollection,
  ComboboxContent,
  ComboboxEmpty,
  ComboboxGroup,
  ComboboxItem,
  ComboboxLabel,
  ComboboxList,
  ComboboxValue,
  useComboboxAnchor,
} from '@/components/ui/combobox'
import { Skeleton } from '@/components/ui/skeleton'
import { useTargets } from '@/hooks/useTargets'
import { useAppContext } from '@/lib/api/AppContext'
import { groupTargets } from '@/lib/converter/popularTargets'
import type { ConversionState } from '@/lib/converter/types'
import { cn } from '@/lib/utils'

const STARTED_HINT: Record<ConversionState['status'], string> = {
  waiting: 'waiting',
  submitting: 'queued',
  queued: 'queued',
  running: 'converting',
  cancelling: 'converting',
  done: 'done',
  failed: 'failed',
  cancelled: 'cancelled',
  expired: 'expired',
}

type Group = { value: string; items: string[] }

/**
 * The output formats of one file, picked in a multi-select combobox. Started formats show as
 * picked with their state and cannot be removed; only `pending` changes.
 */
export function FormatPicker({
  fileName,
  source,
  pending,
  started,
  onPendingChange,
}: {
  fileName: string
  /** The file's format; `undefined` when Convertly does not know it. */
  source: string | undefined
  /** Formats picked and not started; started ones are never in it. */
  pending: string[]
  /** Started formats and their state. */
  started: ReadonlyMap<string, ConversionState['status']>
  onPendingChange: (targets: string[]) => void
}) {
  const { options, isPending, isLoadingError, refetch } = useTargets(source)
  const data = useAppContext().formats.data
  const anchor = useComboboxAnchor()

  if (isPending) {
    return <Skeleton className="h-8" aria-busy="true" />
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

  const category = data?.formats.find((row) => row.format === source)?.category
  const categoryLabel = data?.categories.find(({ name }) => name === category)?.label
  const { popular, other } = groupTargets(options, category, source)
  const labels = new Map(options.map(({ format, label }) => [format, label]))
  const hints = new Map(popular.map(({ format, hint }) => [format, hint]))
  const groups: Group[] = [
    {
      value: categoryLabel ? `Popular for ${categoryLabel.toLowerCase()}s` : 'Popular',
      items: popular.map(({ format }) => format),
    },
    { value: 'Other', items: other.map(({ format }) => format) },
  ].filter((group) => group.items.length > 0)
  const value = [...started.keys(), ...pending]

  return (
    <Combobox
      multiple
      autoHighlight
      items={groups}
      value={value}
      onValueChange={(next, { reason }) => {
        // Base UI clears every value on Escape while the list is closed; Escape only closes here.
        if (reason !== 'escape-key') {
          onPendingChange(next.filter((target) => !started.has(target)))
        }
      }}
      itemToStringLabel={(target) => labels.get(target) ?? target}
    >
      <ComboboxChips ref={anchor} className="pointer-coarse:min-h-11">
        <ComboboxValue>
          {(picked: string[]) => (
            <>
              {picked.map((target) => (
                // The wrapper's own remove button has no accessible name, so this one replaces it.
                <ComboboxChip
                  key={target}
                  showRemove={false}
                  className={cn(!started.has(target) && 'bg-brand/15')}
                >
                  {labels.get(target) ?? target}
                  {started.has(target) ? null : (
                    <ComboboxPrimitive.ChipRemove
                      render={<Button variant="ghost" size="icon-xs" />}
                      aria-label={`Remove ${labels.get(target) ?? target}`}
                      className="-ml-1 opacity-50 hover:opacity-100"
                      data-slot="combobox-chip-remove"
                    >
                      <XIcon className="pointer-events-none" />
                    </ComboboxPrimitive.ChipRemove>
                  )}
                </ComboboxChip>
              ))}
              <ComboboxChipsInput
                aria-label={`Output formats for ${fileName}`}
                placeholder={picked.length === 0 ? 'Choose formats' : undefined}
              />
            </>
          )}
        </ComboboxValue>
      </ComboboxChips>
      <ComboboxContent anchor={anchor}>
        <ComboboxEmpty>No format matches.</ComboboxEmpty>
        <ComboboxList>
          {(group: Group) => (
            <ComboboxGroup key={group.value} items={group.items}>
              <ComboboxLabel>{group.value}</ComboboxLabel>
              <ComboboxCollection>
                {(target: string) => {
                  const status = started.get(target)
                  const hint = status === undefined ? hints.get(target) : STARTED_HINT[status]
                  return (
                    <ComboboxItem
                      key={target}
                      value={target}
                      disabled={status !== undefined}
                      className="pointer-coarse:min-h-11"
                    >
                      {labels.get(target) ?? target}
                      {hint ? <span className="text-muted-foreground text-xs">{hint}</span> : null}
                    </ComboboxItem>
                  )
                }}
              </ComboboxCollection>
            </ComboboxGroup>
          )}
        </ComboboxList>
      </ComboboxContent>
    </Combobox>
  )
}

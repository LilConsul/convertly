import { OptionsForm } from '@/components/OptionsForm'
import { Button } from '@/components/ui/button'
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from '@/components/ui/collapsible'
import { useAppContext } from '@/lib/api/AppContext'
import { conversionOptions } from '@/lib/converter/conversionOptions'
import { targetLabel } from '@/lib/converter/describe'
import type { OptionValues } from '@/lib/options'

/**
 * The options of converting `source` to `target` behind an `Options` disclosure, closed unless
 * `defaultOpen`; renders nothing when the conversion takes no options.
 */
export function FormatOptions({
  source,
  target,
  values,
  errors = {},
  defaultOpen = false,
  onChange,
}: {
  source: string | undefined
  target: string
  values: OptionValues
  /** Messages by option name, each shown under its field. */
  errors?: Readonly<Record<string, string>>
  defaultOpen?: boolean
  onChange: (values: OptionValues) => void
}) {
  const formats = useAppContext().formats.data
  const options = conversionOptions(source, target, formats)
  if (options.length === 0) {
    return null
  }
  const label = `Options for ${targetLabel(target, formats?.formats)}`

  return (
    <Collapsible defaultOpen={defaultOpen} className="flex flex-col items-start gap-2">
      <CollapsibleTrigger
        aria-label={label}
        render={<Button variant="ghost" size="sm" className="pointer-coarse:min-h-11" />}
      >
        Options
      </CollapsibleTrigger>
      <CollapsibleContent className="w-full">
        <OptionsForm
          legend={label}
          options={options}
          values={values}
          errors={errors}
          onChange={onChange}
        />
      </CollapsibleContent>
    </Collapsible>
  )
}

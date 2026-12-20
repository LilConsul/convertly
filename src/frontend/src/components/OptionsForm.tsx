import { OptionField } from '@/components/OptionField'
import { FieldLegend, FieldSet } from '@/components/ui/field'
import { type OptionInfo, type OptionValues, valueOrDefault } from '@/lib/options'
import { withEntry, withoutEntry } from '@/lib/utils'

/** A field per option; `values` holds only what the user set, `errors` the messages by option name. */
export function OptionsForm({
  legend,
  options,
  values,
  errors,
  onChange,
}: {
  legend: string
  options: OptionInfo[]
  values: OptionValues
  errors: Readonly<Record<string, string>>
  onChange: (values: OptionValues) => void
}) {
  return (
    <FieldSet>
      <FieldLegend className="sr-only">{legend}</FieldLegend>
      {options.map((option) => (
        <OptionField
          key={option.name}
          option={option}
          value={valueOrDefault(option, values)}
          error={errors[option.name]}
          onChange={(value) =>
            onChange(
              value === undefined
                ? withoutEntry(values, option.name)
                : withEntry(values, option.name, value),
            )
          }
        />
      ))}
    </FieldSet>
  )
}

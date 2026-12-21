import { useId } from 'react'
import { Checkbox } from '@/components/ui/checkbox'
import { Field, FieldDescription, FieldError, FieldLabel } from '@/components/ui/field'
import { Input } from '@/components/ui/input'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import { type OptionInfo, type OptionValue, rangeText } from '@/lib/options'

/** What every control gets from its field: the id its label points at and its ARIA state. */
type ControlAttributes = {
  id: string
  'aria-invalid': true | undefined
  'aria-describedby': string | undefined
}

type ControlProps = {
  attributes: ControlAttributes
  option: OptionInfo
  value: OptionValue | undefined
  onChange: (value: OptionValue | undefined) => void
}

function NumberControl({ attributes, option, value, onChange }: ControlProps) {
  const { minimum, maximum, exclusive_minimum, exclusive_maximum } = option
  return (
    // Uncontrolled, so a parsed number never overwrites what the user is still typing.
    <Input
      {...attributes}
      type="number"
      min={minimum === null || exclusive_minimum ? undefined : minimum}
      max={maximum === null || exclusive_maximum ? undefined : maximum}
      step={option.type === 'integer' ? 1 : 'any'}
      defaultValue={typeof value === 'number' ? value : ''}
      onChange={({ target }) =>
        onChange(Number.isNaN(target.valueAsNumber) ? undefined : target.valueAsNumber)
      }
    />
  )
}

function ChoiceControl({ attributes, option, value, onChange }: ControlProps) {
  const choices = option.choices ?? []
  return (
    <Select
      items={choices}
      value={typeof value === 'string' ? value : null}
      onValueChange={(next) => onChange(next ?? undefined)}
    >
      <SelectTrigger {...attributes} className="pointer-coarse:min-h-11">
        <SelectValue />
      </SelectTrigger>
      <SelectContent>
        {choices.map((choice) => (
          <SelectItem key={choice.value} value={choice.value}>
            {choice.label}
          </SelectItem>
        ))}
      </SelectContent>
    </Select>
  )
}

/** The input for the option's type. */
function OptionControl(props: ControlProps) {
  const { attributes, option, value, onChange } = props
  switch (option.type) {
    case 'integer':
    case 'number':
      return <NumberControl {...props} />
    case 'boolean':
      return (
        <Checkbox
          {...attributes}
          checked={value === true}
          onCheckedChange={(checked) => onChange(checked)}
        />
      )
    case 'choice':
      return <ChoiceControl {...props} />
    case 'text':
      return (
        <Input
          {...attributes}
          value={typeof value === 'string' ? value : ''}
          onChange={({ target }) => onChange(target.value === '' ? undefined : target.value)}
        />
      )
  }
}

/**
 * One option as a labelled form field, its input picked by the option's type. `onChange` gets
 * `undefined` when the user empties the field, so the option is left out rather than sent empty.
 */
export function OptionField({
  option,
  value,
  error,
  onChange,
}: {
  option: OptionInfo
  value: OptionValue | undefined
  error: string | undefined
  onChange: (value: OptionValue | undefined) => void
}) {
  const id = useId()
  const descriptionId = `${id}-description`
  const errorId = `${id}-error`
  const invalid = error !== undefined
  const description = [option.description, rangeText(option)].filter(Boolean).join(' ')
  const describedBy = [description && descriptionId, invalid && errorId].filter(Boolean).join(' ')
  const control = (
    <OptionControl
      attributes={{
        id,
        'aria-invalid': invalid || undefined,
        'aria-describedby': describedBy || undefined,
      }}
      option={option}
      value={value}
      onChange={onChange}
    />
  )
  const label = <FieldLabel htmlFor={id}>{option.label}</FieldLabel>
  return (
    <Field data-invalid={invalid || undefined}>
      {option.type === 'boolean' ? (
        <div className="flex items-center gap-2">
          {control}
          {label}
        </div>
      ) : (
        <>
          {label}
          {control}
        </>
      )}
      {description ? <FieldDescription id={descriptionId}>{description}</FieldDescription> : null}
      <FieldError id={errorId}>{error}</FieldError>
    </Field>
  )
}

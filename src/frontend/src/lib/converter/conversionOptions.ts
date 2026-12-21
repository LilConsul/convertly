import type { components } from '@/lib/api/schema'
import type { OptionInfo } from '@/lib/options'

type FormatsOut = components['schemas']['FormatsOut']

/**
 * The options a conversion from `source` to `target` takes: those of the converter that makes the
 * target, without the ones limited to other targets, which the API would reject.
 */
export function conversionOptions(
  source: string | undefined,
  target: string,
  formats: FormatsOut | undefined,
): OptionInfo[] {
  const converter = formats?.formats
    .find((row) => row.format === source)
    ?.targets.find((candidate) => candidate.format === target)?.converter
  const options = formats?.converters.find(({ name }) => name === converter)?.options ?? []
  return options.filter(({ targets }) => !targets || targets.includes(target))
}

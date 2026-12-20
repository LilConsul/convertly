import type { components } from '@/lib/api/schema'
import type { OptionInfo } from '@/lib/options'

/** An `OptionInfo` with no default, bounds, choices or target limit, overridden by `fields`. */
export function optionInfo(fields: Partial<OptionInfo> & Pick<OptionInfo, 'name'>): OptionInfo {
  return {
    label: fields.name,
    type: 'text',
    default: null,
    has_default: false,
    minimum: null,
    maximum: null,
    exclusive_minimum: false,
    exclusive_maximum: false,
    choices: null,
    description: '',
    targets: null,
    ...fields,
  }
}

const target = (format: string, label: string, converter: string) => ({
  format,
  label,
  converter,
  available: true,
  reason: null,
})

/** A `/formats` body shaped like `docs/formats.md`: PNG to JPEG, PNG and WebP, with their options. */
export const imageCatalog = {
  categories: [{ name: 'image', label: 'Image' }],
  formats: [
    {
      format: 'png',
      label: 'PNG',
      category: 'image',
      aliases: [],
      extensions: ['.png'],
      mime: 'image/png',
      targets: [
        target('jpg', 'JPEG', 'image'),
        target('png', 'PNG', 'image'),
        target('webp', 'WebP', 'webp'),
      ],
    },
  ],
  converters: [
    {
      name: 'image',
      label: 'Image',
      categories: ['image'],
      options: [
        optionInfo({ name: 'resize', label: 'Resize' }),
        optionInfo({
          name: 'strip_metadata',
          label: 'Strip metadata',
          type: 'boolean',
          default: true,
          has_default: true,
        }),
        optionInfo({
          name: 'quality',
          label: 'Quality',
          type: 'integer',
          minimum: 1,
          maximum: 100,
          targets: ['jpg'],
        }),
      ],
    },
    {
      name: 'webp',
      label: 'WebP',
      categories: ['image'],
      options: [
        optionInfo({
          name: 'mode',
          label: 'Mode',
          type: 'choice',
          default: 'auto',
          has_default: true,
          choices: [
            { value: 'auto', label: 'Auto' },
            { value: 'lossy', label: 'Lossy' },
            { value: 'lossless', label: 'Lossless' },
          ],
        }),
        optionInfo({
          name: 'min_ssim',
          label: 'Min SSIM',
          type: 'number',
          minimum: 0.5,
          maximum: 1,
        }),
      ],
    },
  ],
} satisfies components['schemas']['FormatsOut']

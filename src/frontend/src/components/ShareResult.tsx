import { useMutation } from '@tanstack/react-query'
import { useState } from 'react'
import { RowButton } from '@/components/RowButton'
import {
  InputGroup,
  InputGroupAddon,
  InputGroupButton,
  InputGroupInput,
} from '@/components/ui/input-group'
import { useNow } from '@/hooks/useNow'
import { messageOf } from '@/lib/api/errors'
import { shareConversion } from '@/lib/converter/shareConversion'
import { formatDateTime } from '@/lib/format'
import { hasPassed } from '@/lib/time'

/**
 * Share for a done conversion: makes a link anyone can download the result from, then shows it with
 * Copy and its expiry. Once the link expires, Share is offered again.
 */
export function ShareResult({ conversionId, label }: { conversionId: string; label: string }) {
  const share = useMutation({ mutationFn: () => shareConversion(conversionId) })
  // Keyed by the link, so a new link starts uncopied.
  const [copy, setCopy] = useState<{ url: string; ok: boolean } | null>(null)
  const now = useNow(share.data ? [Date.parse(share.data.expiresAt)] : [])
  const link = share.data && !hasPassed(share.data.expiresAt, now) ? share.data : undefined
  const copied = link && copy?.url === link.url ? copy.ok : null

  const copyLink = (url: string) => {
    // `navigator.clipboard` is missing outside a secure context, which then rejects like a refusal.
    void Promise.resolve()
      .then(() => navigator.clipboard.writeText(url))
      .then(
        () => setCopy({ url, ok: true }),
        () => setCopy({ url, ok: false }),
      )
  }

  if (!link) {
    return (
      <>
        <RowButton
          onClick={() => share.mutate()}
          disabled={share.isPending}
          aria-label={`Share ${label}`}
        >
          {share.isPending ? 'Sharing…' : 'Share'}
        </RowButton>
        <span aria-live="polite" className="text-destructive basis-full empty:hidden">
          {share.isError ? `Couldn't share: ${messageOf(share.error)}` : null}
        </span>
      </>
    )
  }

  return (
    <div className="flex basis-full flex-col gap-1">
      <InputGroup>
        <InputGroupInput
          readOnly
          value={link.url}
          aria-label={`Share link for ${label}`}
          onFocus={(event) => event.currentTarget.select()}
        />
        <InputGroupAddon align="inline-end">
          <InputGroupButton
            className="pointer-coarse:min-h-11"
            aria-label={`Copy share link for ${label}`}
            onClick={() => copyLink(link.url)}
          >
            {copied ? 'Copied' : 'Copy'}
          </InputGroupButton>
        </InputGroupAddon>
      </InputGroup>
      <span className="text-muted-foreground">
        Link expires {formatDateTime(new Date(link.expiresAt), new Date(now))}
      </span>
      {/* The Copy button's label hides its `Copied`, so the outcome is announced here. */}
      <span aria-live="polite" className={copied === false ? 'text-destructive' : 'sr-only'}>
        {copied === false ? "Couldn't copy. Select the link and copy it." : null}
        {copied ? 'Link copied' : null}
      </span>
    </div>
  )
}

import * as React from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { Loader2, Mail, Save, Send, X } from 'lucide-react'
import { toast } from 'sonner'

import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Textarea } from '@/components/ui/textarea'
import { apiErrorMessage } from '@/lib/api-error'
import {
  generateOutreachDraft,
  saveOutreachDraft,
  sendOutreachDraft,
} from '@/lib/market-intelligence-api'
import type { OutreachDraft } from '@/types/market-intelligence'

/**
 * Draft-only outreach review.
 *
 * Uses a native modal dialog (showModal + aria-labelledby, no manual focus trap)
 * and never sends without a second explicit confirmation click.
 */
export function OutreachDraftDialog({
  awardId,
  initial,
  onClose,
}: {
  awardId: string
  initial: OutreachDraft
  onClose: () => void
}) {
  const dialogRef = React.useRef<HTMLDialogElement>(null)
  const titleId = React.useId()
  const queryClient = useQueryClient()
  const [recipient, setRecipient] = React.useState(initial.recipient_email)
  const [subject, setSubject] = React.useState(initial.subject)
  const [body, setBody] = React.useState(initial.body)
  const [language, setLanguage] = React.useState<'de' | 'de_en'>(initial.language)
  const [confirming, setConfirming] = React.useState(false)
  const [status, setStatus] = React.useState(initial.status)

  React.useEffect(() => {
    const dialog = dialogRef.current
    if (dialog !== null && !dialog.open) {
      dialog.showModal()
    }
  }, [])

  const regenerate = useMutation({
    mutationFn: (nextLanguage: 'de' | 'de_en') => generateOutreachDraft(awardId, nextLanguage),
    onSuccess: (draft) => {
      setLanguage(draft.language)
      setSubject(draft.subject)
      setBody(draft.body)
      if (draft.recipient_email !== '') setRecipient(draft.recipient_email)
      setStatus(draft.status)
      toast.success('Draft regenerated', { description: `Language: ${draft.language}` })
    },
    onError: (error) => {
      toast.error('Could not regenerate draft', { description: apiErrorMessage(error) })
    },
  })

  const save = useMutation({
    mutationFn: (saveToZoho: boolean) =>
      saveOutreachDraft(
        awardId,
        { recipient_email: recipient, subject, body, language },
        saveToZoho,
      ),
    onSuccess: (draft) => {
      setStatus(draft.status)
      if (draft.zoho_saved) {
        toast.success('Draft saved to Zoho Drafts', { description: 'Nothing was sent.' })
      } else if (draft.zoho_error) {
        toast.warning('Draft saved locally; Zoho draft save failed', {
          description: draft.zoho_error,
        })
      } else {
        toast.success('Draft saved for review', { description: 'Nothing was sent.' })
      }
    },
    onError: (error) => {
      toast.error('Draft save failed', { description: apiErrorMessage(error) })
    },
  })

  const send = useMutation({
    mutationFn: () =>
      sendOutreachDraft(awardId, {
        recipient_email: recipient,
        subject,
        body,
        language,
        confirm: true,
      }),
    onSuccess: async () => {
      toast.success('Outreach e-mail sent', { description: 'The draft was marked as sent.' })
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['market-winners'] }),
        queryClient.invalidateQueries({ queryKey: ['market-awards'] }),
        queryClient.invalidateQueries({ queryKey: ['market-analytics'] }),
      ])
      dialogRef.current?.close()
    },
    onError: (error) => {
      toast.error('Outreach send failed', { description: apiErrorMessage(error) })
    },
  })

  const busy = save.isPending || send.isPending || regenerate.isPending
  const canSave = subject.trim() !== '' && body.trim() !== ''
  const canSend = canSave && recipient.trim() !== ''

  return (
    <dialog
      ref={dialogRef}
      aria-labelledby={titleId}
      onClose={onClose}
      className="h-[min(90vh,48rem)] w-[min(96vw,52rem)] max-w-none rounded-lg border border-border bg-card p-0 text-card-foreground shadow-2xl backdrop:bg-slate-950/60"
    >
      <div className="flex h-full flex-col">
        <div className="flex items-start justify-between gap-3 border-b border-border p-4">
          <div className="min-w-0">
            <h1 id={titleId} className="flex items-center gap-2 text-base font-semibold">
              <Mail className="h-4 w-4 text-primary" aria-hidden="true" />
              Partnership outreach draft
            </h1>
            <p className="text-xs text-muted-foreground">
              Draft only · review before sending · nothing is sent automatically.
            </p>
          </div>
          <div className="flex items-center gap-2">
            <span className="rounded-full bg-muted px-2 py-0.5 text-[11px] uppercase tracking-wide text-muted-foreground">
              {status.replace('_', ' ')}
            </span>
            <Button
              type="button"
              variant="ghost"
              size="icon"
              aria-label="Close outreach draft"
              onClick={() => dialogRef.current?.close()}
            >
              <X aria-hidden="true" />
            </Button>
          </div>
        </div>

        <div className="flex-1 space-y-4 overflow-y-auto p-4">
          <div className="grid gap-3 sm:grid-cols-2">
            <div className="space-y-1">
              <Label htmlFor="outreach-recipient">To (winner contact)</Label>
              <Input
                id="outreach-recipient"
                type="email"
                autoFocus
                value={recipient}
                onChange={(event) => setRecipient(event.target.value)}
                placeholder="winner@example.de"
              />
            </div>
            <div className="space-y-1">
              <Label htmlFor="outreach-language">Language</Label>
              <select
                id="outreach-language"
                value={language}
                onChange={(event) => {
                  const next = event.target.value as 'de' | 'de_en'
                  setLanguage(next)
                  regenerate.mutate(next)
                }}
                className="flex h-9 w-full items-center rounded-md border border-input bg-background px-3 py-2 text-sm shadow-sm focus:outline-none focus:ring-2 focus:ring-ring focus:ring-offset-2"
              >
                <option value="de">Deutsch</option>
                <option value="de_en">Deutsch + English</option>
              </select>
            </div>
          </div>

          <div className="space-y-1">
            <Label htmlFor="outreach-subject">Subject</Label>
            <Input
              id="outreach-subject"
              value={subject}
              onChange={(event) => setSubject(event.target.value)}
              maxLength={500}
            />
          </div>

          <div className="space-y-1">
            <Label htmlFor="outreach-body">Body</Label>
            <Textarea
              id="outreach-body"
              value={body}
              onChange={(event) => setBody(event.target.value)}
              className="min-h-72 font-mono text-xs"
              aria-describedby="outreach-body-hint"
            />
            <p id="outreach-body-hint" className="text-xs text-muted-foreground">
              Personalise the draft before saving or sending. Congratulation and partnership wording are
              generated from the award and your company configuration.
            </p>
          </div>
        </div>

        <div className="flex flex-wrap items-center justify-end gap-2 border-t border-border p-4">
          {regenerate.isPending ? (
            <span className="mr-auto flex items-center gap-1 text-xs text-muted-foreground">
              <Loader2 className="h-3 w-3 animate-spin" aria-hidden="true" />
              Regenerating draft…
            </span>
          ) : null}
          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={!canSave || busy}
            onClick={() => save.mutate(false)}
          >
            {save.isPending ? <Loader2 className="animate-spin" aria-hidden="true" /> : <Save aria-hidden="true" />}
            Save Draft
          </Button>
          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={!canSave || busy}
            onClick={() => save.mutate(true)}
          >
            <Mail aria-hidden="true" />
            Save to Zoho Drafts
          </Button>
          {confirming ? (
            <>
              <Button type="button" variant="ghost" size="sm" onClick={() => setConfirming(false)}>
                Cancel
              </Button>
              <Button
                type="button"
                variant="destructive"
                size="sm"
                disabled={!canSend || busy}
                onClick={() => send.mutate()}
              >
                {send.isPending ? <Loader2 className="animate-spin" aria-hidden="true" /> : <Send aria-hidden="true" />}
                Confirm send now
              </Button>
            </>
          ) : (
            <Button
              type="button"
              size="sm"
              disabled={!canSend || busy}
              onClick={() => setConfirming(true)}
            >
              <Send aria-hidden="true" />
              Send Now
            </Button>
          )}
        </div>
      </div>
    </dialog>
  )
}

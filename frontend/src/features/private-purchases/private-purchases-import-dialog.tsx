import * as React from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { CheckCircle2, FileSpreadsheet, Loader2, RotateCcw, Upload } from 'lucide-react'
import { toast } from 'sonner'

import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { apiErrorMessage } from '@/lib/api-error'
import { importPrivatePurchases } from '@/lib/private-purchases-api'
import type { PrivateImportSummary } from '@/types/private-purchases'

function formatFileSize(bytes: number): string {
  if (bytes < 1024) return `${bytes.toLocaleString('de-DE')} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toLocaleString('de-DE')} KB`
  return `${(bytes / (1024 * 1024)).toLocaleString('de-DE')} MB`
}

function SummaryValue({ label, value }: { label: string; value: number }) {
  return (
    <div>
      <dt className="text-muted-foreground">{label}</dt>
      <dd className="font-semibold tabular-nums">{value.toLocaleString('de-DE')}</dd>
    </div>
  )
}

export function PrivatePurchasesImportDialog({ onClose }: { onClose: () => void }) {
  const queryClient = useQueryClient()
  const fileId = React.useId()
  const summaryId = React.useId()
  const fileRef = React.useRef<HTMLInputElement>(null)
  const [file, setFile] = React.useState<File | null>(null)
  const [fileError, setFileError] = React.useState<string | null>(null)
  const [summary, setSummary] = React.useState<PrivateImportSummary | null>(null)

  const importMutation = useMutation({
    mutationFn: importPrivatePurchases,
    onSuccess: async (result) => {
      setSummary(result)
      const stored = result.imported + result.updated
      if (stored === 0) {
        toast.warning('No private leads imported', {
          description: 'Every row was skipped; review the row issues below.',
        })
      } else if (result.skipped > 0) {
        toast.warning('Private purchases imported with skipped rows', {
          description: `${result.imported} new, ${result.updated} updated, ${result.skipped} skipped.`,
        })
      } else {
        toast.success('Private purchases imported', {
          description: `${result.imported} new, ${result.updated} updated.`,
        })
      }
      await queryClient.invalidateQueries({ queryKey: ['private-purchases'] })
    },
    onError: (error) => {
      toast.error('CSV import failed', { description: apiErrorMessage(error) })
    },
  })

  const reset = (): void => {
    setFile(null)
    setSummary(null)
    setFileError(null)
    importMutation.reset()
    if (fileRef.current !== null) {
      fileRef.current.value = ''
      fileRef.current.focus()
    }
  }

  const handleFileChange = (event: React.ChangeEvent<HTMLInputElement>): void => {
    const selected = event.target.files?.[0] ?? null
    setFileError(null)
    setSummary(null)
    importMutation.reset()
    if (selected === null) {
      setFile(null)
      return
    }
    if (!selected.name.toLowerCase().endsWith('.csv')) {
      setFile(null)
      setFileError('Choose a .csv file exported from Private Purchases or the seed dataset.')
      return
    }
    setFile(selected)
  }

  const handleSubmit = (event: React.FormEvent<HTMLFormElement>): void => {
    event.preventDefault()
    if (importMutation.isPending) return
    if (file === null) {
      setFileError('Choose a .csv file to import.')
      fileRef.current?.focus()
      return
    }
    importMutation.mutate(file)
  }

  const describedBy = fileError !== null ? `${fileId}-hint ${fileId}-error` : `${fileId}-hint`

  return (
    <Dialog open onOpenChange={(open) => (!open ? onClose() : undefined)}>
      <DialogContent className="sm:max-w-2xl">
        <form noValidate className="space-y-4" onSubmit={handleSubmit}>
          <DialogHeader>
            <DialogTitle>Import private purchases</DialogTitle>
            <DialogDescription>
              Upsert private-sector RFPs, corporate buyer portals and B2B suppliers from a CSV
              file. Existing records keep their workflow status, customer/supplier links and saved
              drafts.
            </DialogDescription>
          </DialogHeader>

          <div className="rounded-md border border-border bg-muted/40 p-3">
            <p className="text-sm font-medium">Expected columns</p>
            <p className="mt-1 text-xs text-muted-foreground">
              Required: <code>record_type</code>, <code>company_name</code>,{' '}
              <code>source_url</code>. Optional: <code>company_type</code>,{' '}
              <code>portal_registration_url</code>, <code>title</code>, <code>description</code>,{' '}
              <code>cpv_categories</code>, <code>cpv_codes</code>,{' '}
              <code>matched_keywords</code>, <code>street</code>, <code>postal_code</code>,{' '}
              <code>city</code>, <code>bundesland</code>, <code>country</code>,{' '}
              <code>contact_email</code>, <code>contact_phone</code>, <code>website</code>.
            </p>
            <p className="mt-1 text-xs text-muted-foreground">
              Separate multiple values with semicolons, e.g.{' '}
              <code>waste_bags;films_packaging</code>. Categories come from the shared CPV
              registry; codes missing from a row are derived from its categories.
            </p>
          </div>

          <div className="space-y-1.5">
            <Label htmlFor={fileId}>
              CSV file
              <span aria-hidden="true"> *</span>
            </Label>
            <p id={`${fileId}-hint`} className="text-xs text-muted-foreground">
              UTF-8 with or without BOM, comma or semicolon delimited, maximum 5 MB and 1,000 data
              rows. Blank rows are ignored and every bad row is reported without discarding the
              rest of the file.
            </p>
            <Input
              id={fileId}
              ref={fileRef}
              name="file"
              type="file"
              required
              autoFocus
              accept=".csv,text/csv"
              aria-invalid={fileError !== null ? true : undefined}
              aria-describedby={describedBy}
              disabled={importMutation.isPending}
              onChange={handleFileChange}
            />
            {file !== null ? (
              <p className="flex items-center gap-2 text-xs text-muted-foreground">
                <FileSpreadsheet className="h-3.5 w-3.5" aria-hidden="true" />
                <span className="truncate">{file.name}</span>
                <span>({formatFileSize(file.size)})</span>
              </p>
            ) : null}
            {fileError !== null ? (
              <p id={`${fileId}-error`} role="alert" className="text-xs text-destructive">
                {fileError}
              </p>
            ) : null}
          </div>

          {importMutation.isError ? (
            <div
              role="alert"
              className="rounded-md border border-destructive/40 bg-destructive/5 p-3"
            >
              <p className="text-sm font-medium text-destructive">Import rejected</p>
              <p className="mt-1 whitespace-pre-line text-xs text-muted-foreground">
                {apiErrorMessage(importMutation.error)}
              </p>
            </div>
          ) : null}

          {summary !== null ? (
            <section
              aria-live="polite"
              aria-labelledby={summaryId}
              className="rounded-md border border-border bg-muted/40 p-3"
            >
              <h2 id={summaryId} className="flex items-center gap-2 text-sm font-medium">
                <CheckCircle2 className="h-4 w-4 text-success" aria-hidden="true" />
                Import summary
              </h2>
              <p className="mt-1 text-xs text-muted-foreground">
                {summary.filename} · {summary.rows.toLocaleString('de-DE')} data row(s) ·{' '}
                {summary.cpv_categories.length} CPV categor
                {summary.cpv_categories.length === 1 ? 'y' : 'ies'}
              </p>
              <dl className="mt-2 grid grid-cols-2 gap-2 text-xs sm:grid-cols-4">
                <SummaryValue label="Imported" value={summary.imported} />
                <SummaryValue label="Updated" value={summary.updated} />
                <SummaryValue label="Skipped" value={summary.skipped} />
                <SummaryValue label="Stored" value={summary.stored} />
              </dl>
              {summary.errors.length > 0 ? (
                <details className="mt-2">
                  <summary className="cursor-pointer text-xs font-medium text-destructive">
                    {summary.errors.length.toLocaleString('de-DE')} row issue(s)
                  </summary>
                  <ul className="mt-1 space-y-1 text-xs text-muted-foreground">
                    {summary.errors.slice(0, 10).map((error) => (
                      <li key={error} className="break-words">
                        {error}
                      </li>
                    ))}
                  </ul>
                  {summary.errors.length > 10 ? (
                    <p className="mt-1 text-xs text-muted-foreground">
                      …and {(summary.errors.length - 10).toLocaleString('de-DE')} more.
                    </p>
                  ) : null}
                </details>
              ) : null}
            </section>
          ) : null}

          <DialogFooter>
            {summary === null ? (
              <>
                <Button
                  type="button"
                  variant="outline"
                  onClick={onClose}
                  disabled={importMutation.isPending}
                >
                  Cancel
                </Button>
                <Button type="submit" disabled={importMutation.isPending}>
                  {importMutation.isPending ? (
                    <Loader2 className="motion-safe:animate-spin" />
                  ) : (
                    <Upload />
                  )}
                  Import CSV
                </Button>
              </>
            ) : (
              <>
                <Button type="button" variant="outline" onClick={reset}>
                  <RotateCcw />
                  Import another file
                </Button>
                <Button type="button" onClick={onClose}>
                  Done
                </Button>
              </>
            )}
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}

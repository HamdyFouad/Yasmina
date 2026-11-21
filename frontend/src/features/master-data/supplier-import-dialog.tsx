import * as React from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { Download, FileSpreadsheet, Loader2, Upload } from 'lucide-react'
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
import {
  downloadSupplierTemplate,
  importSuppliers,
} from '@/lib/master-data-api'

function formatFileSize(bytes: number): string {
  if (bytes < 1024) return `${bytes.toLocaleString('de-DE')} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toLocaleString('de-DE')} KB`
  return `${(bytes / (1024 * 1024)).toLocaleString('de-DE')} MB`
}

export function SupplierImportDialog({ onClose }: { onClose: () => void }) {
  const queryClient = useQueryClient()
  const fileId = React.useId()
  const fileRef = React.useRef<HTMLInputElement>(null)
  const [file, setFile] = React.useState<File | null>(null)
  const [fileError, setFileError] = React.useState<string | null>(null)

  const template = useMutation({
    mutationFn: downloadSupplierTemplate,
    onSuccess: () => {
      toast.success('Supplier template downloaded')
    },
    onError: (error) => {
      toast.error('Could not download the template', {
        description: apiErrorMessage(error),
      })
    },
  })

  const importMutation = useMutation({
    mutationFn: importSuppliers,
    onSuccess: async (result) => {
      toast.success('Suppliers imported', {
        description: `${result.imported.toLocaleString('de-DE')} supplier(s) created`,
      })
      onClose()
      await queryClient.invalidateQueries({ queryKey: ['master-data', 'suppliers'] })
      await queryClient.invalidateQueries({ queryKey: ['master-data', 'supplier-facets'] })
    },
  })

  const handleFileChange = (event: React.ChangeEvent<HTMLInputElement>): void => {
    const selected = event.target.files?.[0] ?? null
    setFileError(null)
    importMutation.reset()
    if (selected === null) {
      setFile(null)
      return
    }
    if (!selected.name.toLowerCase().endsWith('.xlsx')) {
      setFile(null)
      setFileError('Choose an .xlsx workbook created from the supplier template.')
      return
    }
    setFile(selected)
  }

  const handleSubmit = (event: React.FormEvent<HTMLFormElement>): void => {
    event.preventDefault()
    if (importMutation.isPending) return
    if (file === null) {
      setFileError('Choose an .xlsx workbook to import.')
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
            <DialogTitle>Bulk import suppliers</DialogTitle>
            <DialogDescription>
              Create multiple suppliers from one Excel workbook. Every row is validated before
              anything is saved; the import is all-or-nothing.
            </DialogDescription>
          </DialogHeader>

          <div className="rounded-md border border-border bg-muted/40 p-3">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div>
                <p className="text-sm font-medium">Start from the template</p>
                <p className="text-xs text-muted-foreground">
                  Required column: <code>name</code>. Optional address, terms, status and primary
                  contact columns are described on the Instructions sheet.
                </p>
              </div>
              <Button
                type="button"
                variant="outline"
                size="sm"
                disabled={template.isPending}
                onClick={() => template.mutate()}
              >
                {template.isPending ? <Loader2 className="motion-safe:animate-spin" /> : <Download />}
                Download template
              </Button>
            </div>
          </div>

          <div className="space-y-1.5">
            <Label htmlFor={fileId}>
              Supplier workbook
              <span aria-hidden="true"> *</span>
            </Label>
            <p id={`${fileId}-hint`} className="text-xs text-muted-foreground">
              XLSX only, maximum 5 MB and 1,000 supplier rows. Blank rows are ignored.
            </p>
            <Input
              id={fileId}
              ref={fileRef}
              name="file"
              type="file"
              required
              accept=".xlsx,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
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

          <DialogFooter>
            <Button
              type="button"
              variant="outline"
              onClick={onClose}
              disabled={importMutation.isPending}
            >
              Cancel
            </Button>
            <Button type="submit" disabled={importMutation.isPending}>
              {importMutation.isPending ? <Loader2 className="motion-safe:animate-spin" /> : <Upload />}
              Import suppliers
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}

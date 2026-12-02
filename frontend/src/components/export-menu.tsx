import * as React from 'react'
import { Download, FileSpreadsheet, FileText, Loader2 } from 'lucide-react'
import { toast } from 'sonner'

import { Button } from '@/components/ui/button'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import { apiErrorMessage } from '@/lib/api-error'
import type { ExportFormat } from '@/lib/export-download'

export function ExportMenu({
  onExport,
  disabled = false,
  label = 'Export',
}: {
  onExport: (format: ExportFormat) => Promise<void>
  disabled?: boolean
  label?: string
}) {
  const [busy, setBusy] = React.useState<ExportFormat | null>(null)

  const run = async (format: ExportFormat): Promise<void> => {
    setBusy(format)
    try {
      await onExport(format)
    } catch (error) {
      toast.error('Export failed', { description: apiErrorMessage(error) })
    } finally {
      setBusy(null)
    }
  }

  const isDisabled = disabled || busy !== null

  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button
          type="button"
          variant="outline"
          size="sm"
          disabled={isDisabled}
          aria-busy={busy !== null}
        >
          {busy !== null ? (
            <Loader2 className="motion-safe:animate-spin" aria-hidden="true" />
          ) : (
            <Download aria-hidden="true" />
          )}
          {busy === 'xlsx' ? 'Preparing Excel…' : busy === 'pdf' ? 'Preparing PDF…' : label}
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end" className="w-60">
        <DropdownMenuLabel>Full dataset</DropdownMenuLabel>
        <DropdownMenuSeparator />
        <DropdownMenuItem
          disabled={isDisabled}
          onSelect={() => {
            void run('xlsx')
          }}
        >
          <FileSpreadsheet aria-hidden="true" />
          Export Excel (.xlsx)
        </DropdownMenuItem>
        <DropdownMenuItem
          disabled={isDisabled}
          onSelect={() => {
            void run('pdf')
          }}
        >
          <FileText aria-hidden="true" />
          Export PDF
        </DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  )
}

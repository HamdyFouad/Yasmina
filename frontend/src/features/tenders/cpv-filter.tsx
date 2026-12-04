import * as React from 'react'
import { ChevronDown, RotateCcw, X } from 'lucide-react'

import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import type { CpvCategory } from '@/types/domain'

interface CpvFilterProps {
  categories: CpvCategory[]
  totalCodes: number
  selectedBases: Set<string>
  isLoading: boolean
  error: string | null
  title?: string
  description?: string
  onToggleAll: (checked: boolean) => void
  onToggleCategory: (category: CpvCategory, checked: boolean) => void
  onToggleCode: (base: string, checked: boolean) => void
  onClear: () => void
}

function checkboxState(
  codes: string[],
  selected: Set<string>,
): { checked: boolean; indeterminate: boolean } {
  const selectedCount = codes.filter((base) => selected.has(base)).length
  return {
    checked: selectedCount === codes.length && codes.length > 0,
    indeterminate: selectedCount > 0 && selectedCount < codes.length,
  }
}

function IndeterminateCheckbox({
  checked,
  indeterminate,
  onChange,
  label,
  describedBy,
}: {
  checked: boolean
  indeterminate: boolean
  onChange: (checked: boolean) => void
  label: React.ReactNode
  describedBy?: string
}) {
  const ref = React.useRef<HTMLInputElement>(null)
  React.useEffect(() => {
    if (ref.current !== null) {
      ref.current.indeterminate = indeterminate
    }
  }, [indeterminate])
  return (
    <label className="flex min-h-11 cursor-pointer items-center gap-2.5 rounded-md px-1 py-1 text-sm">
      <input
        ref={ref}
        type="checkbox"
        className="size-5 shrink-0 cursor-pointer accent-primary"
        checked={checked}
        aria-describedby={describedBy}
        onChange={(event) => onChange(event.target.checked)}
      />
      <span className="min-w-0">{label}</span>
    </label>
  )
}

export function CpvFilter({
  categories,
  totalCodes,
  selectedBases,
  isLoading,
  error,
  title = 'CPV categories',
  description = 'Ingest and filter tenders by product family, down to individual CPV codes.',
  onToggleAll,
  onToggleCategory,
  onToggleCode,
  onClear,
}: CpvFilterProps) {
  const headingId = React.useId()
  const detailsId = React.useId()
  const [expanded, setExpanded] = React.useState(false)
  const allSelected = totalCodes > 0 && selectedBases.size === totalCodes
  const noneSelected = selectedBases.size === 0
  const partial = !allSelected && !noneSelected

  const selectedCategories = categories.filter((category) => {
    const bases = category.codes.map((code) => code.base)
    return bases.length > 0 && bases.every((base) => selectedBases.has(base))
  })
  const partiallySelectedCategories = categories.filter((category) => {
    const state = checkboxState(
      category.codes.map((code) => code.base),
      selectedBases,
    )
    return state.indeterminate
  })
  const looseCodes = categories
    .filter((category) => !selectedCategories.includes(category))
    .flatMap((category) =>
      category.codes
        .filter((code) => code.base !== undefined && selectedBases.has(code.base))
        .map((code) => ({ ...code, category })),
    )

  return (
    <search aria-labelledby={headingId}>
      <Card>
        <CardHeader className="gap-1 border-b p-4 sm:flex-row sm:items-start sm:justify-between">
          <div className="space-y-1">
            <CardTitle id={headingId} className="text-base">
              {title}
            </CardTitle>
            <CardDescription>{description}</CardDescription>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <Button
              type="button"
              variant="outline"
              size="sm"
              aria-expanded={expanded}
              aria-controls={detailsId}
              onClick={() => setExpanded((current) => !current)}
            >
              <ChevronDown
                className={expanded ? 'rotate-180 transition-transform' : 'transition-transform'}
              />
              {expanded ? 'Hide codes' : 'Choose codes'}
            </Button>
            <Button type="button" variant="ghost" size="sm" onClick={onClear}>
              <RotateCcw />
              Select all
            </Button>
          </div>
        </CardHeader>
        <CardContent className="space-y-3 p-4">
          {error !== null ? (
            <p className="text-sm text-destructive" role="alert">
              {error}
            </p>
          ) : null}
          <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
            <IndeterminateCheckbox
              checked={allSelected}
              indeterminate={partial}
              onChange={onToggleAll}
              label={
                <span className="flex items-center gap-2 font-medium">
                  Select all categories
                  <Badge variant="secondary" className="font-mono text-[11px]">
                    {totalCodes}
                  </Badge>
                </span>
              }
            />
            <p className="text-xs text-muted-foreground" role="status" aria-live="polite">
              {isLoading
                ? 'Loading CPV registry…'
                : noneSelected
                  ? 'No CPV filter selected — the board will show no tenders.'
                  : allSelected
                    ? `All ${totalCodes} CPV codes selected.`
                    : `${selectedBases.size} of ${totalCodes} CPV codes selected.`}
            </p>
          </div>

          {partial ? (
            <div className="flex flex-wrap items-center gap-1.5">
              {selectedCategories.map((category) => (
                <Badge key={category.slug} variant="outline" className="gap-1 font-normal">
                  {category.label_en}
                  <button
                    type="button"
                    className="rounded-sm p-0.5 hover:bg-accent focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                    aria-label={`Remove ${category.label_en}`}
                    onClick={() => onToggleCategory(category, false)}
                  >
                    <X className="size-3" />
                  </button>
                </Badge>
              ))}
              {looseCodes.slice(0, 6).map((code) => (
                <Badge
                  key={`${code.category.slug}-${code.base}`}
                  variant="outline"
                  className="gap-1 font-mono text-[11px] font-normal"
                >
                  {code.code}
                  <button
                    type="button"
                    className="rounded-sm p-0.5 hover:bg-accent focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                    aria-label={`Remove ${code.code}`}
                    onClick={() => onToggleCode(code.base, false)}
                  >
                    <X className="size-3" />
                  </button>
                </Badge>
              ))}
              {looseCodes.length > 6 ? (
                <Badge variant="secondary" className="font-normal">
                  +{looseCodes.length - 6} more
                </Badge>
              ) : null}
              {partiallySelectedCategories.length > 0 && looseCodes.length === 0 ? (
                <Badge variant="secondary" className="font-normal">
                  {partiallySelectedCategories.length} category selection(s) partially active
                </Badge>
              ) : null}
            </div>
          ) : null}

          {expanded ? (
            <div id={detailsId} className="grid gap-2 lg:grid-cols-2">
              {categories.map((category) => {
                const bases = category.codes.map((code) => code.base)
                const state = checkboxState(bases, selectedBases)
                const selectedCount = bases.filter((base) => selectedBases.has(base)).length
                return (
                  <details
                    key={category.slug}
                    className="group rounded-lg border bg-background open:bg-muted/20"
                  >
                    <summary className="flex min-h-12 cursor-pointer list-none items-center gap-2 rounded-lg p-2 [&::-webkit-details-marker]:hidden">
                      <ChevronDown className="size-4 shrink-0 text-muted-foreground transition-transform group-open:rotate-180" />
                      <span className="min-w-0 flex-1">
                        <span className="block truncate text-sm font-medium">
                          {category.label_en}
                        </span>
                        <span className="block truncate text-xs text-muted-foreground">
                          {category.label_de}
                          <span dir="rtl" lang="ar" className="ms-2 inline-block">
                            {category.label_ar}
                          </span>
                        </span>
                      </span>
                      <Badge
                        variant={selectedCount > 0 ? 'secondary' : 'outline'}
                        className="shrink-0 font-mono text-[11px]"
                      >
                        {selectedCount}/{category.code_count}
                      </Badge>
                    </summary>
                    <div className="space-y-2 border-t p-2">
                      <IndeterminateCheckbox
                        checked={state.checked}
                        indeterminate={state.indeterminate}
                        onChange={(checked) => onToggleCategory(category, checked)}
                        label={
                          <span className="font-medium">
                            Select all {category.label_en}
                          </span>
                        }
                      />
                      <ul className="space-y-1">
                        {category.codes.map((code) => (
                          <li key={`${category.slug}-${code.code}`}>
                            <label className="flex min-h-11 cursor-pointer items-start gap-2.5 rounded-md px-1 py-1.5 text-sm hover:bg-accent/60">
                              <input
                                type="checkbox"
                                className="mt-0.5 size-5 shrink-0 cursor-pointer accent-primary"
                                checked={selectedBases.has(code.base)}
                                onChange={(event) =>
                                  onToggleCode(code.base, event.target.checked)
                                }
                              />
                              <span className="min-w-0">
                                <span className="font-mono text-xs text-muted-foreground">
                                  {code.code}
                                </span>
                                <span className="ms-2">{code.label_en}</span>
                                <span className="block text-xs text-muted-foreground">
                                  {code.label_de}
                                </span>
                                <span
                                  dir="rtl"
                                  lang="ar"
                                  className="block text-xs text-muted-foreground"
                                >
                                  {code.label_ar}
                                </span>
                              </span>
                            </label>
                          </li>
                        ))}
                      </ul>
                    </div>
                  </details>
                )
              })}
            </div>
          ) : null}
        </CardContent>
      </Card>
    </search>
  )
}

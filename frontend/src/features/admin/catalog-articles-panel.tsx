import * as React from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  AlertTriangle,
  ChevronLeft,
  ChevronRight,
  FileUp,
  Loader2,
  Plus,
  RefreshCw,
  Upload,
} from 'lucide-react'
import { toast } from 'sonner'

import { EmptyState } from '@/components/empty-state'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent } from '@/components/ui/card'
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
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import { Skeleton } from '@/components/ui/skeleton'
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table'
import { apiErrorMessage } from '@/lib/api-error'
import {
  createCatalogArticle,
  fetchCatalogArticles,
  importCatalog,
} from '@/lib/catalog-api'
import { unitLabel } from '@/lib/labels'
import { formatCurrency, formatDateTime, titleCase } from '@/lib/utils'
import type {
  CatalogArticle,
  CatalogArticleCreateRequest,
  UnitOfMeasure,
} from '@/types/domain'

const PAGE_SIZE = 25
const DECIMAL_RE = /^\d+(?:[.,]\d{1,4})?$/
const INTEGER_RE = /^\d+$/
const UNITS: UnitOfMeasure[] = [
  'STUECK',
  'PACK',
  'KARTON',
  'PALETTE',
  'ROLLE',
  'KILOGRAMM',
  'LITER',
  'METER',
  'QUADRATMETER',
  'NOT_APPLICABLE',
]

function parsePrice(raw: string): { valid: boolean; value: string | null } {
  const normalized = raw.trim().replace(',', '.')
  if (normalized.length === 0) {
    return { valid: true, value: null }
  }
  if (!DECIMAL_RE.test(normalized)) {
    return { valid: false, value: null }
  }
  const amount = Number.parseFloat(normalized)
  if (!Number.isFinite(amount) || amount < 0) {
    return { valid: false, value: null }
  }
  return { valid: true, value: amount.toFixed(4) }
}

function CatalogArticleCreateDialog({ onClose }: { onClose: () => void }) {
  const queryClient = useQueryClient()
  const [supplierName, setSupplierName] = React.useState('')
  const [articleNumber, setArticleNumber] = React.useState('')
  const [description, setDescription] = React.useState('')
  const [price, setPrice] = React.useState('')
  const [packSize, setPackSize] = React.useState('')
  const [unit, setUnit] = React.useState<UnitOfMeasure | ''>('')
  const [formError, setFormError] = React.useState<string | null>(null)

  const create = useMutation({
    mutationFn: (payload: CatalogArticleCreateRequest) => createCatalogArticle(payload),
    onSuccess: async (article) => {
      toast.success('Catalogue article created', {
        description: `${article.supplier_name ?? 'Supplier'} · ${article.article_number}`,
      })
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['catalog-articles'] }),
        queryClient.invalidateQueries({ queryKey: ['catalog-overrides'] }),
      ])
      onClose()
    },
  })

  const handleSubmit = (event: React.FormEvent<HTMLFormElement>): void => {
    event.preventDefault()
    if (create.isPending) {
      return
    }
    setFormError(null)
    const supplier = supplierName.trim()
    const number = articleNumber.trim()
    const text = description.trim()
    if (supplier.length === 0) {
      setFormError('Enter the supplier name.')
      return
    }
    if (number.length === 0) {
      setFormError('Enter the article number.')
      return
    }
    if (text.length === 0) {
      setFormError('Enter the article description.')
      return
    }
    const parsedPrice = parsePrice(price)
    if (!parsedPrice.valid) {
      setFormError('Unit price must be a non-negative amount with up to four decimals.')
      return
    }
    let parsedPack: number | null = null
    if (packSize.trim().length > 0) {
      if (!INTEGER_RE.test(packSize.trim())) {
        setFormError('Pack size must be a whole number.')
        return
      }
      parsedPack = Number.parseInt(packSize.trim(), 10)
      if (parsedPack <= 0 || parsedPack > 1_000_000) {
        setFormError('Pack size must be between 1 and 1,000,000.')
        return
      }
    }
    create.mutate({
      supplier_name: supplier,
      article_number: number,
      description: text,
      ...(parsedPrice.value !== null ? { unit_price_net: parsedPrice.value } : {}),
      ...(parsedPack !== null ? { pack_size: parsedPack } : {}),
      ...(unit !== '' ? { unit } : {}),
    })
  }

  return (
    <Dialog open onOpenChange={(open) => (!open ? onClose() : undefined)}>
      <DialogContent className="max-h-[92vh] overflow-y-auto sm:max-w-2xl">
        <form noValidate className="space-y-4" onSubmit={handleSubmit}>
          <DialogHeader>
            <DialogTitle>New catalogue article</DialogTitle>
            <DialogDescription>
              Add a supplier article to the matching catalogue. An embedding is generated
              automatically so the article participates in semantic matching.
            </DialogDescription>
          </DialogHeader>

          {formError !== null ? (
            <p
              role="alert"
              className="rounded-md border border-destructive/40 bg-destructive/10 p-3 text-xs text-destructive"
            >
              {formError}
            </p>
          ) : null}

          <div className="grid gap-3 sm:grid-cols-2">
            <div className="space-y-1">
              <Label htmlFor="catalog-create-supplier">Supplier</Label>
              <Input
                id="catalog-create-supplier"
                value={supplierName}
                onChange={(event) => setSupplierName(event.target.value)}
                disabled={create.isPending}
              />
            </div>
            <div className="space-y-1">
              <Label htmlFor="catalog-create-article">Article number</Label>
              <Input
                id="catalog-create-article"
                value={articleNumber}
                onChange={(event) => setArticleNumber(event.target.value)}
                disabled={create.isPending}
              />
            </div>
            <div className="space-y-1 sm:col-span-2">
              <Label htmlFor="catalog-create-description">Description</Label>
              <Input
                id="catalog-create-description"
                value={description}
                onChange={(event) => setDescription(event.target.value)}
                disabled={create.isPending}
              />
            </div>
            <div className="space-y-1">
              <Label htmlFor="catalog-create-price">Unit price net</Label>
              <Input
                id="catalog-create-price"
                inputMode="decimal"
                value={price}
                onChange={(event) => setPrice(event.target.value)}
                disabled={create.isPending}
              />
            </div>
            <div className="space-y-1">
              <Label htmlFor="catalog-create-pack">Pack size</Label>
              <Input
                id="catalog-create-pack"
                inputMode="numeric"
                value={packSize}
                onChange={(event) => setPackSize(event.target.value)}
                disabled={create.isPending}
              />
            </div>
            <div className="space-y-1">
              <Label htmlFor="catalog-create-unit">Unit</Label>
              <Select
                value={unit === '' ? 'none' : unit}
                onValueChange={(value) =>
                  setUnit(value === 'none' ? '' : (value as UnitOfMeasure))
                }
                disabled={create.isPending}
              >
                <SelectTrigger id="catalog-create-unit">
                  <SelectValue placeholder="Not set" />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="none">Not set</SelectItem>
                  {UNITS.map((entry) => (
                    <SelectItem key={entry} value={entry}>
                      {unitLabel(entry)}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
          </div>

          {create.isError ? (
            <p
              role="alert"
              className="rounded-md border border-destructive/40 bg-destructive/5 p-3 text-xs text-destructive"
            >
              {apiErrorMessage(create.error)}
            </p>
          ) : null}

          <DialogFooter>
            <Button type="button" variant="outline" onClick={onClose} disabled={create.isPending}>
              Cancel
            </Button>
            <Button type="submit" disabled={create.isPending}>
              {create.isPending ? <Loader2 className="animate-spin" /> : <Plus />}
              Save article
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}

function CatalogImportDialog({ onClose }: { onClose: () => void }) {
  const queryClient = useQueryClient()
  const fileId = React.useId()
  const fileRef = React.useRef<HTMLInputElement>(null)
  const [file, setFile] = React.useState<File | null>(null)
  const [ignoreOverrides, setIgnoreOverrides] = React.useState(false)
  const [fileError, setFileError] = React.useState<string | null>(null)

  const importMutation = useMutation({
    mutationFn: ({ selected, ignore }: { selected: File; ignore: boolean }) =>
      importCatalog(selected, ignore),
    onSuccess: async (response) => {
      const result = response.imported
      toast.success('Catalogue imported', {
        description: `${result.articles} article(s) · ${result.created} created · ${result.updated} updated`,
      })
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['catalog-articles'] }),
        queryClient.invalidateQueries({ queryKey: ['catalog-overrides'] }),
      ])
      onClose()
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
    if (!/\.(csv|tsv|json|xlsx)$/i.test(selected.name)) {
      setFile(null)
      setFileError('Choose a .csv, .tsv, .json or .xlsx catalogue file.')
      return
    }
    setFile(selected)
  }

  const handleSubmit = (event: React.FormEvent<HTMLFormElement>): void => {
    event.preventDefault()
    if (importMutation.isPending) {
      return
    }
    if (file === null) {
      setFileError('Choose a catalogue file to import.')
      fileRef.current?.focus()
      return
    }
    importMutation.mutate({ selected: file, ignore: ignoreOverrides })
  }

  return (
    <Dialog open onOpenChange={(open) => (!open ? onClose() : undefined)}>
      <DialogContent className="sm:max-w-2xl">
        <form noValidate className="space-y-4" onSubmit={handleSubmit}>
          <DialogHeader>
            <DialogTitle>Import catalogue</DialogTitle>
            <DialogDescription>
              Upload a CSV, TSV, JSON or XLSX catalogue. Rows merge by supplier and article
              number; pinned fields stay protected unless explicitly overwritten, and embeddings
              are generated automatically.
            </DialogDescription>
          </DialogHeader>

          <div className="space-y-1.5">
            <Label htmlFor={fileId}>
              Catalogue file
              <span aria-hidden="true"> *</span>
            </Label>
            <p id={`${fileId}-hint`} className="text-xs text-muted-foreground">
              Accepted formats: .csv, .tsv, .json, .xlsx. Maximum size 5 MB. Required columns:
              supplier, article_number and description.
            </p>
            <Input
              id={fileId}
              ref={fileRef}
              name="file"
              type="file"
              accept=".csv,.tsv,.json,.xlsx,text/csv,application/json,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
              aria-describedby={`${fileId}-hint`}
              aria-invalid={fileError !== null ? true : undefined}
              disabled={importMutation.isPending}
              onChange={handleFileChange}
            />
            {file !== null ? (
              <p className="flex items-center gap-2 text-xs text-muted-foreground">
                <FileUp className="h-3.5 w-3.5" aria-hidden="true" />
                <span className="truncate">{file.name}</span>
              </p>
            ) : null}
            {fileError !== null ? (
              <p role="alert" className="text-xs text-destructive">
                {fileError}
              </p>
            ) : null}
          </div>

          <label className="flex items-start gap-2 text-sm">
            <input
              type="checkbox"
              className="mt-1 h-4 w-4 rounded border-border"
              checked={ignoreOverrides}
              onChange={(event) => setIgnoreOverrides(event.target.checked)}
              disabled={importMutation.isPending}
            />
            <span>
              <span className="font-medium">Overwrite pinned fields</span>
              <span className="block text-xs text-muted-foreground">
                Ignore manual overrides for this import. Leave unchecked to preserve pinned values.
              </span>
            </span>
          </label>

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
            <Button type="button" variant="outline" onClick={onClose} disabled={importMutation.isPending}>
              Cancel
            </Button>
            <Button type="submit" disabled={importMutation.isPending}>
              {importMutation.isPending ? <Loader2 className="animate-spin" /> : <Upload />}
              Import catalogue
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}

export function CatalogArticlesPanel({
  onManageOverride,
}: {
  onManageOverride: (article: CatalogArticle) => void
}) {
  const [supplierInput, setSupplierInput] = React.useState('')
  const [qInput, setQInput] = React.useState('')
  const [filters, setFilters] = React.useState({ supplier: '', q: '' })
  const [page, setPage] = React.useState(0)
  const [createOpen, setCreateOpen] = React.useState(false)
  const [importOpen, setImportOpen] = React.useState(false)

  const offset = page * PAGE_SIZE
  const articles = useQuery({
    queryKey: ['catalog-articles', { filters, offset }],
    queryFn: () =>
      fetchCatalogArticles({
        ...(filters.supplier ? { supplier: filters.supplier } : {}),
        ...(filters.q ? { q: filters.q } : {}),
        limit: PAGE_SIZE,
        offset,
      }),
  })

  const total = articles.data?.count ?? 0
  const rows = articles.data?.articles ?? []
  const pageCount = Math.max(1, Math.ceil(total / PAGE_SIZE))
  const rangeStart = total === 0 ? 0 : offset + 1
  const rangeEnd = offset + rows.length

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-end justify-between gap-2">
        <div>
          <h2 className="text-base font-semibold">Catalogue articles</h2>
          <p className="text-sm text-muted-foreground">
            Browse supplier articles, inspect embeddings and pin fields against imports.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={articles.isFetching}
            onClick={() => void articles.refetch()}
          >
            {articles.isFetching ? <Loader2 className="animate-spin" /> : <RefreshCw />}
            Refresh
          </Button>
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={() => setImportOpen(true)}
          >
            <Upload />
            Import catalogue
          </Button>
          <Button type="button" size="sm" onClick={() => setCreateOpen(true)}>
            <Plus />
            New article
          </Button>
        </div>
      </div>

      <Card>
        <CardContent className="flex flex-wrap items-end gap-3 p-4">
          <form
            className="flex flex-1 flex-wrap items-end gap-2"
            onSubmit={(event) => {
              event.preventDefault()
              setFilters({
                supplier: supplierInput.trim(),
                q: qInput.trim(),
              })
              setPage(0)
            }}
          >
            <div className="min-w-44 flex-1 space-y-1">
              <Label htmlFor="catalog-article-supplier">Supplier</Label>
              <Input
                id="catalog-article-supplier"
                value={supplierInput}
                onChange={(event) => setSupplierInput(event.target.value)}
                placeholder="Filter by supplier"
              />
            </div>
            <div className="min-w-48 flex-1 space-y-1">
              <Label htmlFor="catalog-article-search">Search article</Label>
              <Input
                id="catalog-article-search"
                value={qInput}
                onChange={(event) => setQInput(event.target.value)}
                placeholder="Article number or description"
              />
            </div>
            <Button type="submit" variant="outline" size="sm">
              Apply filters
            </Button>
            {(filters.supplier || filters.q) !== '' ? (
              <Button
                type="button"
                variant="ghost"
                size="sm"
                onClick={() => {
                  setSupplierInput('')
                  setQInput('')
                  setFilters({ supplier: '', q: '' })
                  setPage(0)
                }}
              >
                Clear
              </Button>
            ) : null}
          </form>
          <Badge variant="secondary" className="mb-0.5">
            {total.toLocaleString('de-DE')} article(s)
          </Badge>
        </CardContent>
      </Card>

      {articles.isLoading ? (
        <Card>
          <CardContent className="space-y-3 p-5">
            {Array.from({ length: 4 }, (_, index) => (
              <Skeleton key={index} className="h-10 w-full" />
            ))}
          </CardContent>
        </Card>
      ) : articles.isError ? (
        <Card>
          <CardContent className="flex flex-col items-center gap-3 p-10 text-center">
            <AlertTriangle className="h-6 w-6 text-destructive" />
            <div>
              <p className="text-sm font-medium">Could not load catalogue articles</p>
              <p className="text-xs text-muted-foreground">{apiErrorMessage(articles.error)}</p>
            </div>
            <Button variant="outline" size="sm" onClick={() => void articles.refetch()}>
              <RefreshCw />
              Retry
            </Button>
          </CardContent>
        </Card>
      ) : rows.length === 0 ? (
        <EmptyState
          icon={FileUp}
          title="No catalogue articles"
          description="Import a supplier catalogue or create the first article for semantic matching."
        />
      ) : (
        <Card>
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Supplier / article</TableHead>
                <TableHead>Description</TableHead>
                <TableHead>Attributes</TableHead>
                <TableHead className="text-right">Price / pack</TableHead>
                <TableHead>Embedding</TableHead>
                <TableHead>Pinned</TableHead>
                <TableHead className="text-right">Actions</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {rows.map((article) => (
                <TableRow key={article.id}>
                  <TableCell>
                    <div className="text-sm font-medium">
                      {article.supplier_name ?? 'Unassigned supplier'}
                    </div>
                    <div className="font-mono text-xs text-muted-foreground">
                      {article.article_number}
                    </div>
                  </TableCell>
                  <TableCell className="max-w-80">
                    <div className="text-sm">{article.description}</div>
                    <div className="text-[11px] text-muted-foreground">
                      Updated {formatDateTime(article.updated_at)}
                    </div>
                  </TableCell>
                  <TableCell className="text-xs text-muted-foreground">
                    <div className="flex flex-wrap gap-1">
                      {article.material ? (
                        <Badge variant="outline">{titleCase(article.material)}</Badge>
                      ) : null}
                      {article.color ? (
                        <Badge variant="outline">{titleCase(article.color)}</Badge>
                      ) : null}
                      {article.glove_size !== 'NOT_APPLICABLE' ? (
                        <Badge variant="outline">Gr. {article.glove_size}</Badge>
                      ) : null}
                      {article.unit ? (
                        <Badge variant="outline">{unitLabel(article.unit)}</Badge>
                      ) : null}
                    </div>
                  </TableCell>
                  <TableCell className="whitespace-nowrap text-right text-sm">
                    <div>
                      {article.unit_price_net !== null
                        ? formatCurrency(article.unit_price_net)
                        : '—'}
                    </div>
                    <div className="text-[11px] text-muted-foreground">
                      {article.pack_size !== null ? `${article.pack_size} / pack` : 'No pack size'}
                    </div>
                  </TableCell>
                  <TableCell>
                    {article.has_embedding ? (
                      <Badge variant="secondary">
                        {article.embedding_model ?? 'Embedded'}
                      </Badge>
                    ) : (
                      <Badge variant="warning">No embedding</Badge>
                    )}
                  </TableCell>
                  <TableCell>
                    {article.manual_overrides.length > 0 ? (
                      <div className="flex max-w-56 flex-wrap gap-1">
                        {article.manual_overrides.map((field) => (
                          <Badge key={field} variant="secondary" className="font-mono text-[10px]">
                            {field}
                          </Badge>
                        ))}
                      </div>
                    ) : (
                      <span className="text-xs text-muted-foreground">—</span>
                    )}
                  </TableCell>
                  <TableCell className="text-right">
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      aria-label={`Manage pins for ${article.article_number}`}
                      onClick={() => onManageOverride(article)}
                    >
                      Manage pins
                    </Button>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </Card>
      )}

      <div className="flex flex-wrap items-center justify-between gap-3">
        <p className="text-xs text-muted-foreground">
          {total === 0 ? 'No results' : `Showing ${rangeStart}–${rangeEnd} of ${total}`}
        </p>
        <div className="flex items-center gap-2">
          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={page === 0 || articles.isFetching}
            onClick={() => setPage((current) => Math.max(0, current - 1))}
          >
            <ChevronLeft />
            Previous
          </Button>
          <span className="text-xs text-muted-foreground">
            Page {page + 1} of {pageCount}
          </span>
          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={page + 1 >= pageCount || articles.isFetching}
            onClick={() => setPage((current) => current + 1)}
          >
            Next
            <ChevronRight />
          </Button>
        </div>
      </div>

      {createOpen ? <CatalogArticleCreateDialog onClose={() => setCreateOpen(false)} /> : null}
      {importOpen ? <CatalogImportDialog onClose={() => setImportOpen(false)} /> : null}
    </div>
  )
}

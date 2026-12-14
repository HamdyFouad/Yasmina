import * as React from 'react'
import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Building2, FileSpreadsheet, Pencil, Plus, Search, X } from 'lucide-react'
import { toast } from 'sonner'

import { EmptyState } from '@/components/empty-state'
import { ExportMenu } from '@/components/export-menu'
import { PageHeader } from '@/components/page-header'
import { StatusBadge } from '@/components/status-badge'
import { TablePagination } from '@/components/table-pagination'
import { Button } from '@/components/ui/button'
import { Card, CardContent } from '@/components/ui/card'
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
import { DeactivateDialog } from '@/features/master-data/deactivate-dialog'
import { SupplierDialog } from '@/features/master-data/supplier-dialog'
import { SupplierImportDialog } from '@/features/master-data/supplier-import-dialog'
import { useAuth } from '@/features/auth/auth-context'
import { apiErrorMessage } from '@/lib/api-error'
import { downloadExport } from '@/lib/export-download'
import type { ExportFormat } from '@/lib/export-download'
import {
  deactivateSupplier,
  fetchSupplierFacets,
  fetchSuppliers,
} from '@/lib/master-data-api'
import { categoryLabel } from '@/lib/supplier-categories'
import type { Supplier } from '@/types/domain'

const PAGE_SIZE = 20

const RELATIONSHIP_LABELS: Record<
  NonNullable<Supplier['relationship_type']>,
  string
> = {
  subcontracting_partner: 'Subcontracting partner',
  supplier: 'Supplier',
  competitor: 'Competitor',
}

export function SuppliersPage() {
  const { hasRole } = useAuth()
  const canWrite = hasRole('admin')
  const queryClient = useQueryClient()
  const [search, setSearch] = React.useState('')
  const deferredSearch = React.useDeferredValue(search)
  const [activeFilter, setActiveFilter] = React.useState<'all' | 'active' | 'inactive'>('all')
  const [countryCode, setCountryCode] = React.useState('')
  const [category, setCategory] = React.useState('')
  const [page, setPage] = React.useState(0)
  const [editing, setEditing] = React.useState<Supplier | null | undefined>(undefined)
  const [deactivating, setDeactivating] = React.useState<Supplier | null>(null)
  const [importOpen, setImportOpen] = React.useState(false)
  const captionId = React.useId()

  const active = activeFilter === 'all' ? undefined : activeFilter === 'active'
  const handleExport = (format: ExportFormat): Promise<void> =>
    downloadExport(
      '/suppliers/export',
      {
        active,
        search: deferredSearch.trim(),
        country_code: countryCode,
        category: category || undefined,
      },
      format,
      'yasmina-suppliers',
    )
  const facets = useQuery({
    queryKey: ['master-data', 'supplier-facets'],
    queryFn: fetchSupplierFacets,
    staleTime: 60_000,
  })
  const suppliersQuery = useQuery({
    queryKey: [
      'master-data',
      'suppliers',
      { page, deferredSearch, active, countryCode, category },
    ],
    queryFn: () =>
      fetchSuppliers({
        ...(active !== undefined ? { active } : {}),
        search: deferredSearch.trim(),
        ...(countryCode ? { countryCode } : {}),
        ...(category ? { categories: [category] } : {}),
        limit: PAGE_SIZE,
        offset: page * PAGE_SIZE,
      }),
    placeholderData: keepPreviousData,
  })

  const deactivate = useMutation({
    mutationFn: (supplier: Supplier) => deactivateSupplier(supplier.id),
    onSuccess: async (supplier) => {
      toast.success('Supplier deactivated', { description: supplier.name })
      setDeactivating(null)
      if (suppliers.length === 1 && page > 0) {
        setPage((current) => Math.max(0, current - 1))
      }
      await queryClient.invalidateQueries({ queryKey: ['master-data', 'suppliers'] })
      await queryClient.invalidateQueries({ queryKey: ['master-data', 'supplier-facets'] })
    },
  })

  const suppliers = suppliersQuery.data?.suppliers ?? []
  const total = suppliersQuery.data?.count ?? 0
  const clearFilters = (): void => {
    setSearch('')
    setActiveFilter('all')
    setCountryCode('')
    setCategory('')
    setPage(0)
  }
  const filterChips: { key: string; label: string; onClear: () => void }[] = []
  if (search.trim().length > 0) {
    filterChips.push({
      key: 'search',
      label: `Search: ${search.trim()}`,
      onClear: () => {
        setSearch('')
        setPage(0)
      },
    })
  }
  if (activeFilter !== 'all') {
    filterChips.push({
      key: 'status',
      label: `Status: ${activeFilter === 'active' ? 'Active' : 'Inactive'}`,
      onClear: () => {
        setActiveFilter('all')
        setPage(0)
      },
    })
  }
  if (countryCode) {
    filterChips.push({
      key: 'country',
      label: `Country: ${countryCode}`,
      onClear: () => {
        setCountryCode('')
        setPage(0)
      },
    })
  }
  if (category) {
    filterChips.push({
      key: 'category',
      label: `Category: ${categoryLabel(category)}`,
      onClear: () => {
        setCategory('')
        setPage(0)
      },
    })
  }

  return (
    <div className="space-y-6">
      <PageHeader
        title="Suppliers"
        description="Supplier directory, contacts, commercial terms and RFQ address-book defaults."
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <ExportMenu onExport={handleExport} />
            {canWrite ? (
              <>
                <Button type="button" variant="outline" size="sm" onClick={() => setImportOpen(true)}>
                  <FileSpreadsheet />
                  Import Excel
                </Button>
                <Button type="button" size="sm" onClick={() => setEditing(null)}>
                  <Plus />
                  Create supplier
                </Button>
              </>
            ) : null}
          </div>
        }
      />

      <div className="flex flex-wrap items-end gap-3">
        <div className="space-y-1">
          <Label htmlFor="supplier-search">Search</Label>
          <div className="relative">
            <Search
              className="pointer-events-none absolute left-2.5 top-2.5 h-4 w-4 text-muted-foreground"
              aria-hidden="true"
            />
            <Input
              id="supplier-search"
              value={search}
              onChange={(event) => {
                setSearch(event.target.value)
                setPage(0)
              }}
              placeholder="Name, legal name or e-mail"
              className="w-72 pl-8"
            />
          </div>
        </div>
        <div className="space-y-1">
          <Label htmlFor="supplier-active-filter">Status</Label>
          <Select
            value={activeFilter}
            onValueChange={(value) => {
              setActiveFilter(value as 'all' | 'active' | 'inactive')
              setPage(0)
            }}
          >
            <SelectTrigger id="supplier-active-filter" className="w-40">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="all">All suppliers</SelectItem>
              <SelectItem value="active">Active</SelectItem>
              <SelectItem value="inactive">Inactive</SelectItem>
            </SelectContent>
          </Select>
        </div>
        <div className="space-y-1">
          <Label htmlFor="supplier-country-filter">Country</Label>
          <Select
            value={countryCode || 'all'}
            onValueChange={(value) => {
              setCountryCode(value === 'all' ? '' : value)
              setPage(0)
            }}
          >
            <SelectTrigger id="supplier-country-filter" className="w-48">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="all">All countries</SelectItem>
              {(facets.data?.countries ?? []).map((country) => (
                <SelectItem key={country.country_code} value={country.country_code}>
                  {country.country_code} ({country.count.toLocaleString('de-DE')})
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>
        <div className="space-y-1">
          <Label htmlFor="supplier-category-filter">Product category</Label>
          <Select
            value={category || 'all'}
            onValueChange={(value) => {
              setCategory(value === 'all' ? '' : value)
              setPage(0)
            }}
          >
            <SelectTrigger id="supplier-category-filter" className="w-52">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="all">All categories</SelectItem>
              {(facets.data?.categories ?? []).map((item) => (
                <SelectItem key={item.category} value={item.category}>
                  {categoryLabel(item.category)} ({item.count.toLocaleString('de-DE')})
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>
        <p className="ml-auto text-xs text-muted-foreground" aria-live="polite">
          {total.toLocaleString('de-DE')} supplier(s)
        </p>
      </div>

      {filterChips.length > 0 ? (
        <div className="flex flex-wrap items-center gap-2" aria-label="Active supplier filters">
          <span className="text-xs font-medium text-muted-foreground">Active filters:</span>
          {filterChips.map((chip) => (
            <span
              key={chip.key}
              className="inline-flex items-center gap-1 rounded-full border border-border bg-muted/50 py-1 pl-3 pr-1 text-xs"
            >
              {chip.label}
              <Button
                type="button"
                variant="ghost"
                size="icon"
                className="h-6 w-6 rounded-full"
                aria-label={`Remove filter ${chip.label}`}
                onClick={chip.onClear}
              >
                <X className="h-3 w-3" />
              </Button>
            </span>
          ))}
          <Button type="button" variant="ghost" size="sm" onClick={clearFilters}>
            Clear filters
          </Button>
        </div>
      ) : null}

      {suppliersQuery.isLoading ? (
        <Card>
          <CardContent className="space-y-3 p-5">
            {Array.from({ length: 5 }, (_, index) => (
              <Skeleton key={index} className="h-10 w-full" />
            ))}
          </CardContent>
        </Card>
      ) : suppliersQuery.isError ? (
        <Card>
          <CardContent role="alert" className="p-5 text-sm text-destructive">
            {apiErrorMessage(suppliersQuery.error)}
          </CardContent>
        </Card>
      ) : suppliers.length === 0 ? (
        <EmptyState
          icon={Building2}
          title="No suppliers found"
          description="Create a supplier or adjust the search/status filter."
        />
      ) : (
        <Card>
          <div
            role="region"
            aria-labelledby={captionId}
            tabIndex={0}
            className="stacked-table max-h-[62vh] overflow-auto focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:ring-2 focus-visible:ring-ring"
          >
            <table className="w-full min-w-[1040px] border-collapse text-sm">
              <caption id={captionId} className="sr-only">
                Suppliers with primary contact, location, product categories, terms, status and
                actions
              </caption>
              <thead className="sticky top-0 z-10 bg-card shadow-sm">
                <tr className="border-b border-border">
                  {[
                    'Supplier',
                    'Primary contact',
                    'Location',
                    'Categories',
                    'Terms',
                    'Status',
                    ...(canWrite ? ['Actions'] : []),
                  ].map(
                    (label) => (
                      <th
                        key={label}
                        scope="col"
                        className={`h-10 px-3 text-xs font-medium uppercase tracking-wide text-muted-foreground ${
                          label === 'Actions' ? 'text-right' : 'text-left'
                        }`}
                      >
                        {label}
                      </th>
                    ),
                  )}
                </tr>
              </thead>
              <tbody>
                {suppliers.map((supplier) => (
                  <tr key={supplier.id} className="border-b border-border last:border-0 hover:bg-muted/50">
                    <th scope="row" className="max-w-72 px-3 py-3 text-left align-top">
                      <span className="block font-medium">{supplier.name}</span>
                      {supplier.legal_name ? (
                        <span className="block text-xs text-muted-foreground">
                          {supplier.legal_name}
                        </span>
                      ) : null}
                      {supplier.email ? (
                        <span className="block text-xs text-muted-foreground">
                          {supplier.email}
                        </span>
                      ) : null}
                      {supplier.website ? (
                        <span className="block truncate text-xs text-muted-foreground">
                          {supplier.website.replace(/^https?:\/\//, '')}
                        </span>
                      ) : null}
                      {supplier.relationship_type ? (
                        <span className="mt-1 inline-block rounded-full border border-primary/30 bg-primary/10 px-2 py-0.5 text-[11px] font-medium text-primary">
                          {RELATIONSHIP_LABELS[supplier.relationship_type]}
                        </span>
                      ) : null}
                    </th>
                    <td data-label="Primary contact" className="px-3 py-3 align-top">
                      {supplier.primary_contact_name ?? '—'}
                      {supplier.primary_contact_email ? (
                        <span className="block text-xs text-muted-foreground">
                          {supplier.primary_contact_email}
                        </span>
                      ) : null}
                      <span className="mt-1 block text-[11px] text-muted-foreground">
                        {supplier.contact_count} contact(s)
                      </span>
                    </td>
                    <td data-label="Location" className="px-3 py-3 align-top">
                      {supplier.city ? `${supplier.city}, ${supplier.country_code}` : supplier.country_code}
                    </td>
                    <td data-label="Categories" className="max-w-64 px-3 py-3 align-top">
                      {supplier.product_categories.length > 0 ? (
                        <div className="flex flex-wrap gap-1">
                          {supplier.product_categories.map((item) => (
                            <span
                              key={item}
                              className="rounded-full border border-border bg-muted/60 px-2 py-0.5 text-[11px] font-medium text-muted-foreground"
                            >
                              {categoryLabel(item)}
                            </span>
                          ))}
                        </div>
                      ) : (
                        <span className="text-xs text-muted-foreground">—</span>
                      )}
                    </td>
                    <td data-label="Terms" className="max-w-64 px-3 py-3 align-top text-xs">
                      {supplier.payment_terms ?? '—'}
                      <span className="mt-1 block text-[11px] text-muted-foreground">
                        {supplier.delivery_days !== null
                          ? `${supplier.delivery_days} delivery day(s)`
                          : 'No delivery time'}
                      </span>
                    </td>
                    <td data-label="Status" className="px-3 py-3 align-top">
                      <StatusBadge status={supplier.is_active ? 'ACTIVE' : 'INACTIVE'} />
                    </td>
                    {canWrite ? (
                      <td data-label="Actions" className="whitespace-nowrap px-3 py-3 text-right align-top">
                        <div className="flex flex-wrap justify-end gap-1">
                          <Button
                            type="button"
                            variant="outline"
                            size="sm"
                            aria-label={`Edit supplier ${supplier.name}`}
                            onClick={() => setEditing(supplier)}
                          >
                            <Pencil />
                            Edit
                          </Button>
                          {supplier.is_active ? (
                            <Button
                              type="button"
                              variant="ghost"
                              size="sm"
                              aria-label={`Deactivate supplier ${supplier.name}`}
                              onClick={() => setDeactivating(supplier)}
                            >
                              Deactivate
                            </Button>
                          ) : null}
                        </div>
                      </td>
                    ) : null}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Card>
      )}

      <TablePagination
        label="suppliers"
        total={total}
        page={page}
        pageSize={PAGE_SIZE}
        shown={suppliers.length}
        isFetching={suppliersQuery.isFetching}
        onPageChange={setPage}
      />

      {canWrite && editing !== undefined ? (
        <SupplierDialog
          supplier={editing}
          categorySuggestions={(facets.data?.categories ?? []).map((item) => item.category)}
          onClose={() => setEditing(undefined)}
        />
      ) : null}
      {canWrite && importOpen ? (
        <SupplierImportDialog onClose={() => setImportOpen(false)} />
      ) : null}
      {canWrite && deactivating !== null ? (
        <DeactivateDialog
          title={`Deactivate ${deactivating.name}?`}
          description="The supplier remains in historical quotes but is hidden from active RFQ selection."
          isPending={deactivate.isPending}
          error={deactivate.error}
          onClose={() => setDeactivating(null)}
          onConfirm={() => deactivate.mutate(deactivating)}
        />
      ) : null}
    </div>
  )
}

import * as React from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Loader2, Plus, RefreshCw, Trash2 } from 'lucide-react'
import { toast } from 'sonner'

import { Badge } from '@/components/ui/badge'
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
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import { Textarea } from '@/components/ui/textarea'
import {
  SOURCE_STATUS_LABELS,
  TYPE_LABELS,
  sourceTone,
} from '@/features/private-purchases/labels'
import { apiErrorMessage } from '@/lib/api-error'
import { BUNDESLAENDER } from '@/lib/bundeslaender'
import {
  createPrivateSource,
  deletePrivateSource,
  fetchPrivateSources,
  fetchPrivateSourcesNow,
  setPrivateSourceEnabled,
  type PrivateSourceInput,
} from '@/lib/private-purchases-api'
import { fetchCpvCategories } from '@/lib/tenders-api'
import type { PrivateSource } from '@/types/private-purchases'

const RECORD_TYPES: { value: PrivateSource['record_type']; label: string }[] = [
  { value: 'corporate_buyer_portal', label: 'Corporate buyer portal' },
  { value: 'private_rfp', label: 'Private RFP / tender page' },
  { value: 'private_supplier', label: 'Private supplier / B2B marketplace' },
]

function splitCodes(value: string): string[] {
  return value
    .split(/[;,|]+/)
    .map((token) => token.trim())
    .filter((token) => token.length > 0)
}

export function PrivateSourceDialog({ onClose }: { onClose: () => void }) {
  const queryClient = useQueryClient()
  const urlId = React.useId()
  const nameId = React.useId()
  const typeId = React.useId()
  const stateId = React.useId()
  const codesId = React.useId()
  const notesId = React.useId()
  const listId = React.useId()

  const [url, setUrl] = React.useState('')
  const [name, setName] = React.useState('')
  const [recordType, setRecordType] = React.useState<PrivateSource['record_type']>(
    'corporate_buyer_portal',
  )
  const [categories, setCategories] = React.useState<string[]>([])
  const [codes, setCodes] = React.useState('')
  const [bundesland, setBundesland] = React.useState('')
  const [notes, setNotes] = React.useState('')
  const [formError, setFormError] = React.useState<string | null>(null)

  const categoriesQuery = useQuery({
    queryKey: ['tenders', 'cpv-categories'],
    queryFn: fetchCpvCategories,
    staleTime: 300_000,
  })
  const sourcesQuery = useQuery({
    queryKey: ['private-purchases', 'sources'],
    queryFn: fetchPrivateSources,
  })

  const refresh = async (): Promise<void> => {
    await queryClient.invalidateQueries({ queryKey: ['private-purchases'] })
  }

  const createSource = useMutation({
    mutationFn: (input: PrivateSourceInput) => createPrivateSource(input),
    onSuccess: async (source) => {
      setFormError(null)
      setUrl('')
      setName('')
      setSelectedCategories([])
      setCodes('')
      setNotes('')
      toast.success('Private source added', { description: source.url })
      await refresh()
    },
    onError: (error) => {
      setFormError(apiErrorMessage(error))
    },
  })

  const toggleSource = useMutation({
    mutationFn: ({ id, enabled }: { id: string; enabled: boolean }) =>
      setPrivateSourceEnabled(id, enabled),
    onSuccess: async (source) => {
      toast.success(source.enabled ? 'Source enabled' : 'Source paused', {
        description: source.name,
      })
      await refresh()
    },
    onError: (error) => {
      toast.error('Could not update the source', { description: apiErrorMessage(error) })
    },
  })

  const removeSource = useMutation({
    mutationFn: (id: string) => deletePrivateSource(id),
    onSuccess: async () => {
      toast.success('Source removed', { description: 'Fetched leads were kept.' })
      await refresh()
    },
    onError: (error) => {
      toast.error('Could not remove the source', { description: apiErrorMessage(error) })
    },
  })

  const fetchNow = useMutation({
    mutationFn: (sourceId: string | null) =>
      fetchPrivateSourcesNow(sourceId === null ? [] : [sourceId]),
    onSuccess: async (result) => {
      if (result.errors.length > 0) {
        toast.error('Source fetch finished with issues', {
          description: result.errors.slice(0, 2).join(' · '),
        })
      } else if (result.count === 0) {
        toast.warning('No enabled sources to fetch', {
          description: 'Add a source URL or enable an existing one first.',
        })
      } else {
        toast.success('Private sources fetched', {
          description: `${result.fetched} page(s): ${result.inserted} new, ${result.updated} updated.`,
        })
      }
      await refresh()
    },
    onError: (error) => {
      toast.error('Source fetch failed', { description: apiErrorMessage(error) })
    },
  })

  const setSelectedCategories = (next: string[]): void => {
    setCategories(next)
  }

  const toggleCategory = (slug: string): void => {
    setCategories((current) =>
      current.includes(slug) ? current.filter((value) => value !== slug) : [...current, slug],
    )
  }

  const handleSubmit = (event: React.FormEvent<HTMLFormElement>): void => {
    event.preventDefault()
    if (createSource.isPending) return
    const target = url.trim()
    if (!target) {
      setFormError('Enter the private portal, RFQ page or supplier URL.')
      return
    }
    try {
      // Accept "example.com/rfq" as well as a full URL; the API validates again.
      new URL(target.includes('://') ? target : `https://${target}`)
    } catch {
      setFormError('Enter a valid http(s) URL, for example https://buyer.example/rfq.')
      return
    }
    setFormError(null)
    createSource.mutate({
      url: target,
      recordType,
      name: name.trim() || null,
      categories,
      codes: splitCodes(codes),
      bundesland: bundesland || null,
      notes: notes.trim() || null,
    })
  }

  const sources = sourcesQuery.data?.sources ?? []
  const categoryOptions = categoriesQuery.data?.categories ?? []

  return (
    <Dialog open onOpenChange={(open) => (!open ? onClose() : undefined)}>
      <DialogContent className="sm:max-w-3xl">
        <DialogHeader>
          <DialogTitle>Private sector sources</DialogTitle>
          <DialogDescription>
            Add private portals, RFQ pages or supplier URLs and fetch their open opportunities
            directly. Fetching honours robots.txt, per-host rate limits and per-source error
            isolation; stored leads are never deleted.
          </DialogDescription>
        </DialogHeader>

        <div className="max-h-[70vh] space-y-5 overflow-y-auto pr-1">
          <form noValidate className="space-y-4" onSubmit={handleSubmit}>
            <h3 className="text-sm font-semibold">Add source URL</h3>

            <div className="space-y-1.5">
              <Label htmlFor={urlId}>
                Source URL
                <span aria-hidden="true"> *</span>
              </Label>
              <p id={`${urlId}-hint`} className="text-xs text-muted-foreground">
                Public http(s) URL only. Loopback/private hosts and public-sector procurement
                portals (Tenders module) are rejected.
              </p>
              <Input
                id={urlId}
                name="url"
                type="url"
                inputMode="url"
                autoFocus
                required
                placeholder="https://buyer.example/lieferantenportal"
                value={url}
                aria-describedby={`${urlId}-hint`}
                aria-invalid={formError !== null ? true : undefined}
                disabled={createSource.isPending}
                onChange={(event) => setUrl(event.target.value)}
              />
            </div>

            <div className="grid gap-3 sm:grid-cols-2">
              <div className="space-y-1.5">
                <Label htmlFor={nameId}>Label (optional)</Label>
                <Input
                  id={nameId}
                  name="name"
                  maxLength={256}
                  placeholder="Derived from the domain when empty"
                  value={name}
                  disabled={createSource.isPending}
                  onChange={(event) => setName(event.target.value)}
                />
              </div>
              <div className="space-y-1.5">
                <Label htmlFor={typeId}>Record type</Label>
                <Select
                  value={recordType}
                  onValueChange={(value) =>
                    setRecordType(value as PrivateSource['record_type'])
                  }
                  disabled={createSource.isPending}
                >
                  <SelectTrigger id={typeId}>
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    {RECORD_TYPES.map((option) => (
                      <SelectItem key={option.value} value={option.value}>
                        {option.label}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>
            </div>

            <fieldset className="space-y-1.5">
              <legend className="text-sm font-medium">CPV categories (optional)</legend>
              <p className="text-xs text-muted-foreground">
                Tags from the shared 7-category registry; they are merged with the CPV codes found
                on the fetched pages.
              </p>
              <div className="flex flex-wrap gap-x-4 gap-y-1">
                {categoryOptions.map((category) => (
                  <label
                    key={category.slug}
                    className="flex min-h-9 cursor-pointer items-center gap-2 text-sm"
                  >
                    <input
                      type="checkbox"
                      className="size-4 shrink-0 cursor-pointer accent-primary"
                      checked={categories.includes(category.slug)}
                      disabled={createSource.isPending}
                      onChange={() => toggleCategory(category.slug)}
                    />
                    <span>{category.label_en}</span>
                  </label>
                ))}
              </div>
            </fieldset>

            <div className="grid gap-3 sm:grid-cols-2">
              <div className="space-y-1.5">
                <Label htmlFor={codesId}>CPV codes (optional)</Label>
                <Input
                  id={codesId}
                  name="codes"
                  placeholder="19640000; 19521000"
                  value={codes}
                  disabled={createSource.isPending}
                  onChange={(event) => setCodes(event.target.value)}
                />
              </div>
              <div className="space-y-1.5">
                <Label htmlFor={stateId}>Bundesland (optional)</Label>
                <Select
                  value={bundesland || 'ALL'}
                  onValueChange={(value) => setBundesland(value === 'ALL' ? '' : value)}
                  disabled={createSource.isPending}
                >
                  <SelectTrigger id={stateId}>
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="ALL">Any region</SelectItem>
                    {BUNDESLAENDER.map((state) => (
                      <SelectItem key={state} value={state}>
                        {state}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>
            </div>

            <div className="space-y-1.5">
              <Label htmlFor={notesId}>Notes (optional)</Label>
              <Textarea
                id={notesId}
                name="notes"
                rows={2}
                maxLength={2000}
                placeholder="e.g. Supplier onboarding portal for packaging films"
                value={notes}
                disabled={createSource.isPending}
                onChange={(event) => setNotes(event.target.value)}
              />
            </div>

            {formError !== null ? (
              <p role="alert" className="text-xs text-destructive">
                {formError}
              </p>
            ) : null}

            <div className="flex justify-end">
              <Button type="submit" size="sm" disabled={createSource.isPending}>
                {createSource.isPending ? (
                  <Loader2 className="motion-safe:animate-spin" />
                ) : (
                  <Plus />
                )}
                Add source
              </Button>
            </div>
          </form>

          <section aria-labelledby={listId} className="space-y-2 border-t border-border pt-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h3 id={listId} className="text-sm font-semibold">
                Registered sources ({sources.length})
              </h3>
              <Button
                type="button"
                size="sm"
                variant="outline"
                disabled={fetchNow.isPending || (sourcesQuery.data?.enabled ?? 0) === 0}
                onClick={() => fetchNow.mutate(null)}
              >
                {fetchNow.isPending ? (
                  <Loader2 className="motion-safe:animate-spin" />
                ) : (
                  <RefreshCw />
                )}
                Fetch all enabled
              </Button>
            </div>

            {sourcesQuery.isLoading ? (
              <p className="flex items-center gap-2 text-xs text-muted-foreground">
                <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
                Loading sources…
              </p>
            ) : null}
            {sourcesQuery.isError ? (
              <p role="alert" className="text-xs text-destructive">
                {apiErrorMessage(sourcesQuery.error)}
              </p>
            ) : null}
            {!sourcesQuery.isLoading && sources.length === 0 ? (
              <p className="text-xs text-muted-foreground">
                No custom sources yet. Add a buyer portal or RFQ page above to fetch it directly.
              </p>
            ) : null}

            <ul className="space-y-2">
              {sources.map((source) => (
                <li key={source.id} className="rounded-md border border-border p-3">
                  <div className="flex flex-wrap items-start justify-between gap-2">
                    <div className="min-w-0 space-y-1">
                      <p className="truncate text-sm font-medium">{source.name}</p>
                      <p className="truncate text-xs text-muted-foreground">{source.url}</p>
                      <div className="flex flex-wrap items-center gap-1.5">
                        <Badge variant="outline">{TYPE_LABELS[source.record_type]}</Badge>
                        <Badge variant={sourceTone(source.status)}>
                          {SOURCE_STATUS_LABELS[source.status]}
                        </Badge>
                        <Badge variant="secondary">
                          {source.opportunity_count.toLocaleString('de-DE')} lead(s)
                        </Badge>
                        {source.bundesland ? (
                          <Badge variant="outline">{source.bundesland}</Badge>
                        ) : null}
                        {source.enabled ? null : <Badge variant="secondary">Paused</Badge>}
                      </div>
                      {source.last_error !== null ? (
                        <p className="line-clamp-2 text-xs text-warning">{source.last_error}</p>
                      ) : null}
                    </div>
                    <div className="flex flex-wrap gap-1.5">
                      <Button
                        type="button"
                        size="sm"
                        variant="outline"
                        aria-label={`${source.enabled ? 'Pause' : 'Enable'} ${source.name}`}
                        disabled={toggleSource.isPending}
                        onClick={() =>
                          toggleSource.mutate({
                            id: source.id,
                            enabled: !source.enabled,
                          })
                        }
                      >
                        {source.enabled ? 'Pause' : 'Enable'}
                      </Button>
                      <Button
                        type="button"
                        size="sm"
                        variant="outline"
                        aria-label={`Fetch now ${source.name}`}
                        disabled={fetchNow.isPending || !source.enabled}
                        onClick={() => fetchNow.mutate(source.id)}
                      >
                        <RefreshCw aria-hidden="true" />
                        Fetch now
                      </Button>
                      <Button
                        type="button"
                        size="sm"
                        variant="ghost"
                        aria-label={`Remove ${source.name}`}
                        disabled={removeSource.isPending}
                        onClick={() => removeSource.mutate(source.id)}
                      >
                        <Trash2 aria-hidden="true" />
                      </Button>
                    </div>
                  </div>
                </li>
              ))}
            </ul>
          </section>
        </div>

        <DialogFooter>
          <Button type="button" onClick={onClose}>
            Done
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

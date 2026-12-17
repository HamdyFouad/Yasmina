import * as React from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { AlertTriangle, Loader2, Plus, RefreshCw, Save, Target, X } from 'lucide-react'
import { toast } from 'sonner'

import { PageHeader } from '@/components/page-header'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Skeleton } from '@/components/ui/skeleton'
import { Textarea } from '@/components/ui/textarea'
import { useAuth } from '@/features/auth/auth-context'
import { apiErrorMessage } from '@/lib/api-error'
import {
  type CompanyProfileInput,
  fetchCompanyProfile,
  updateCompanyProfile,
} from '@/lib/company-profile-api'
import { fetchCpvCategories, qualifyTenderBatch } from '@/lib/tenders-api'
import { cn } from '@/lib/utils'
import type { CompanyProfile, CompanyStage } from '@/types/domain'

const STAGES: { value: CompanyStage; label: string; description: string }[] = [
  {
    value: 'startup',
    label: 'Startup',
    description: 'New company, few or no public-sector references.',
  },
  {
    value: 'growing',
    label: 'Growing',
    description: 'Established delivery capability and first public references.',
  },
  {
    value: 'established',
    label: 'Established',
    description: 'Long track record, public references and full certifications.',
  },
]

const PRESETS: Record<CompanyStage, Partial<CompanyProfileInput>> = {
  startup: {
    years_in_operation: 0,
    has_public_sector_references: false,
    reference_count: 0,
    annual_revenue_eur: null,
    max_contract_value_eur: null,
  },
  growing: {
    years_in_operation: 3,
    has_public_sector_references: true,
    reference_count: 2,
    annual_revenue_eur: '1500000.00',
    max_contract_value_eur: '750000.00',
  },
  established: {
    years_in_operation: 10,
    has_public_sector_references: true,
    reference_count: 5,
    annual_revenue_eur: '5000000.00',
    max_contract_value_eur: '2500000.00',
  },
}

function numberOrNull(value: string): string | null {
  return value.trim() === '' ? null : value
}

function TagField({
  id,
  label,
  description,
  values,
  onChange,
  placeholder,
  disabled,
  uppercase = false,
}: {
  id: string
  label: string
  description: string
  values: string[]
  onChange: (values: string[]) => void
  placeholder: string
  disabled: boolean
  uppercase?: boolean
}) {
  const [draft, setDraft] = React.useState('')
  const descriptionId = `${id}-description`
  const add = (): void => {
    const next = draft.trim()
    if (next === '') {
      return
    }
    const normalized = uppercase ? next.toUpperCase() : next
    if (!values.some((value) => value.toLowerCase() === normalized.toLowerCase())) {
      onChange([...values, normalized])
    }
    setDraft('')
  }

  return (
    <div className="space-y-2">
      <Label htmlFor={id}>{label}</Label>
      <p id={descriptionId} className="text-xs text-muted-foreground">
        {description}
      </p>
      <div className="flex gap-2">
        <Input
          id={id}
          value={draft}
          disabled={disabled}
          placeholder={placeholder}
          aria-describedby={descriptionId}
          onChange={(event) => setDraft(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === 'Enter' || event.key === ',') {
              event.preventDefault()
              add()
            }
          }}
        />
        <Button
          type="button"
          variant="outline"
          size="icon"
          disabled={disabled || draft.trim() === ''}
          aria-label={`Add ${label.toLowerCase()}`}
          onClick={add}
        >
          <Plus />
        </Button>
      </div>
      <div className="flex flex-wrap gap-1.5">
        {values.length === 0 ? (
          <span className="text-xs text-muted-foreground">None recorded.</span>
        ) : (
          values.map((value) => (
            <Badge key={value} variant="secondary" className="gap-1 py-1">
              {value}
              {!disabled ? (
                <button
                  type="button"
                  className="rounded-full p-0.5 hover:bg-background/70 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                  aria-label={`Remove ${value}`}
                  onClick={() => onChange(values.filter((item) => item !== value))}
                >
                  <X className="h-3 w-3" aria-hidden="true" />
                </button>
              ) : null}
            </Badge>
          ))
        )}
      </div>
    </div>
  )
}

function profileToForm(profile: CompanyProfile): CompanyProfileInput {
  return {
    company_stage: profile.company_stage,
    years_in_operation: profile.years_in_operation,
    annual_revenue_eur: profile.annual_revenue_eur,
    max_contract_value_eur: profile.max_contract_value_eur,
    has_public_sector_references: profile.has_public_sector_references,
    reference_count: profile.reference_count,
    max_single_reference_eur: profile.max_single_reference_eur,
    certifications: [...profile.certifications],
    target_regions: [...profile.target_regions],
    core_product_categories: [...profile.core_product_categories],
    can_use_subcontractors_or_consortium: profile.can_use_subcontractors_or_consortium,
    capability_notes: profile.capability_notes,
  }
}

function ProfileLoading() {
  return (
    <div className="space-y-4">
      <Skeleton className="h-32 w-full" />
      <Skeleton className="h-64 w-full" />
    </div>
  )
}

export function CompanyProfilePage() {
  const { hasRole } = useAuth()
  const canEdit = hasRole('admin')
  const queryClient = useQueryClient()
  const profile = useQuery({
    queryKey: ['company-profile'],
    queryFn: fetchCompanyProfile,
  })
  const cpvRegistry = useQuery({
    queryKey: ['cpv-categories'],
    queryFn: fetchCpvCategories,
    staleTime: 60 * 60 * 1000,
  })
  const [draft, setDraft] = React.useState<{
    version: number
    form: CompanyProfileInput
  } | null>(null)
  const [savedMessage, setSavedMessage] = React.useState<string | null>(null)
  const form =
    profile.data === undefined
      ? null
      : draft !== null && draft.version === profile.data.profile.version
        ? draft.form
        : profileToForm(profile.data.profile)

  const save = useMutation({
    mutationFn: async (alsoReEvaluate: boolean) => {
      if (form === null) {
        throw new Error('profile is not loaded')
      }
      const updated = await updateCompanyProfile(form)
      if (alsoReEvaluate) {
        const batch = await qualifyTenderBatch({ force: true })
        return { updated, batch }
      }
      return { updated, batch: null }
    },
    onSuccess: ({ updated, batch }) => {
      const message =
        batch === null
          ? `Profile v${updated.profile.version} saved. Existing bid scores are now stale.`
          : `Profile v${updated.profile.version} saved; ${batch.evaluated} tender(s) re-evaluated (${batch.errors.length} error(s)).`
      setSavedMessage(message)
      toast.success('Company profile saved', { description: message })
      void queryClient.invalidateQueries({ queryKey: ['company-profile'] })
      void queryClient.invalidateQueries({ queryKey: ['tenders'] })
      void queryClient.invalidateQueries({ queryKey: ['tender'] })
    },
    onError: (error) => {
      toast.error('Could not save the company profile', {
        description: apiErrorMessage(error),
      })
    },
  })

  const updateFields = (patch: Partial<CompanyProfileInput>): void => {
    if (profile.data === undefined) {
      return
    }
    const version = profile.data.profile.version
    setDraft((previous) => ({
      version,
      form: {
        ...(previous !== null && previous.version === version
          ? previous.form
          : profileToForm(profile.data.profile)),
        ...patch,
      },
    }))
  }

  const applyPreset = (stage: CompanyStage): void => {
    updateFields({ company_stage: stage, ...PRESETS[stage] })
  }

  const update = <K extends keyof CompanyProfileInput>(
    key: K,
    value: CompanyProfileInput[K],
  ): void => {
    updateFields({ [key]: value } as Pick<CompanyProfileInput, K>)
  }

  if (profile.isLoading || form === null) {
    return (
      <div className="space-y-6">
        <PageHeader
          title="Bid fit profile"
          description="The versioned capability profile used to score every tender for bid/no-bid."
        />
        <ProfileLoading />
      </div>
    )
  }

  if (profile.isError || profile.data === undefined) {
    return (
      <div className="space-y-6">
        <PageHeader title="Bid fit profile" />
        <Card>
          <CardContent className="flex flex-col items-center gap-3 p-10 text-center">
            <AlertTriangle className="h-6 w-6 text-destructive" />
            <p className="text-sm font-medium">Could not load the company profile</p>
            <p className="text-xs text-muted-foreground">{apiErrorMessage(profile.error)}</p>
            <Button variant="outline" size="sm" onClick={() => void profile.refetch()}>
              <RefreshCw />
              Retry
            </Button>
          </CardContent>
        </Card>
      </div>
    )
  }

  const current = profile.data.profile
  const categoryCounts = profile.data.supplier_category_counts

  return (
    <form
      className="space-y-6"
      onSubmit={(event) => {
        event.preventDefault()
        if (!canEdit) {
          return
        }
        setSavedMessage(null)
        save.mutate(true)
      }}
    >
      <PageHeader
        title="Bid fit profile"
        description="Hard blockers and soft risks are evaluated deterministically against this profile. Saving bumps its version and invalidates every existing score."
        actions={
          canEdit ? (
            <div className="flex flex-wrap items-center gap-2">
              <Button
                type="button"
                variant="outline"
                size="sm"
                disabled={save.isPending}
                onClick={() => {
                  setSavedMessage(null)
                  save.mutate(false)
                }}
              >
                {save.isPending && !save.variables ? <Loader2 className="animate-spin" /> : <Save />}
                Save profile
              </Button>
              <Button
                type="submit"
                size="sm"
                disabled={save.isPending}
              >
                {save.isPending && save.variables ? <Loader2 className="animate-spin" /> : <Target />}
                Save & re-evaluate
              </Button>
            </div>
          ) : (
            <Badge variant="outline">Read-only</Badge>
          )
        }
      />

      <div className="grid gap-6 lg:grid-cols-[minmax(0,1fr)_20rem]">
        <div className="space-y-6">
          <Card>
            <CardHeader>
              <CardTitle>Company stage</CardTitle>
              <CardDescription>
                The stage influences reference and capacity expectations. Presets fill the
                financial and reference fields; review them before saving.
              </CardDescription>
            </CardHeader>
            <CardContent className="space-y-4">
              <fieldset className="space-y-2">
                <legend className="sr-only">Company stage</legend>
                <div className="grid gap-2 sm:grid-cols-3">
                  {STAGES.map((stage) => (
                    <label
                      key={stage.value}
                      className={cn(
                        'flex cursor-pointer gap-3 rounded-md border p-3 text-sm transition-colors',
                        form.company_stage === stage.value
                          ? 'border-primary bg-primary/5'
                          : 'border-border hover:bg-accent/40',
                        !canEdit && 'cursor-default',
                      )}
                    >
                      <input
                        type="radio"
                        name="company-stage"
                        value={stage.value}
                        checked={form.company_stage === stage.value}
                        disabled={!canEdit}
                        className="mt-1 accent-primary"
                        onChange={() => applyPreset(stage.value)}
                      />
                      <span>
                        <span className="block font-medium">{stage.label}</span>
                        <span className="block text-xs text-muted-foreground">
                          {stage.description}
                        </span>
                      </span>
                    </label>
                  ))}
                </div>
              </fieldset>
              <div className="grid gap-4 sm:grid-cols-2">
                <div className="space-y-2">
                  <Label htmlFor="years-in-operation">Years in operation</Label>
                  <Input
                    id="years-in-operation"
                    type="number"
                    min={0}
                    max={200}
                    value={form.years_in_operation}
                    disabled={!canEdit}
                    onChange={(event) =>
                      update('years_in_operation', Number(event.target.value || 0))
                    }
                  />
                </div>
                <div className="space-y-2">
                  <Label htmlFor="public-references">Public-sector references</Label>
                  <label className="flex h-9 items-center gap-2 rounded-md border border-input px-3 text-sm">
                    <input
                      id="public-references"
                      type="checkbox"
                      className="accent-primary"
                      checked={form.has_public_sector_references}
                      disabled={!canEdit}
                      onChange={(event) => {
                        const checked = event.target.checked
                        updateFields(
                          checked
                            ? { has_public_sector_references: true }
                            : { has_public_sector_references: false, reference_count: 0 },
                        )
                      }}
                    />
                    References available
                  </label>
                </div>
                <div className="space-y-2">
                  <Label htmlFor="reference-count">Reference count</Label>
                  <Input
                    id="reference-count"
                    type="number"
                    min={0}
                    max={10000}
                    value={form.reference_count}
                    disabled={!canEdit}
                    onChange={(event) => {
                      const count = Number(event.target.value || 0)
                      updateFields({
                        reference_count: count,
                        has_public_sector_references: count > 0,
                      })
                    }}
                  />
                </div>
                <div className="space-y-2">
                  <Label htmlFor="max-single-reference">Largest single reference (EUR)</Label>
                  <Input
                    id="max-single-reference"
                    type="number"
                    min={0}
                    step="0.01"
                    value={form.max_single_reference_eur ?? ''}
                    disabled={!canEdit}
                    onChange={(event) =>
                      update('max_single_reference_eur', numberOrNull(event.target.value))
                    }
                  />
                </div>
              </div>
            </CardContent>
          </Card>

          <Card>
            <CardHeader>
              <CardTitle>Financial capacity</CardTitle>
              <CardDescription>
                Used for turnover and contract-value hard blockers. Leave blank when unknown; the
                assessment then records a soft risk instead of inventing capacity.
              </CardDescription>
            </CardHeader>
            <CardContent className="grid gap-4 sm:grid-cols-2">
              <div className="space-y-2">
                <Label htmlFor="annual-revenue">Annual revenue (EUR)</Label>
                <Input
                  id="annual-revenue"
                  type="number"
                  min={0}
                  step="0.01"
                  value={form.annual_revenue_eur ?? ''}
                  disabled={!canEdit}
                  onChange={(event) =>
                    update('annual_revenue_eur', numberOrNull(event.target.value))
                  }
                />
              </div>
              <div className="space-y-2">
                <Label htmlFor="max-contract-value">Maximum contract value (EUR)</Label>
                <Input
                  id="max-contract-value"
                  type="number"
                  min={0}
                  step="0.01"
                  value={form.max_contract_value_eur ?? ''}
                  disabled={!canEdit}
                  onChange={(event) =>
                    update('max_contract_value_eur', numberOrNull(event.target.value))
                  }
                />
              </div>
            </CardContent>
          </Card>

          <Card>
            <CardHeader>
              <CardTitle>Eligibility assets</CardTitle>
              <CardDescription>
                Certifications, target regions and the product categories you can supply. These
                are matched against the German Eignungskriterien extracted from documents.
              </CardDescription>
            </CardHeader>
            <CardContent className="space-y-6">
              <TagField
                id="certifications"
                label="Certifications"
                description="Examples: ISO 9001, ISO 14001, FSC, PEFC, EU Ecolabel, Blauer Engel."
                values={form.certifications}
                onChange={(values) => update('certifications', values)}
                placeholder="Add certification"
                disabled={!canEdit}
              />
              <TagField
                id="target-regions"
                label="Target regions"
                description="ISO-2 country or short region codes, for example DE, BY, NW."
                values={form.target_regions}
                onChange={(values) => update('target_regions', values)}
                placeholder="Add region code"
                disabled={!canEdit}
                uppercase
              />
              <TagField
                id="core-categories"
                label="Core product categories"
                description="Normalized slugs shared with the supplier directory."
                values={form.core_product_categories}
                onChange={(values) => update('core_product_categories', values)}
                placeholder="Add category slug"
                disabled={!canEdit}
              />
              <div className="space-y-2">
                <p className="text-sm font-medium">CPV category coverage</p>
                <p className="text-xs text-muted-foreground">
                  Selected CPV families are stored as profile slugs and matched against each
                  tender&apos;s CPV codes during bid qualification.
                </p>
                <div className="flex flex-wrap gap-1.5">
                  {(cpvRegistry.data?.categories ?? []).map((category) => {
                    const active = form.core_product_categories.includes(category.slug)
                    return (
                      <Button
                        key={category.slug}
                        type="button"
                        size="sm"
                        variant={active ? 'secondary' : 'outline'}
                        aria-pressed={active}
                        disabled={!canEdit}
                        className="h-auto min-h-9 whitespace-normal py-1.5 text-left"
                        onClick={() =>
                          update(
                            'core_product_categories',
                            active
                              ? form.core_product_categories.filter(
                                  (value) => value !== category.slug,
                                )
                              : [...form.core_product_categories, category.slug],
                          )
                        }
                      >
                        <span className="flex flex-col items-start gap-0.5">
                          <span>{category.label_en}</span>
                          <span className="text-[11px] font-normal text-muted-foreground">
                            {category.label_de} · {category.code_count} CPV
                          </span>
                        </span>
                      </Button>
                    )
                  })}
                </div>
              </div>
              <div className="space-y-2">
                <p className="text-xs font-medium uppercase tracking-wide text-muted-foreground">
                  Supplier category coverage
                </p>
                <div className="flex flex-wrap gap-1.5">
                  {Object.entries(categoryCounts)
                    .sort(([, left], [, right]) => right - left)
                    .map(([category, count]) => (
                      <Badge key={category} variant="outline" className="font-normal">
                        {category}: {count}
                      </Badge>
                    ))}
                </div>
              </div>
              <div className="space-y-2">
                <Label htmlFor="capability-notes">Capability notes</Label>
                <Textarea
                  id="capability-notes"
                  rows={4}
                  value={form.capability_notes ?? ''}
                  disabled={!canEdit}
                  placeholder="Manufacturer network, private-label options, delivery constraints…"
                  onChange={(event) =>
                    update('capability_notes', event.target.value.trim() === '' ? null : event.target.value)
                  }
                />
              </div>
              <label className="flex items-start gap-2 rounded-md border border-border p-3 text-sm">
                <input
                  type="checkbox"
                  className="mt-1 accent-primary"
                  checked={form.can_use_subcontractors_or_consortium}
                  disabled={!canEdit}
                  onChange={(event) =>
                    update('can_use_subcontractors_or_consortium', event.target.checked)
                  }
                />
                <span>
                  <span className="block font-medium">
                    Can deliver through consortium or subcontractors
                  </span>
                  <span className="block text-xs text-muted-foreground">
                    Prevents false hard blockers on tenders that explicitly allow Arbeitsgemeinschaften.
                  </span>
                </span>
              </label>
            </CardContent>
          </Card>
        </div>

        <aside className="space-y-4">
          <Card>
            <CardHeader>
              <CardTitle className="text-base">Profile version</CardTitle>
            </CardHeader>
            <CardContent className="space-y-2 text-sm">
              <div className="flex items-center justify-between gap-2">
                <span className="text-muted-foreground">Version</span>
                <span className="font-mono font-medium">v{current.version}</span>
              </div>
              <div className="flex items-center justify-between gap-2">
                <span className="text-muted-foreground">Updated by</span>
                <span className="truncate">{current.updated_by ?? '—'}</span>
              </div>
              <div className="flex items-center justify-between gap-2">
                <span className="text-muted-foreground">Updated at</span>
                <span>{new Date(current.updated_at).toLocaleString('de-DE')}</span>
              </div>
              <p className="rounded-md bg-muted p-2 text-xs text-muted-foreground">
                A version bump marks all stored bid scores stale; “Save &amp; re-evaluate” refreshes
                them in one batch.
              </p>
            </CardContent>
          </Card>
          <Card>
            <CardHeader>
              <CardTitle className="text-base">How scoring works</CardTitle>
            </CardHeader>
            <CardContent className="space-y-2 text-xs text-muted-foreground">
              <p>
                <strong className="text-foreground">Hard blockers</strong> are mandatory eligibility
                conditions you cannot meet. They cap the score at 4 and force Skip.
              </p>
              <p>
                <strong className="text-foreground">Soft risks</strong> reduce confidence but do not
                automatically exclude a bid.
              </p>
              <p>
                DeepSeek may summarise and surface additional risks. Deterministic rules always win.
              </p>
            </CardContent>
          </Card>
          {save.isError ? (
            <p role="alert" className="rounded-md border border-destructive/30 bg-destructive/5 p-3 text-sm text-destructive">
              {apiErrorMessage(save.error)}
            </p>
          ) : null}
          {savedMessage !== null ? (
            <p role="status" className="rounded-md border border-success/30 bg-success/5 p-3 text-sm text-success">
              {savedMessage}
            </p>
          ) : null}
        </aside>
      </div>
    </form>
  )
}

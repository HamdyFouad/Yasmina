import * as React from 'react'
import { useSearchParams } from 'react-router-dom'

import type { TenderCpvFilter } from '@/lib/tenders-api'
import type { CpvCategory } from '@/types/domain'

const ALL_CPV_PARAMS = ['cpv_select', 'cpv_categories', 'cpv_codes'] as const

export type CpvMode = 'all' | 'none' | 'custom'

function readCpvMode(params: URLSearchParams): CpvMode {
  if (params.get('cpv_select') === 'none') {
    return 'none'
  }
  const rawCategories = params.get('cpv_categories')
  const rawCodes = params.get('cpv_codes')
  if (params.get('cpv_select') === 'all' || (rawCategories === null && rawCodes === null)) {
    return 'all'
  }
  return 'custom'
}

function splitParam(value: string | null): string[] {
  return (value ?? '')
    .split(',')
    .map((item) => item.trim())
    .filter((item) => item !== '')
}

function basesForCategories(categories: CpvCategory[]): Map<string, string> {
  const result = new Map<string, string>()
  for (const category of categories) {
    for (const code of category.codes) {
      if (!result.has(code.base)) {
        result.set(code.base, code.code)
      }
    }
  }
  return result
}

function cpvFilterFromSelection(
  mode: CpvMode,
  selectedBases: Set<string>,
  categories: CpvCategory[],
  codeByBase: Map<string, string>,
): TenderCpvFilter | undefined {
  if (mode === 'all') {
    return undefined
  }
  if (mode === 'none' || selectedBases.size === 0) {
    return { categories: [], codes: [], selectAll: false }
  }
  const fullCategories: string[] = []
  for (const category of categories) {
    const bases = category.codes.map((code) => code.base)
    if (bases.length > 0 && bases.every((base) => selectedBases.has(base))) {
      fullCategories.push(category.slug)
    }
  }
  const fullCategorySet = new Set(fullCategories)
  const looseCodes: string[] = []
  for (const category of categories) {
    if (fullCategorySet.has(category.slug)) {
      continue
    }
    for (const code of category.codes) {
      if (selectedBases.has(code.base) && !looseCodes.includes(codeByBase.get(code.base) ?? code.code)) {
        looseCodes.push(codeByBase.get(code.base) ?? code.code)
      }
    }
  }
  return { categories: fullCategories, codes: looseCodes, selectAll: false }
}

export interface CpvFilterState {
  mode: CpvMode
  selectedBases: Set<string>
  filter: TenderCpvFilter | undefined
  filterKey: string
  apply: (next: Set<string>) => void
  toggleAll: (checked: boolean) => void
  toggleCategory: (category: CpvCategory, checked: boolean) => void
  toggleCode: (base: string, checked: boolean) => void
  clear: () => void
}

/** Shared URL-backed hierarchical CPV selection for Tenders and Market Winners. */
export function useCpvFilterState(
  categories: CpvCategory[],
  onSelectionChange?: () => void,
): CpvFilterState {
  const [searchParams, setSearchParams] = useSearchParams()
  const codeByBase = React.useMemo(() => basesForCategories(categories), [categories])
  const allBases = React.useMemo(() => new Set(codeByBase.keys()), [codeByBase])
  const mode = readCpvMode(searchParams)

  const selectedBases = React.useMemo(() => {
    if (mode === 'all') {
      return allBases
    }
    if (mode === 'none') {
      return new Set<string>()
    }
    const selected = new Set<string>()
    for (const slug of splitParam(searchParams.get('cpv_categories'))) {
      const category = categories.find((entry) => entry.slug === slug)
      for (const code of category?.codes ?? []) {
        selected.add(code.base)
      }
    }
    for (const rawCode of splitParam(searchParams.get('cpv_codes'))) {
      const base = rawCode.split('-')[0] ?? rawCode
      if (base.length === 8 && codeByBase.has(base)) {
        selected.add(base)
      }
    }
    return selected
  }, [allBases, codeByBase, categories, mode, searchParams])

  const filter = React.useMemo(
    () => cpvFilterFromSelection(mode, selectedBases, categories, codeByBase),
    [codeByBase, categories, mode, selectedBases],
  )

  const apply = React.useCallback(
    (next: Set<string>) => {
      const params = new URLSearchParams(searchParams)
      for (const key of ALL_CPV_PARAMS) {
        params.delete(key)
      }
      if (next.size === 0) {
        params.set('cpv_select', 'none')
      } else if (next.size < allBases.size) {
        const fullCategories: string[] = []
        for (const category of categories) {
          const bases = category.codes.map((code) => code.base)
          if (bases.length > 0 && bases.every((base) => next.has(base))) {
            fullCategories.push(category.slug)
          }
        }
        const fullCategorySet = new Set(fullCategories)
        const looseCodes: string[] = []
        for (const category of categories) {
          if (fullCategorySet.has(category.slug)) {
            continue
          }
          for (const code of category.codes) {
            if (next.has(code.base) && !looseCodes.includes(code.code)) {
              looseCodes.push(code.code)
            }
          }
        }
        if (fullCategories.length > 0) {
          params.set('cpv_categories', fullCategories.join(','))
        }
        if (looseCodes.length > 0) {
          params.set('cpv_codes', looseCodes.join(','))
        }
      }
      setSearchParams(params, { replace: true })
      onSelectionChange?.()
    },
    [allBases.size, categories, onSelectionChange, searchParams, setSearchParams],
  )

  return {
    mode,
    selectedBases,
    filter,
    filterKey: JSON.stringify(filter ?? null),
    apply,
    toggleAll: (checked) => apply(checked ? new Set(allBases) : new Set()),
    toggleCategory: (category, checked) => {
      const next = new Set(selectedBases)
      for (const code of category.codes) {
        if (checked) {
          next.add(code.base)
        } else {
          next.delete(code.base)
        }
      }
      apply(next)
    },
    toggleCode: (base, checked) => {
      const next = new Set(selectedBases)
      if (checked) {
        next.add(base)
      } else {
        next.delete(base)
      }
      apply(next)
    },
    clear: () => apply(new Set(allBases)),
  }
}

export function cpvApiParams(
  filter: TenderCpvFilter | undefined,
  allValues: boolean,
): Record<string, string | boolean> {
  if (filter === undefined) {
    return allValues ? { select_all: true } : {}
  }
  const params: Record<string, string | boolean> = { select_all: false }
  if (filter.categories !== undefined && filter.categories.length > 0) {
    params.cpv_categories = filter.categories.join(',')
  }
  if (filter.codes !== undefined && filter.codes.length > 0) {
    params.cpv_codes = filter.codes.join(',')
  }
  return params
}

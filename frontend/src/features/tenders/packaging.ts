export const PACKAGING_FIELDS = [
  { key: 'units_per_pack', label: 'Units per pack', shortLabel: 'units/pack', integer: true },
  { key: 'packs_per_carton', label: 'Packs per carton', shortLabel: 'packs/carton', integer: true },
  {
    key: 'units_per_palette',
    label: 'Units per palette',
    shortLabel: 'units/pallet',
    integer: true,
  },
  { key: 'meters_per_roll', label: 'Meters per roll', shortLabel: 'm/roll', integer: false },
] as const

export type PackagingKey = (typeof PACKAGING_FIELDS)[number]['key']
export type PackagingValues = Record<PackagingKey, string>

export function emptyPackagingValues(): PackagingValues {
  return {
    units_per_pack: '',
    packs_per_carton: '',
    units_per_palette: '',
    meters_per_roll: '',
  }
}

export function packagingFromAttributes(
  attributes: Record<string, unknown> | null | undefined,
): PackagingValues {
  const result = emptyPackagingValues()
  if (attributes === null || attributes === undefined) {
    return result
  }
  for (const field of PACKAGING_FIELDS) {
    const raw = attributes[field.key]
    if (typeof raw === 'number' && Number.isFinite(raw)) {
      result[field.key] = String(raw)
    } else if (typeof raw === 'string' && raw.trim().length > 0) {
      result[field.key] = raw.trim()
    }
  }
  return result
}

export function parsePackagingValues(values: PackagingValues): {
  attributes: Record<string, number>
  error: string | null
} {
  const attributes: Record<string, number> = {}
  for (const field of PACKAGING_FIELDS) {
    const raw = values[field.key].trim()
    if (raw.length === 0) {
      continue
    }
    const normalized = raw.replace(',', '.')
    if (field.integer) {
      if (!/^\d+$/.test(normalized)) {
        return {
          attributes,
          error: `${field.label} must be a whole number between 1 and 1,000,000.`,
        }
      }
      const parsed = Number.parseInt(normalized, 10)
      if (parsed <= 0 || parsed > 1_000_000) {
        return {
          attributes,
          error: `${field.label} must be a whole number between 1 and 1,000,000.`,
        }
      }
      attributes[field.key] = parsed
    } else {
      if (!/^\d+(?:\.\d{1,4})?$/.test(normalized)) {
        return {
          attributes,
          error: `${field.label} must be a positive number with up to four decimals.`,
        }
      }
      const parsed = Number.parseFloat(normalized)
      if (!Number.isFinite(parsed) || parsed <= 0 || parsed > 1_000_000_000) {
        return {
          attributes,
          error: `${field.label} must be a positive number with up to four decimals.`,
        }
      }
      attributes[field.key] = parsed
    }
  }
  return { attributes, error: null }
}

export function packagingSummary(attributes: Record<string, unknown> | null | undefined): string {
  const values = packagingFromAttributes(attributes)
  const parts: string[] = []
  for (const field of PACKAGING_FIELDS) {
    const raw = values[field.key]
    if (raw.length > 0) {
      parts.push(`${raw} ${field.shortLabel}`)
    }
  }
  return parts.length > 0 ? parts.join(' · ') : '—'
}

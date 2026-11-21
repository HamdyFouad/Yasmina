const TRANSLITERATION: Record<string, string> = {
  ä: 'ae',
  ö: 'oe',
  ü: 'ue',
  ß: 'ss',
  ł: 'l',
  ą: 'a',
  ę: 'e',
  ś: 's',
  ź: 'z',
  ż: 'z',
  ć: 'c',
  ń: 'n',
  ó: 'o',
}

/** Normalize a category label or slug to the backend's lowercase snake_case form. */
export function normalizeCategory(value: string): string {
  const transliterated = Array.from(value.trim().toLowerCase())
    .map((character) => TRANSLITERATION[character] ?? character)
    .join('')
  return transliterated
    .replace(/[^a-z0-9]+/g, '_')
    .replace(/^_+|_+$/g, '')
    .slice(0, 64)
}

/** Human-readable label for a snake_case category slug. */
export function categoryLabel(slug: string): string {
  const words = slug.replace(/_/g, ' ').trim()
  return words.length === 0 ? slug : words.charAt(0).toUpperCase() + words.slice(1)
}

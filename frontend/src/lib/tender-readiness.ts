/** Human-readable tender readiness labels shared by the board and detail sheet. */

export function documentCountLabel(count: number): string {
  return count === 1 ? '1 doc' : `${count} docs`
}

export function positionCountLabel(count: number): string {
  return count === 1 ? '1 position' : `${count} positions`
}

export function positionBadgeLabel(count: number): string {
  return `${count} pos`
}

/** Compact board label for the portal / procurement-document link pair. */
export function linkStatusLabel(hasPortal: boolean, hasDocumentUrl: boolean): string {
  if (hasPortal && hasDocumentUrl) {
    return 'Links ready'
  }
  if (!hasPortal && !hasDocumentUrl) {
    return 'No links'
  }
  return hasPortal ? 'No doc URL' : 'No portal link'
}

export function linkStatusTitle(hasPortal: boolean, hasDocumentUrl: boolean): string {
  if (hasPortal && hasDocumentUrl) {
    return 'Portal and procurement-document links are stored.'
  }
  if (!hasPortal && !hasDocumentUrl) {
    return 'No external portal link or procurement-document URL is stored.'
  }
  return hasDocumentUrl
    ? 'No external portal link is stored.'
    : 'No direct procurement-document URL is stored.'
}

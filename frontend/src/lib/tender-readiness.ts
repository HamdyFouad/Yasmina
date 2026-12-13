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

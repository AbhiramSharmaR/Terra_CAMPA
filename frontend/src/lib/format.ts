export type Period = { start: string; end: string } | null | undefined

export function formatDate(value: string | null | undefined): string | null {
  if (!value) return null
  const date = new Date(`${value}T00:00:00Z`)
  if (Number.isNaN(date.getTime())) return value
  return date.toLocaleDateString('en-GB', {
    day: '2-digit',
    month: 'short',
    year: 'numeric',
    timeZone: 'UTC',
  })
}

export function formatDateRange(period: Period): string | null {
  if (!period) return null
  const start = formatDate(period.start)
  const end = formatDate(period.end)
  if (!start || !end) return null
  return `${start} → ${end}`
}

export function formatHectares(value: number | null | undefined): string | null {
  if (value === null || value === undefined || Number.isNaN(value)) return null
  return `${value.toFixed(2)} ha`
}

export function formatCount(value: number | null | undefined): string | null {
  if (value === null || value === undefined || Number.isNaN(value)) return null
  return new Intl.NumberFormat('en-GB').format(value)
}

export function formatDateTime(value: string | null | undefined): string | null {
  if (!value) return null
  const iso = /[zZ]|[+-]\d\d:?\d\d$/.test(value) ? value : `${value}Z`
  const date = new Date(iso)
  if (Number.isNaN(date.getTime())) return value
  return date.toLocaleString('en-GB', {
    day: '2-digit',
    month: 'short',
    year: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
    timeZone: 'UTC',
  })
}

export function fractionWithin(period: Period, date: string | null | undefined): number | null {
  if (!period || !date) return null
  const start = new Date(`${period.start}T00:00:00Z`).getTime()
  const end = new Date(`${period.end}T00:00:00Z`).getTime()
  const point = new Date(`${date}T00:00:00Z`).getTime()
  if ([start, end, point].some((value) => Number.isNaN(value)) || end <= start) return null
  return Math.min(1, Math.max(0, (point - start) / (end - start)))
}

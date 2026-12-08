export type Position = [number, number]

export type PolygonGeometry = {
  type: 'Polygon'
  coordinates: Position[][]
}

export type MultiPolygonGeometry = {
  type: 'MultiPolygon'
  coordinates: Position[][][]
}

export type BoundaryGeometry = PolygonGeometry | MultiPolygonGeometry

export function asBoundaryGeometry(value: unknown): BoundaryGeometry | null {
  if (!value || typeof value !== 'object') return null
  const candidate = value as { type?: unknown; coordinates?: unknown }
  if (candidate.type === 'Polygon' && Array.isArray(candidate.coordinates)) {
    return candidate as unknown as PolygonGeometry
  }
  if (candidate.type === 'MultiPolygon' && Array.isArray(candidate.coordinates)) {
    return candidate as unknown as MultiPolygonGeometry
  }
  return null
}

function outerRings(geometry: BoundaryGeometry): Position[][] {
  if (geometry.type === 'Polygon') {
    return geometry.coordinates.length ? [geometry.coordinates[0]] : []
  }
  return geometry.coordinates.map((polygon) => polygon[0]).filter(Boolean)
}

export function geometryBbox(geometry: BoundaryGeometry): [number, number, number, number] {
  let minX = Infinity
  let minY = Infinity
  let maxX = -Infinity
  let maxY = -Infinity
  for (const ring of outerRings(geometry)) {
    for (const [x, y] of ring) {
      if (x < minX) minX = x
      if (y < minY) minY = y
      if (x > maxX) maxX = x
      if (y > maxY) maxY = y
    }
  }
  if (!Number.isFinite(minX)) return [0, 0, 1, 1]
  return [minX, minY, maxX, maxY]
}

/**
 * Project lon/lat rings into a padded square viewBox while preserving aspect.
 * It is intentionally a plain equirectangular fit: enough for a thumbnail.
 */
export function boundaryToSvgPaths(
  geometry: BoundaryGeometry,
  size = 100,
  padding = 6,
): string[] {
  const [minX, minY, maxX, maxY] = geometryBbox(geometry)
  const spanX = maxX - minX || 1e-9
  const spanY = maxY - minY || 1e-9
  const scale = Math.min((size - padding * 2) / spanX, (size - padding * 2) / spanY)
  const offsetX = (size - spanX * scale) / 2
  const offsetY = (size - spanY * scale) / 2
  const project = ([x, y]: Position): Position => [
    offsetX + (x - minX) * scale,
    size - (offsetY + (y - minY) * scale),
  ]

  return outerRings(geometry).map((ring) => {
    if (!ring.length) return ''
    const points = ring.map(project)
    const [first, ...rest] = points
    const commands = [`M ${first[0].toFixed(2)} ${first[1].toFixed(2)}`]
    for (const point of rest) {
      commands.push(`L ${point[0].toFixed(2)} ${point[1].toFixed(2)}`)
    }
    commands.push('Z')
    return commands.join(' ')
  })
}

export function geometryCentroid(geometry: BoundaryGeometry): Position {
  const [minX, minY, maxX, maxY] = geometryBbox(geometry)
  return [(minX + maxX) / 2, (minY + maxY) / 2]
}

/**
 * A presentation-only horizontal scan wipe over a raster layer, like a satellite
 * pass. It is disabled under Reduce effects (the caller passes ``active``).
 */
export function ScanWipe({ active }: { active: boolean }) {
  if (!active) return null
  return <div className="scan-wipe" aria-hidden="true" data-testid="scan-wipe" />
}

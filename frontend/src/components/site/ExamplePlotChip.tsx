import { EXAMPLE } from '@/copy'

/**
 * A single calm label marking a demonstration plot.  It never reads as a
 * CAMPA record and appears exactly once per site card.
 */
export function ExamplePlotChip({ className }: { className?: string }) {
  return (
    <span
      className={['badge', 'badge--example', className].filter(Boolean).join(' ')}
      data-testid="example-plot-chip"
    >
      {EXAMPLE.chip}
    </span>
  )
}

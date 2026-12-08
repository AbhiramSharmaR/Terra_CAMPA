import { FIXTURE_BANNER } from '@/copy'

export function FixtureBanner({ visible }: { visible: boolean }) {
  if (!visible) return null
  return (
    <div className="fixture-banner" role="status" aria-live="polite">
      {FIXTURE_BANNER}
    </div>
  )
}

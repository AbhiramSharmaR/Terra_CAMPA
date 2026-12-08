import { Suspense, lazy } from 'react'

import type { SiteSummary } from '@/api/types'

const SiteMap = lazy(() =>
  import('./SiteMap').then((module) => ({ default: module.SiteMap })),
)

type Props = {
  sites: SiteSummary[]
  selectedId?: string | null
  onSelect?: (siteId: string) => void
  height?: number
  showScaleBar?: boolean
  className?: string
}

/** Lazy wrapper so MapLibre is fetched only when a map actually renders. */
export function SiteMapLazy(props: Props) {
  return (
    <Suspense
      fallback={
        <div className="map-frame" style={{ minHeight: props.height ?? 380 }}>
          <span className="eyebrow">Loading map…</span>
        </div>
      }
    >
      <SiteMap {...props} />
    </Suspense>
  )
}
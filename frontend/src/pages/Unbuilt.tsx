import { PageTransition } from '@/components/common/PageTransition'
import { StatePanel } from '@/components/common/StatePanel'
import { APP_NAME, unbuiltHeading, type NavItem } from '@/copy'

export function Unbuilt({ item }: { item: NavItem }) {
  const phase = item.phase ?? 2
  return (
    <PageTransition>
      <div className="page">
        <header className="page__head">
          <div>
            <p className="eyebrow">{APP_NAME}</p>
            <h1 className="page__title">{item.label}</h1>
          </div>
        </header>
        <section className="section">
          <StatePanel eyebrow={`Phase ${phase}`} title={unbuiltHeading(phase)}>
            <p>{item.description}</p>
            <p className="section__note">
              This screen is intentionally empty in Phase 1. No analysis, run, report or provenance
              data is displayed until that phase is implemented.
            </p>
          </StatePanel>
        </section>
      </div>
    </PageTransition>
  )
}

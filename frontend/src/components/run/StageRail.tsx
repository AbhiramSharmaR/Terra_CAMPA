import type { JobStep } from '@/api/types'
import { STEP_STATUS } from '@/copy'

type Props = {
  steps: JobStep[]
  activeStage?: string | null
}

/**
 * Stage rail driven purely by the job API.  Each step shows its observable
 * stage, its status and the blueprint stages it truthfully covers.  No
 * percentage progress is invented.
 */
export function StageRail({ steps, activeStage }: Props) {
  if (steps.length === 0) {
    return <p className="section__note">The run has not started yet.</p>
  }
  return (
    <ol className="stage-rail">
      {steps.map((step, index) => {
        const isActive = activeStage ? step.stage === activeStage : step.status === 'running'
        return (
          <li
            key={`${step.stage}-${index}`}
            className="stage-rail__item"
            data-state={step.status}
            data-active={isActive ? 'true' : 'false'}
          >
            <span className="stage-rail__marker" aria-hidden="true">
              {index + 1}
            </span>
            <div className="stage-rail__body">
              <div className="stage-rail__head">
                <span className="stage-rail__stage mono">{step.stage}</span>
                <span className="stage-rail__status">
                  {STEP_STATUS[step.status] ?? step.status}
                </span>
              </div>
              {step.blueprint_stages && step.blueprint_stages.length > 0 ? (
                <ul className="stage-rail__blueprint">
                  {step.blueprint_stages.map((label) => (
                    <li key={label}>{label}</li>
                  ))}
                </ul>
              ) : null}
              {step.error ? (
                <p className="stage-rail__error mono">{step.error}</p>
              ) : null}
            </div>
          </li>
        )
      })}
    </ol>
  )
}

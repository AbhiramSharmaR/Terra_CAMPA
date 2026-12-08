import type { ReactNode } from 'react'

type Props = {
  eyebrow?: string
  title: string
  children?: ReactNode
  actions?: ReactNode
}

export function StatePanel({ eyebrow, title, children, actions }: Props) {
  return (
    <div className="state-panel panel panel--raised">
      {eyebrow ? <p className="eyebrow">{eyebrow}</p> : null}
      <h2 className="state-panel__title">{title}</h2>
      {children ? <div className="state-panel__body">{children}</div> : null}
      {actions ? <div className="state-panel__actions">{actions}</div> : null}
    </div>
  )
}

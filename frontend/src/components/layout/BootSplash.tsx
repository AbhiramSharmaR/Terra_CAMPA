import { APP_NAME, APP_SUBTITLE, BOOT } from '@/copy'

export function BootSplash() {
  return (
    <div className="full-screen boot-screen" data-testid="boot-splash">
      <div className="boot-screen__panel">
        <p className="eyebrow">{APP_SUBTITLE}</p>
        <h1 className="boot__title">{APP_NAME}</h1>
        <p className="boot__line">{BOOT.line}</p>
        <div className="boot__rule" aria-hidden="true" />
      </div>
    </div>
  )
}

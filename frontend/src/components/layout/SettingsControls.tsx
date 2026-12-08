import { useEffects } from '@/context/EffectsContext'
import { useTheme } from '@/context/ThemeContext'
import { SETTINGS } from '@/copy'

export function SettingsControls() {
  const { theme, toggleTheme } = useTheme()
  const { reduceEffects, setReduceEffects, systemReducedMotion } = useEffects()
  const themeName = theme === 'field' ? SETTINGS.field : SETTINGS.canopy

  return (
    <div className="settings">
      <button
        type="button"
        className="settings__theme"
        onClick={toggleTheme}
        aria-label={`${SETTINGS.theme}: ${themeName}. Switch theme`}
        data-testid="theme-toggle"
      >
        <span className="eyebrow">{SETTINGS.theme}</span>
        <span>{themeName}</span>
      </button>
      <label className="settings__toggle">
        <input
          type="checkbox"
          checked={reduceEffects}
          onChange={(event) => setReduceEffects(event.target.checked)}
          data-testid="reduce-effects"
        />
        <span>
          {SETTINGS.reduceEffects}
          {systemReducedMotion ? <em className="settings__system"> (system setting active)</em> : null}
        </span>
      </label>
      <p className="settings__hint">{SETTINGS.reduceEffectsHint}</p>
    </div>
  )
}

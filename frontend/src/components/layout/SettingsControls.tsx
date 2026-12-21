import { useEffects } from '@/context/EffectsContext'
import { useTheme } from '@/context/ThemeContext'
import { SETTINGS } from '@/copy'

export function SettingsControls() {
  const { theme, toggleTheme } = useTheme()
  const { reduceEffects, setReduceEffects, systemReducedMotion, showEffectsAnyway } =
    useEffects()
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
          {systemReducedMotion ? (
            <span className="settings__system">
              (system setting active){showEffectsAnyway ? ' — effects shown anyway' : null}
            </span>
          ) : null}
        </span>
      </label>
      {systemReducedMotion && reduceEffects ? (
        <button
          type="button"
          className="btn btn--ghost btn--small"
          onClick={() => setReduceEffects(false)}
          data-testid="show-effects-anyway"
        >
          {SETTINGS.showEffectsAnyway}
        </button>
      ) : null}
      <p className="settings__hint">{SETTINGS.reduceEffectsHint}</p>
    </div>
  )
}

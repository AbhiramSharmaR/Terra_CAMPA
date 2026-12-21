import { useEffect, useState } from 'react'

import devImage from '@/assets/dev-grid.svg'
import { DevChrome } from '@/components/layout/DevChrome'
import FaultyTerminal from '@/components/fx/FaultyTerminal'
import GridDistortion from '@/components/fx/GridDistortion'
import Particles from '@/components/fx/Particles'
import { StaticParticles } from '@/components/fx/StaticParticles'
import { useEffects } from '@/context/EffectsContext'
import { useTheme } from '@/context/ThemeContext'
import { DEV } from '@/copy'
import { useWebGL2 } from '@/hooks/useWebGL2'

type Tab = 'particles' | 'grid' | 'terminal'

function useFps(active: boolean) {
  const [fps, setFps] = useState(0)
  useEffect(() => {
    if (!active || typeof requestAnimationFrame !== 'function') return undefined
    let raf = 0
    let frames = 0
    let last = performance.now()
    const loop = (now: number) => {
      frames += 1
      if (now - last >= 1000) {
        setFps(Math.round((frames * 1000) / (now - last)))
        frames = 0
        last = now
      }
      raf = requestAnimationFrame(loop)
    }
    raf = requestAnimationFrame(loop)
    return () => cancelAnimationFrame(raf)
  }, [active])
  return fps
}

/** Count the WebGL canvases currently mounted anywhere in the document. */
function useCanvasCount() {
  const [count, setCount] = useState(0)
  useEffect(() => {
    const update = () => setCount(document.querySelectorAll('canvas').length)
    update()
    const observer = new MutationObserver(update)
    observer.observe(document.body, { childList: true, subtree: true })
    const timer = window.setInterval(update, 1000)
    return () => {
      observer.disconnect()
      window.clearInterval(timer)
    }
  }, [])
  return count
}

function Range({
  label,
  value,
  min,
  max,
  step,
  onChange,
}: {
  label: string
  value: number
  min: number
  max: number
  step: number
  onChange: (value: number) => void
}) {
  return (
    <label className="dev-control">
      <span>{label}</span>
      <input
        type="range"
        min={min}
        max={max}
        step={step}
        value={value}
        onChange={(event) => onChange(Number(event.target.value))}
      />
      <span className="mono">{value}</span>
    </label>
  )
}

export function DevFx() {
  const [tab, setTab] = useState<Tab>('particles')
  const { effectsEnabled } = useEffects()
  const { theme } = useTheme()
  const webgl2 = useWebGL2()
  const live = effectsEnabled && webgl2
  const fps = useFps(live)
  const canvasCount = useCanvasCount()

  const fieldColors = ['#1F3D2B', '#A9B59B', '#B7791F']
  const canopyColors = ['#A9B59B', '#4F7A5C', '#B7791F']
  const colors = theme === 'field' ? fieldColors : canopyColors

  const [particleCount, setParticleCount] = useState(140)
  const [speed, setSpeed] = useState(0.1)
  const [glow, setGlow] = useState(0.3)
  const [drift, setDrift] = useState<'none' | 'up' | 'forward'>('up')
  const [connections, setConnections] = useState(false)

  const [gridStrength, setGridStrength] = useState(0.08)
  const [gridSoftness, setGridSoftness] = useState(0.4)
  const [gridChroma, setGridChroma] = useState(0)
  const [gridIdle, setGridIdle] = useState(0)
  const [gridRipple, setGridRipple] = useState(false)

  const [glyphs, setGlyphs] = useState<'characters' | 'blocks' | 'dots'>('characters')
  const [brightness, setBrightness] = useState(0.35)
  const [curvature, setCurvature] = useState(0.08)
  const [vignette, setVignette] = useState(0.5)

  return (
    <DevChrome>
      <div className="dev-page">
        <header className="dev-page__head">
          <div>
            <p className="eyebrow">Development</p>
            <h1 className="page__title">{DEV.title}</h1>
            <p className="page__lede">{DEV.lede}</p>
          </div>
          <div className="dev-status mono" data-live={live ? 'true' : 'false'}>
            <span>{live ? 'WebGL2 live' : 'Static fallback'}</span>
            <span>{fps} fps</span>
            <span data-testid="canvas-count">WebGL canvases: {canvasCount} / 3</span>
            <span>theme: {theme}</span>
          </div>
        </header>

        <div className="dev-tabs" role="tablist" aria-label="Effects">
          {(['particles', 'grid', 'terminal'] as Tab[]).map((item) => (
            <button
              key={item}
              role="tab"
              type="button"
              aria-selected={tab === item}
              className={tab === item ? 'is-active' : ''}
              onClick={() => setTab(item)}
            >
              {item === 'grid' ? 'GridDistortion' : item === 'terminal' ? 'FaultyTerminal' : 'Particles'}
            </button>
          ))}
        </div>

        <div className="dev-stage">
          {tab === 'particles' ? (
            live ? (
              <Particles
                particleColors={colors}
                particleCount={particleCount}
                particleSpread={12}
                speed={speed}
                particleBaseSize={64}
                sizeRandomness={0.9}
                glow={glow}
                twinkle={0.3}
                connections={connections}
                drift={drift}
                driftSpeed={0.8}
                moveParticlesOnHover
                clickBurst={false}
                opacity={0.8}
                lightMode={theme === 'field'}
                intro
              />
            ) : (
              <StaticParticles colors={colors} />
            )
          ) : null}

          {tab === 'grid' ? (
            <div className="dev-stage__image">
              {live ? (
                <GridDistortion
                  imageSrc={devImage}
                  grid={15}
                  radius={0.18}
                  strength={gridStrength}
                  relaxation={0.96}
                  mode="drag"
                  softness={gridSoftness}
                  chroma={gridChroma}
                  idle={gridIdle}
                  clickRipple={gridRipple}
                  intro
                />
              ) : (
                <img src={devImage} alt="Static grid preview" />
              )}
            </div>
          ) : null}

          {tab === 'terminal' ? (
            live ? (
              <FaultyTerminal
                tint="#A9B59B"
                glyphs={glyphs}
                brightness={brightness}
                curvature={curvature}
                vignette={vignette}
                clickEffect="none"
                mouseStrength={0.15}
                mouseGlow={0.4}
                scanlineIntensity={0.2}
                timeScale={0.3}
                pageLoadAnimation
                lightMode={theme === 'field'}
              />
            ) : (
              <div className="dev-stage__static">
                Static fallback · FaultyTerminal is disabled without WebGL2 or with reduced effects.
              </div>
            )
          ) : null}
        </div>

        <div className="dev-controls">
          {tab === 'particles' ? (
            <>
              <Range label="Count" value={particleCount} min={20} max={400} step={10} onChange={setParticleCount} />
              <Range label="Speed" value={speed} min={0.01} max={0.4} step={0.01} onChange={setSpeed} />
              <Range label="Glow" value={glow} min={0} max={1} step={0.05} onChange={setGlow} />
              <label className="dev-control">
                <span>Drift</span>
                <select value={drift} onChange={(event) => setDrift(event.target.value as typeof drift)}>
                  <option value="up">up</option>
                  <option value="forward">forward</option>
                  <option value="none">none</option>
                </select>
              </label>
              <label className="dev-control dev-control--check">
                <input
                  type="checkbox"
                  checked={connections}
                  onChange={(event) => setConnections(event.target.checked)}
                />
                <span>Connections</span>
              </label>
            </>
          ) : null}

          {tab === 'grid' ? (
            <>
              <Range label="Strength" value={gridStrength} min={0} max={0.3} step={0.01} onChange={setGridStrength} />
              <Range label="Softness" value={gridSoftness} min={0} max={1} step={0.05} onChange={setGridSoftness} />
              <Range label="Chroma" value={gridChroma} min={0} max={1} step={0.05} onChange={setGridChroma} />
              <Range label="Idle" value={gridIdle} min={0} max={0.5} step={0.05} onChange={setGridIdle} />
              <label className="dev-control dev-control--check">
                <input
                  type="checkbox"
                  checked={gridRipple}
                  onChange={(event) => setGridRipple(event.target.checked)}
                />
                <span>Click ripple</span>
              </label>
            </>
          ) : null}

          {tab === 'terminal' ? (
            <>
              <label className="dev-control">
                <span>Glyphs</span>
                <select value={glyphs} onChange={(event) => setGlyphs(event.target.value as typeof glyphs)}>
                  <option value="characters">characters</option>
                  <option value="blocks">blocks</option>
                  <option value="dots">dots</option>
                </select>
              </label>
              <Range label="Brightness" value={brightness} min={0.1} max={1} step={0.05} onChange={setBrightness} />
              <Range label="Curvature" value={curvature} min={0} max={0.3} step={0.01} onChange={setCurvature} />
              <Range label="Vignette" value={vignette} min={0} max={1} step={0.05} onChange={setVignette} />
            </>
          ) : null}
        </div>

        <p className="section__note">
          One effect is mounted at a time. The global “Reduce effects” control and the system
          reduced-motion preference both force the static fallback.
        </p>
      </div>
    </DevChrome>
  )
}

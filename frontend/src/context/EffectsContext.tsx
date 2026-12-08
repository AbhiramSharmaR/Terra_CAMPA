import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from 'react'

const STORAGE_KEY = 'geocam.reduce-effects'

function storedPreference(): boolean {
  try {
    return window.localStorage.getItem(STORAGE_KEY) === 'true'
  } catch {
    return false
  }
}

export function prefersReducedMotion(): boolean {
  if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') {
    return false
  }
  return window.matchMedia('(prefers-reduced-motion: reduce)').matches
}

type EffectsContextValue = {
  reduceEffects: boolean
  setReduceEffects: (value: boolean) => void
  systemReducedMotion: boolean
  effectsEnabled: boolean
}

const EffectsContext = createContext<EffectsContextValue | null>(null)

export function EffectsProvider({ children }: { children: ReactNode }) {
  const [reduceEffects, setReduceState] = useState<boolean>(() => storedPreference())
  const [systemReducedMotion, setSystemReduced] = useState<boolean>(() =>
    prefersReducedMotion(),
  )

  useEffect(() => {
    if (typeof window.matchMedia !== 'function') return undefined
    const query = window.matchMedia('(prefers-reduced-motion: reduce)')
    const update = () => setSystemReduced(query.matches)
    update()
    if (typeof query.addEventListener === 'function') {
      query.addEventListener('change', update)
      return () => query.removeEventListener('change', update)
    }
    return undefined
  }, [])

  const setReduceEffects = useCallback((value: boolean) => {
    setReduceState(value)
    try {
      window.localStorage.setItem(STORAGE_KEY, value ? 'true' : 'false')
    } catch {
      // ignore
    }
  }, [])

  const value = useMemo<EffectsContextValue>(
    () => ({
      reduceEffects,
      setReduceEffects,
      systemReducedMotion,
      effectsEnabled: !reduceEffects && !systemReducedMotion,
    }),
    [reduceEffects, setReduceEffects, systemReducedMotion],
  )

  return <EffectsContext.Provider value={value}>{children}</EffectsContext.Provider>
}

export function useEffects(): EffectsContextValue {
  const context = useContext(EffectsContext)
  if (!context) throw new Error('useEffects must be used inside EffectsProvider')
  return context
}

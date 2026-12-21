import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from 'react'

const STORAGE_KEY = 'geocam.reduce-effects'

function storedPreference(): boolean | null {
  try {
    const value = window.localStorage.getItem(STORAGE_KEY)
    if (value === 'true') return true
    if (value === 'false') return false
    return null
  } catch {
    return null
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
  showEffectsAnyway: boolean
}

const EffectsContext = createContext<EffectsContextValue | null>(null)

/**
 * Effects default ON.  When the OS asks for reduced motion, effects are off
 * unless the visitor uses the persisted "Show effects anyway" override.
 */
export function EffectsProvider({ children }: { children: ReactNode }) {
  const systemAtMount = prefersReducedMotion()
  const storedAtMount = storedPreference()
  const [systemReducedMotion, setSystemReduced] = useState<boolean>(systemAtMount)
  const [reduceEffects, setReduceState] = useState<boolean>(() =>
    storedAtMount !== null ? storedAtMount : systemAtMount,
  )
  // A stored choice always wins over later OS changes.
  const hasStoredRef = useRef(storedAtMount !== null)

  useEffect(() => {
    if (typeof window.matchMedia !== 'function') return undefined
    const query = window.matchMedia('(prefers-reduced-motion: reduce)')
    const update = () => {
      setSystemReduced(query.matches)
      if (!hasStoredRef.current) setReduceState(query.matches)
    }
    update()
    if (typeof query.addEventListener === 'function') {
      query.addEventListener('change', update)
      return () => query.removeEventListener('change', update)
    }
    return undefined
  }, [])

  const setReduceEffects = useCallback((value: boolean) => {
    hasStoredRef.current = true
    setReduceState(value)
    try {
      window.localStorage.setItem(STORAGE_KEY, value ? 'true' : 'false')
    } catch {
      // ignore
    }
  }, [])

  const effectsEnabled = !reduceEffects

  // Mark the document so CSS can render a calm static texture under reduce.
  useEffect(() => {
    const root = document.documentElement
    if (reduceEffects) root.setAttribute('data-effects', 'reduced')
    else root.removeAttribute('data-effects')
  }, [reduceEffects])

  const value = useMemo<EffectsContextValue>(
    () => ({
      reduceEffects,
      setReduceEffects,
      systemReducedMotion,
      effectsEnabled,
      showEffectsAnyway: systemReducedMotion && !reduceEffects,
    }),
    [reduceEffects, setReduceEffects, systemReducedMotion, effectsEnabled],
  )

  return <EffectsContext.Provider value={value}>{children}</EffectsContext.Provider>
}

export function useEffects(): EffectsContextValue {
  const context = useContext(EffectsContext)
  if (!context) throw new Error('useEffects must be used inside EffectsProvider')
  return context
}

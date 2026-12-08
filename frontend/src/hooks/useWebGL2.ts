import { useEffect, useState } from 'react'

let cached: boolean | null = null

export function detectWebGL2(): boolean {
  if (cached !== null) return cached
  if (typeof document === 'undefined') {
    cached = false
    return cached
  }
  try {
    const canvas = document.createElement('canvas')
    const context = canvas.getContext('webgl2')
    cached = Boolean(context)
    if (context && 'getExtension' in context) {
      context.getExtension('WEBGL_lose_context')?.loseContext()
    }
  } catch {
    cached = false
  }
  return cached
}

export function useWebGL2(): boolean {
  const [supported, setSupported] = useState<boolean>(() => detectWebGL2())
  useEffect(() => {
    setSupported(detectWebGL2())
  }, [])
  return supported
}

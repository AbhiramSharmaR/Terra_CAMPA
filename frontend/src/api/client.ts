import createClient from 'openapi-fetch'

import type { paths } from './schema'

export type { components } from './schema'

/**
 * Same-origin by default: the Vite dev server proxies `/api` to the API on
 * http://127.0.0.1:8000 (see vite.config.ts), so the browser never needs CORS.
 * `VITE_API_BASE` is an override for deployments that serve the API elsewhere.
 */
export const API_BASE = (import.meta.env.VITE_API_BASE ?? '').replace(/\/+$/, '')

/** The base URL used for raw fetch calls (preview PNGs, charts, thumbnails). */
export function apiUrl(path: string): string {
  return `${API_BASE}${path}`
}

export const api = createClient<paths>({ baseUrl: API_BASE })
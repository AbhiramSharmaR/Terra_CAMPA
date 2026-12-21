import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import { API_BASE, apiUrl } from '@/api/client'
import { ApiStatusDot } from '@/components/layout/ApiStatus'
import { ErrorScreen } from '@/components/layout/ErrorScreen'
import { EffectsProvider } from '@/context/EffectsContext'
import { ThemeProvider } from '@/context/ThemeContext'

function wrap(node: React.ReactNode) {
  return (
    <ThemeProvider>
      <EffectsProvider>{node}</EffectsProvider>
    </ThemeProvider>
  )
}

describe('same-origin API + dev proxy', () => {
  it('defaults to a relative (proxied) API base', () => {
    expect(API_BASE).toBe('')
    expect(apiUrl('/api/v1/health')).toBe('/api/v1/health')
  })
})

describe('connection-failure UX', () => {
  it('shows the URL, both start commands and exactly one retry button', () => {
    render(wrap(<ErrorScreen onRetry={() => undefined} />))
    expect(screen.getByTestId('error-screen')).toBeInTheDocument()
    expect(screen.getByTestId('error-url')).toHaveTextContent('/api/v1')
    expect(screen.getByText('Windows PowerShell')).toBeInTheDocument()
    expect(screen.getByText('Windows cmd')).toBeInTheDocument()
    expect(screen.getAllByText(/run_api\.py/).length).toBeGreaterThanOrEqual(2)
    expect(screen.getAllByRole('button', { name: 'Try again' })).toHaveLength(1)
    // The error screen is a calm solid panel; the global terminal lives in
    // AppShell and is never duplicated per screen.
    expect(screen.queryByTestId('terminal-fx')).toBeNull()
    expect(screen.queryByTestId('global-terminal')).toBeNull()
  })
})

describe('API status dot', () => {
  it('is green when connected', () => {
    render(<ApiStatusDot state="ok" />)
    expect(screen.getByTestId('api-status')).toHaveAttribute('data-state', 'ok')
    expect(screen.getByText(/connected/i)).toBeInTheDocument()
  })

  it('is amber when connected but runs are disabled, with the reason in the title', () => {
    render(<ApiStatusDot state="disabled" reason="GEOCAM_PIPELINE_PYTHON is not set" />)
    const dot = screen.getByTestId('api-status')
    expect(dot).toHaveAttribute('data-state', 'disabled')
    expect(dot.getAttribute('title')).toContain('GEOCAM_PIPELINE_PYTHON is not set')
  })

  it('is red when unreachable', () => {
    render(<ApiStatusDot state="down" />)
    expect(screen.getByTestId('api-status')).toHaveAttribute('data-state', 'down')
    expect(screen.getByText(/unreachable/i)).toBeInTheDocument()
  })
})
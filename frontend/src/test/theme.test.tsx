import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it } from 'vitest'

import { ThemeProvider, useTheme } from '@/context/ThemeContext'

function Probe() {
  const { theme, toggleTheme } = useTheme()
  return (
    <div>
      <span data-testid="theme">{theme}</span>
      <button type="button" onClick={toggleTheme}>
        toggle
      </button>
    </div>
  )
}

describe('theme', () => {
  beforeEach(() => {
    window.localStorage.clear()
  })

  it('defaults to the system theme and persists a toggle', async () => {
    const user = userEvent.setup()
    render(
      <ThemeProvider>
        <Probe />
      </ThemeProvider>,
    )

    expect(screen.getByTestId('theme')).toHaveTextContent('field')

    await user.click(screen.getByRole('button', { name: 'toggle' }))

    expect(screen.getByTestId('theme')).toHaveTextContent('canopy')
    expect(window.localStorage.getItem('geocam.theme')).toBe('canopy')
    expect(document.documentElement.getAttribute('data-theme')).toBe('canopy')
  })

  it('restores a stored theme', () => {
    window.localStorage.setItem('geocam.theme', 'canopy')
    render(
      <ThemeProvider>
        <Probe />
      </ThemeProvider>,
    )
    expect(screen.getByTestId('theme')).toHaveTextContent('canopy')
  })
})

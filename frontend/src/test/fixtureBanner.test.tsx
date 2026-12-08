import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import { FixtureBanner } from '@/components/layout/FixtureBanner'
import { FIXTURE_BANNER } from '@/copy'

describe('fixture banner', () => {
  it('appears whenever fixture data is present', () => {
    render(<FixtureBanner visible />)
    expect(screen.getByRole('status')).toHaveTextContent(FIXTURE_BANNER)
  })

  it('is absent for a real registry', () => {
    render(<FixtureBanner visible={false} />)
    expect(screen.queryByRole('status')).toBeNull()
  })
})

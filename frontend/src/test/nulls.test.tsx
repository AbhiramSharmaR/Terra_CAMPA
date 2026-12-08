import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import { SourceValue } from '@/components/common/SourceValue'
import { NOT_AVAILABLE } from '@/copy'

describe('source values', () => {
  it('labels a null field explicitly', () => {
    render(<SourceValue value={null} />)
    expect(screen.getByText(NOT_AVAILABLE)).toBeInTheDocument()
  })

  it('labels an empty string explicitly', () => {
    render(<SourceValue value="" />)
    expect(screen.getByText(NOT_AVAILABLE)).toBeInTheDocument()
  })

  it('renders a recorded value unchanged', () => {
    render(<SourceValue value="Karnataka" />)
    expect(screen.getByText('Karnataka')).toBeInTheDocument()
    expect(screen.queryByText(NOT_AVAILABLE)).toBeNull()
  })
})

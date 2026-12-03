import { render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { BriefingPanel } from './BriefingPanel'

const mockUseBriefing = vi.fn()

vi.mock('../../api/queries', () => ({
  useBriefing: () => mockUseBriefing(),
}))

vi.mock('../../hooks/useNow', () => ({
  useNow: () => Date.parse('2026-12-03T14:15:00Z'),
}))

describe('BriefingPanel', () => {
  it('renders the latest passing briefing, model and countdown', () => {
    mockUseBriefing.mockReturnValue({
      data: {
        generated_at: '2026-12-03T14:01:00Z',
        window_end: '2026-12-03T14:00:00Z',
        model: 'llama-3.3-70b-versatile',
        content_md: 'Traffic tracks **9,412** aircraft.\n\n- LOWW reports VFR.',
        next_at: '2026-12-03T14:31:00Z',
      },
      isPending: false,
      isError: false,
      error: null,
      refetch: vi.fn(),
    })

    render(<BriefingPanel />)

    expect(screen.getByText(/llama-3.3-70b-versatile/)).toBeInTheDocument()
    expect(screen.getByText('9,412')).toBeInTheDocument()
    expect(screen.getByText('LOWW reports VFR.')).toBeInTheDocument()
    expect(screen.getByText('next in 16m 00s')).toBeInTheDocument()
  })
})

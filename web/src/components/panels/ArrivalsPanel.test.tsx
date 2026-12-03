import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { ArrivalsPanel } from './ArrivalsPanel'

vi.mock('../../api/queries', () => ({
  useArrivals: () => ({
    data: {
      airport_icao: 'LOWW',
      generated_at: '2026-12-03T14:00:00Z',
      flights: [
        {
          icao24: '440123',
          callsign: 'AUA92',
          dep_icao: 'LGAV',
          eta_p10: '2026-12-03T14:19:00Z',
          eta_p50: '2026-12-03T14:22:00Z',
          eta_p90: '2026-12-03T14:25:00Z',
          distance_km: 182.4,
          phase: 'descent',
        },
      ],
    },
    isPending: false,
    isError: false,
  }),
}))

describe('ArrivalsPanel', () => {
  it('shows p50 with p10-p90 range and selects the aircraft on row click', () => {
    const onSelect = vi.fn()
    render(<ArrivalsPanel onSelectAircraft={onSelect} />)

    expect(screen.getByText('AUA92')).toBeInTheDocument()
    expect(screen.getByText(/15:19–15:25 · 182 km/)).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: 'Select aircraft AUA92' }))
    expect(onSelect).toHaveBeenCalledWith('440123')
  })
})

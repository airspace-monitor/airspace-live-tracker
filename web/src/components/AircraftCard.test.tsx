import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import type { Aircraft } from '../lib/aircraft'
import { AircraftCard } from './AircraftCard'

vi.mock('../api/queries', () => ({
  useAircraft: () => ({
    data: {
      icao24: 'abc123',
      callsign: 'AUA1',
      registration: 'OE-LBA',
      typecode: 'A320',
      operator: 'Austrian',
      airline: 'Austrian Airlines',
      last_state: {
        time: '2026-11-24T12:00:00Z',
        lon: 16.3,
        lat: 48.2,
        alt_m: 10000,
        vel_ms: 200,
        track_deg: 90,
        vrate_ms: 5,
        pos_age_s: 2,
      },
      flight: {
        flight_id: '00000000-0000-0000-0000-000000000000',
        first_seen: null,
        dep_icao: 'LOWW',
        dep_source: 'opensky',
      },
      destination: {
        predicted_at: '2026-11-24T12:00:00Z',
        method: 'route_lookup',
        candidates: [{ icao: 'LOWG', p: 0.9 }],
      },
      eta: null,
      airports: {
        LOWW: { name: 'Vienna International Airport', iata: 'VIE', country: 'Austria' },
        LOWG: { name: 'Graz Airport', iata: 'GRZ', country: 'Austria' },
      },
    },
    isPending: false,
    isError: false,
  }),
}))

const AIRCRAFT: Aircraft = {
  icao24: 'abc123',
  callsign: 'AUA1',
  lon: 16.3,
  lat: 48.2,
  alt_m: 10000,
  vel_ms: 200,
  track_deg: 90,
  vrate_ms: 5,
  on_ground: false,
  pos_age_s: 2,
}

describe('AircraftCard', () => {
  it('shows the identity, units and honest M4 placeholders', () => {
    render(<AircraftCard aircraft={AIRCRAFT} onClose={vi.fn()} />)

    expect(screen.getByText('AUA1')).toBeInTheDocument()
    expect(screen.getByText('A320 · OE-LBA · Austrian Airlines')).toBeInTheDocument()
    expect(screen.getByText('10,000 m')).toBeInTheDocument()
    expect(screen.getByText('720 km/h')).toBeInTheDocument()
    expect(screen.getByText('+5.0 m/s')).toBeInTheDocument()
    expect(screen.getByText('LOWW')).toBeInTheDocument()
    expect(screen.getByText('LOWG')).toBeInTheDocument()
    expect(screen.getByText('No ETA — not an inbound candidate')).toBeInTheDocument()

    fireEvent.mouseEnter(screen.getByText('LOWG'))
    const tooltip = screen.getByRole('tooltip')
    expect(tooltip).toHaveTextContent('LOWG · GRZ')
    expect(tooltip).toHaveTextContent('Graz Airport')
    expect(tooltip).toHaveTextContent('Austria')
  })

  it('closes from the button', () => {
    const onClose = vi.fn()
    render(<AircraftCard aircraft={AIRCRAFT} onClose={onClose} />)

    fireEvent.click(screen.getByRole('button', { name: 'Close aircraft card' }))
    expect(onClose).toHaveBeenCalledOnce()
  })
})

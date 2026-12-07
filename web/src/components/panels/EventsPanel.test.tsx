import { fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { EventsPanel } from './EventsPanel'

const SAMPLE_PAGES = [
  {
    events: [
      {
        event_id: 336,
        ts: '2026-11-18T16:58:30Z',
        kind: 'collector_gap',
        severity: 'warn' as const,
        title: 'No data from pi-daniel since 2026-11-18 16:58 UTC',
        icao24: null,
        airport_icao: null,
        lon: null,
        lat: null,
      },
      {
        event_id: 400,
        ts: '2026-11-23T12:23:55Z',
        kind: 'squawk_7500',
        severity: 'alert' as const,
        title: 'Squawk 7500 unlawful interference (GAM332A)',
        icao24: '3f9f9c',
        airport_icao: null,
        lon: 16.6,
        lat: 48.1,
      },
      {
        event_id: 401,
        ts: '2026-11-23T13:07:00Z',
        kind: 'go_around',
        severity: 'warn' as const,
        title: 'Go-around at LHBP (ELJ502)',
        icao24: '4d2116',
        airport_icao: 'LHBP',
        lon: 19.26,
        lat: 47.43,
      },
    ],
    next_cursor: null,
  },
]

const mockUseEventsInfinite = vi.fn()

vi.mock('../../api/queries', () => ({
  useEventsInfinite: () => mockUseEventsInfinite(),
}))

function baseQueryState(overrides: Record<string, unknown> = {}) {
  return {
    data: { pages: SAMPLE_PAGES },
    isPending: false,
    isError: false,
    isFetchNextPageError: false,
    refetch: vi.fn(),
    fetchNextPage: vi.fn(),
    hasNextPage: false,
    isFetchingNextPage: false,
    ...overrides,
  }
}

describe('EventsPanel', () => {
  beforeEach(() => {
    mockUseEventsInfinite.mockReturnValue(baseQueryState())
  })

  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it('renders a severity, kind, Vienna time and title', () => {
    render(<EventsPanel />)

    expect(
      screen.getByText('No data from pi-daniel since 2026-11-18 16:58 UTC'),
    ).toBeInTheDocument()
    expect(screen.getAllByText('warn')).toHaveLength(2)
    expect(screen.getByText('collector gap')).toBeInTheDocument()
    expect(screen.getByText('18 Nov, 17:58 CET')).toBeInTheDocument()
  })

  it('explains a squawk number on hover', () => {
    render(<EventsPanel />)

    fireEvent.mouseEnter(screen.getByText('7500'))

    expect(screen.getByRole('tooltip')).toHaveTextContent('Unlawful interference (hijacking)')
  })

  it('calls onLocate for an event with coordinates', () => {
    const onLocate = vi.fn()
    render(<EventsPanel onLocate={onLocate} />)

    fireEvent.click(
      screen.getByRole('button', { name: 'Fly to Squawk 7500 unlawful interference (GAM332A)' }),
    )

    expect(onLocate).toHaveBeenCalledWith(16.6, 48.1)
  })

  it('explains go-around meaning and trigger on hover and filters by category', () => {
    render(<EventsPanel />)

    fireEvent.mouseEnter(screen.getByText('go around'))
    const tooltip = screen.getByRole('tooltip')
    expect(tooltip).toHaveTextContent('aborted its landing approach')
    expect(tooltip).toHaveTextContent('Triggered when')

    fireEvent.click(screen.getByRole('button', { name: 'Go-arounds' }))
    expect(screen.getByText('Go-around at LHBP (ELJ502)')).toBeInTheDocument()
    expect(
      screen.queryByText('No data from pi-daniel since 2026-11-18 16:58 UTC'),
    ).not.toBeInTheDocument()
  })

  it('keeps loaded events visible when loading an older page fails', () => {
    const fetchNextPage = vi.fn()
    mockUseEventsInfinite.mockReturnValue(
      baseQueryState({
        isError: true,
        isFetchNextPageError: true,
        hasNextPage: true,
        fetchNextPage,
      }),
    )

    render(<EventsPanel />)

    expect(screen.getByText('Go-around at LHBP (ELJ502)')).toBeInTheDocument()
    expect(screen.getByText('Could not load older events.')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Retry loading older events' }))
    expect(fetchNextPage).toHaveBeenCalledTimes(1)
  })

  it('disables IntersectionObserver auto-paging while a category filter is active', () => {
    const observe = vi.fn()
    const disconnect = vi.fn()
    const MockObserver = vi.fn(function (this: unknown) {
      return { observe, disconnect }
    })
    vi.stubGlobal('IntersectionObserver', MockObserver)

    mockUseEventsInfinite.mockReturnValue(
      baseQueryState({
        hasNextPage: true,
        fetchNextPage: vi.fn().mockResolvedValue({
          isError: false,
          hasNextPage: false,
          data: { pages: SAMPLE_PAGES },
        }),
      }),
    )

    render(<EventsPanel />)
    expect(observe).toHaveBeenCalledTimes(1)

    fireEvent.click(screen.getByRole('button', { name: 'Go-arounds' }))
    expect(disconnect).toHaveBeenCalledTimes(1)
    expect(observe).toHaveBeenCalledTimes(1)
  })

  it('gently scans multiple pages when switching to a sparse filter and stops at the cap', async () => {
    const fetchNextPage = vi.fn().mockResolvedValue({
      isError: false,
      hasNextPage: true,
      data: { pages: SAMPLE_PAGES },
    })
    mockUseEventsInfinite.mockReturnValue(
      baseQueryState({
        hasNextPage: true,
        fetchNextPage,
      }),
    )

    render(<EventsPanel />)
    fireEvent.click(screen.getByRole('button', { name: 'Go-arounds' }))

    await vi.waitFor(() => {
      // 1 page already loaded -> scans up to 4 more pages (5 total max)
      expect(fetchNextPage).toHaveBeenCalledTimes(4)
    })
  })

  it('formats anomaly events with human-readable headlines, status pills, and demoted H3/sigma metadata', () => {
    mockUseEventsInfinite.mockReturnValue(
      baseQueryState({
        data: {
          pages: [
            {
              events: [
                {
                  event_id: 501,
                  ts: '2026-11-23T14:00:00Z',
                  kind: 'anomaly_start',
                  severity: 'warn' as const,
                  title: 'Unusually busy near H3 84195abffffffff (+5.6σ)',
                  icao24: null,
                  airport_icao: null,
                  lon: 16.4,
                  lat: 48.2,
                },
                {
                  event_id: 502,
                  ts: '2026-11-23T14:30:00Z',
                  kind: 'anomaly_end',
                  severity: 'info' as const,
                  title: 'Unusually busy near H3 84195abffffffff (+1.1σ)',
                  icao24: null,
                  airport_icao: null,
                  lon: 16.4,
                  lat: 48.2,
                },
              ],
              next_cursor: null,
            },
          ],
        },
      }),
    )

    render(<EventsPanel onLocate={vi.fn()} />)

    expect(screen.getByText('High Traffic Density Sector')).toBeInTheDocument()
    expect(screen.getByText('High Traffic Sector Normalized')).toBeInTheDocument()
    expect(screen.getByText('Active')).toBeInTheDocument()
    expect(screen.getByText('Resolved')).toBeInTheDocument()
    expect(screen.getAllByText('H3 84195abffffffff')).toHaveLength(2)
    expect(screen.getByText('+5.6σ')).toBeInTheDocument()
  })
})

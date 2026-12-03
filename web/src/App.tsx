import { lazy, Suspense, useCallback, useState } from 'react'
import { BottomSheet } from './components/BottomSheet'
import { Footer } from './components/Footer'
import { Header } from './components/Header'
import { SidePanel } from './components/SidePanel'
import { useLiveStream } from './hooks/useLiveStream'
import { useMediaQuery } from './hooks/useMediaQuery'
import type { MapFocus } from './lib/mapFocus'
import { DEFAULT_TAB, type TabId } from './lib/panels'

// Lazy boundary: MapLibre/deck.gl must stay out of the shell bundle (M2.5).
const MapPane = lazy(() => import('./components/MapPane'))

function MapFallback() {
  return <div className="h-full w-full animate-pulse bg-land" aria-label="Loading map" />
}

export default function App() {
  const [tab, setTab] = useState<TabId>(DEFAULT_TAB)
  const [focus, setFocus] = useState<MapFocus | null>(null)
  const [selectedIcao24, setSelectedIcao24] = useState<string | null>(null)
  const [flyToSelectedNonce, setFlyToSelectedNonce] = useState(0)
  const [sheetExpanded, setSheetExpanded] = useState(true)
  const desktop = useMediaQuery('(min-width: 900px)')
  const locate = useCallback(
    (lon: number, lat: number) => {
      setFocus({ lon, lat, nonce: Date.now() })
      // Get the sheet out of the way so the fly-to target is visible.
      if (!desktop) setSheetExpanded(false)
    },
    [desktop],
  )
  const selectFromPanel = useCallback(
    (icao24: string) => {
      setSelectedIcao24(icao24.toLowerCase())
      setFlyToSelectedNonce((n) => n + 1)
      if (!desktop) setSheetExpanded(false)
    },
    [desktop],
  )
  useLiveStream()

  return (
    <div className="flex h-dvh flex-col overflow-hidden bg-bg text-text">
      <Header />

      <main
        className={
          desktop
            ? 'grid min-h-0 flex-1 grid-cols-[minmax(0,1fr)_380px]'
            : 'relative min-h-0 flex-1'
        }
      >
        <div className="relative h-full min-h-0">
          <Suspense fallback={<MapFallback />}>
            <MapPane
              focus={focus}
              selectedIcao24={selectedIcao24}
              flyToSelectedNonce={flyToSelectedNonce}
              onSelectAircraft={setSelectedIcao24}
            />
          </Suspense>
        </div>

        {desktop ? (
          <SidePanel
            active={tab}
            onChange={setTab}
            onLocate={locate}
            onSelectAircraft={selectFromPanel}
          />
        ) : (
          <BottomSheet
            active={tab}
            onChange={setTab}
            onLocate={locate}
            onSelectAircraft={selectFromPanel}
            expanded={sheetExpanded}
            onExpandedChange={setSheetExpanded}
          />
        )}
      </main>

      <Footer />
    </div>
  )
}

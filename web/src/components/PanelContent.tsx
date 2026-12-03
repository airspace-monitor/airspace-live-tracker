import type { TabId } from '../lib/panels'
import { ArrivalsPanel } from './panels/ArrivalsPanel'
import { AskPanel } from './panels/AskPanel'
import { BriefingPanel } from './panels/BriefingPanel'
import { EventsPanel } from './panels/EventsPanel'

interface PanelContentProps {
  tab: TabId
  onLocate?: (lon: number, lat: number) => void
  onSelectAircraft?: (icao24: string) => void
}

export function PanelContent({ tab, onLocate, onSelectAircraft }: PanelContentProps) {
  switch (tab) {
    case 'briefing':
      return <BriefingPanel />
    case 'ask':
      return <AskPanel />
    case 'arrivals':
      return <ArrivalsPanel onSelectAircraft={onSelectAircraft} />
    case 'events':
      return <EventsPanel onLocate={onLocate} />
  }
}

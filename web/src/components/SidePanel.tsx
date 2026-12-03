import type { TabId } from '../lib/panels'
import { PanelStack } from './PanelStack'
import { Tabs } from './Tabs'

interface SidePanelProps {
  active: TabId
  onChange: (tab: TabId) => void
  onLocate?: (lon: number, lat: number) => void
  onSelectAircraft?: (icao24: string) => void
}

export function SidePanel({ active, onChange, onLocate, onSelectAircraft }: SidePanelProps) {
  return (
    <aside className="flex min-h-0 flex-col border-l border-border bg-panel">
      <Tabs active={active} onChange={onChange} idPrefix="side" />
      <PanelStack
        active={active}
        idPrefix="side"
        onLocate={onLocate}
        onSelectAircraft={onSelectAircraft}
      />
    </aside>
  )
}

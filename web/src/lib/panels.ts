/**
 * Panel order follows docs/08-frontend.md. Events remains the default so the initial view
 * always shows live operational activity even before an LLM API key is configured.
 */
export const TABS = [
  { id: 'briefing', label: 'Briefing' },
  { id: 'ask', label: 'Ask' },
  { id: 'arrivals', label: 'Arrivals' },
  { id: 'events', label: 'Events' },
] as const

export type TabId = (typeof TABS)[number]['id']

export const DEFAULT_TAB: TabId = 'events'

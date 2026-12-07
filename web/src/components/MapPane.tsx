import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  Map as MapLibreMap,
  NavigationControl,
  type IControl,
  type MapMouseEvent,
} from 'maplibre-gl'
import { MapboxOverlay } from '@deck.gl/mapbox'
import 'maplibre-gl/dist/maplibre-gl.css'
import './map.css'
import { useAircraftTrack, useAnomalies, useLiveSnapshot } from '../api/queries'
import type { AnomalyCell } from '../api/types'
import { MAP_STYLE } from '../lib/basemap'
import { parseAircraft, type Aircraft } from '../lib/aircraft'
import type { MapFocus } from '../lib/mapFocus'
import { aircraftLayer } from '../map/aircraftLayer'
import { anomalyLayer } from '../map/anomalyLayer'
import { advanceMotion, updateMotion, type MotionAircraft } from '../map/motion'
import { buildTrail, liveGapDegrees, liveTailSegment, selectedHaloLayer, trailLayer, type TrailSegment } from '../map/trailLayer'
import { AircraftCard } from './AircraftCard'
import { AltitudeLegend } from './AltitudeLegend'
import { AnomalyLegend } from './AnomalyLegend'

interface MapPaneProps {
  focus?: MapFocus | null
  selectedIcao24?: string | null
  flyToSelectedNonce?: number
  onSelectAircraft?: (icao24: string | null) => void
}

export default function MapPane({
  focus = null,
  selectedIcao24 = null,
  flyToSelectedNonce = 0,
  onSelectAircraft,
}: MapPaneProps) {
  const containerRef = useRef<HTMLDivElement>(null)
  const overlayRef = useRef<MapboxOverlay | null>(null)
  const mapRef = useRef<MapLibreMap | null>(null)
  const motionRef = useRef<MotionAircraft[]>([])
  const trailRef = useRef<TrailSegment[]>([])
  const anomalyRef = useRef<AnomalyCell[]>([])
  const selectedIdRef = useRef<string | null>(selectedIcao24)
  const onSelectRef = useRef(onSelectAircraft)
  const lastFlownNonceRef = useRef(0)
  const focusRef = useRef<MapFocus | null>(focus)
  const revisionRef = useRef(0)
  const rafRef = useRef<number | null>(null)
  const lastFrameRef = useRef(0)
  const lastSnapshotRef = useRef<string | null>(null)
  const { data } = useLiveSnapshot()
  const anomalies = useAnomalies()
  const [zoom, setZoom] = useState(4)
  const track = useAircraftTrack(selectedIcao24)

  const aircraft = useMemo(() => (data ? parseAircraft(data) : []), [data])
  const liveSelected = selectedIcao24
    ? (aircraft.find((row) => row.icao24 === selectedIcao24) ?? null)
    : null

  const applyAircraft = useCallback(() => {
    const overlay = overlayRef.current
    if (!overlay) return
    revisionRef.current += 1
    const selectedMotion = selectedIdRef.current
      ? (motionRef.current.find((row) => row.icao24 === selectedIdRef.current) ?? null)
      : null
    const layers = []
    let trail = trailRef.current
    if (anomalyRef.current.length > 0) layers.push(anomalyLayer(anomalyRef.current))
    if (selectedMotion) {
      const map = mapRef.current
      const gap = map ? liveGapDegrees(selectedMotion.lat, map.getZoom()) : undefined
      const live = liveTailSegment(
        trail,
        [selectedMotion.lon, selectedMotion.lat],
        selectedMotion.alt_m,
        gap,
      )
      if (live) trail = [...trail, live]
    }
    if (trail.length > 0) layers.push(trailLayer(trail))
    layers.push(selectedHaloLayer(selectedMotion))
    layers.push(
      aircraftLayer(
        motionRef.current,
        (icao24) => {
          const map = mapRef.current
          if (map) map.getCanvasContainer().style.cursor = icao24 ? 'pointer' : ''
        },
        revisionRef.current,
      ),
    )
    overlay.setProps({ layers })
  }, [])

  useEffect(() => {
    onSelectRef.current = onSelectAircraft
  }, [onSelectAircraft])

  useEffect(() => {
    selectedIdRef.current = selectedIcao24
    if (!selectedIcao24) trailRef.current = []
    applyAircraft()
  }, [selectedIcao24, applyAircraft])

  useEffect(() => {
    trailRef.current = buildTrail(track.data?.points ?? [])
    applyAircraft()
  }, [track.data, applyAircraft])

  useEffect(() => {
    anomalyRef.current = anomalies.data?.cells ?? []
    applyAircraft()
  }, [anomalies.data, applyAircraft])

  const flyTo = useCallback((target: MapFocus) => {
    const map = mapRef.current
    if (!map) return
    map.flyTo({
      center: [target.lon, target.lat],
      zoom: Math.max(map.getZoom(), 8),
      duration: 1200,
      essential: true,
    })
  }, [])

  useEffect(() => {
    focusRef.current = focus
    if (focus) flyTo(focus)
  }, [focus, flyTo])

  useEffect(() => {
    if (!flyToSelectedNonce || !selectedIcao24) return
    if (flyToSelectedNonce === lastFlownNonceRef.current) return
    const match = aircraft.find((row) => row.icao24 === selectedIcao24)
    if (!match) return
    lastFlownNonceRef.current = flyToSelectedNonce
    flyTo({ lon: match.lon, lat: match.lat, nonce: flyToSelectedNonce })
  }, [flyToSelectedNonce, selectedIcao24, aircraft, flyTo])

  // Merge each snapshot into the interpolation state, then let the animation loop
  // advance it. A repeated snapshot_time (SSE open/refetch) is ignored.
  useEffect(() => {
    if (!data) return
    const snapshotTime = data.snapshot_time
    if (snapshotTime === lastSnapshotRef.current) return
    lastSnapshotRef.current = snapshotTime
    const snapshotTimeMs = Date.parse(snapshotTime)
    motionRef.current = updateMotion(
      motionRef.current,
      aircraft,
      snapshotTimeMs,
      performance.now(),
      Date.now(),
    )
    applyAircraft()
  }, [aircraft, data, applyAircraft])

  useEffect(() => {
    const loop = (time: number) => {
      rafRef.current = requestAnimationFrame(loop)
      if (time - lastFrameRef.current < 1000 / 60) return
      lastFrameRef.current = time
      motionRef.current = advanceMotion(motionRef.current, time)
      applyAircraft()
    }
    rafRef.current = requestAnimationFrame(loop)
    return () => {
      if (rafRef.current !== null) cancelAnimationFrame(rafRef.current)
      rafRef.current = null
    }
  }, [applyAircraft])

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') onSelectRef.current?.(null)
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [])

  useEffect(() => {
    const container = containerRef.current
    if (!container) return

    // Cap the backing store: 2x-3x displays spend 2-4x the fragments for little map detail.
    const pixelRatio = Math.min(window.devicePixelRatio, 1.5)

    const map = new MapLibreMap({
      container,
      style: MAP_STYLE,
      center: [16.37, 48.21],
      zoom: 4.2,
      attributionControl: false,
      pixelRatio,
      fadeDuration: 0,
      renderWorldCopies: false,
    })
    map.addControl(new NavigationControl({ showCompass: false }), 'top-right')
    mapRef.current = map
    if (focusRef.current) flyTo(focusRef.current)

    const updateZoom = () => setZoom(map.getZoom())
    map.on('zoomend', updateZoom)
    updateZoom()

    const overlay = new MapboxOverlay({
      interleaved: false,
      useDevicePixels: pixelRatio,
      layers: [],
    })
    map.addControl(overlay as unknown as IControl)
    overlayRef.current = overlay
    applyAircraft()

    const onClick = (event: MapMouseEvent) => {
      const picked = overlay.pickObject({
        x: event.point.x,
        y: event.point.y,
        radius: 10,
        layerIds: ['aircraft'],
      })
      onSelectRef.current?.((picked?.object as Aircraft | undefined)?.icao24 ?? null)
    }

    map.on('click', onClick)

    return () => {
      map.off('click', onClick)
      map.off('zoomend', updateZoom)
      map.getCanvasContainer().style.cursor = ''
      mapRef.current = null
      overlayRef.current = null
      map.remove()
    }
  }, [applyAircraft, flyTo])

  return (
    <div className="relative h-full w-full">
      <div ref={containerRef} className="h-full w-full" />

      <div className="glass-panel pointer-events-none absolute left-3 top-3 z-20 flex items-center gap-2 rounded-xl px-3 py-1.5 text-[11px] font-medium tracking-wide text-muted tabular-nums">
        <span className="h-1.5 w-1.5 rounded-full bg-accent/80" aria-hidden="true" />
        <span className="text-text">Europe</span>
        <span aria-hidden="true" className="h-2.5 w-px bg-border-strong" />
        <span className="font-mono text-[10px] uppercase tracking-wider text-muted tabular-nums">
          zoom {Math.round(zoom)}
        </span>
      </div>

      {liveSelected ? (
        <AircraftCard aircraft={liveSelected} onClose={() => onSelectAircraft?.(null)} />
      ) : null}

      {anomalies.data ? <AnomalyLegend data={anomalies.data} visible /> : null}
      <AltitudeLegend />
    </div>
  )
}

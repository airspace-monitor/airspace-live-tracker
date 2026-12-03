import { PolygonLayer } from '@deck.gl/layers'
import { cellToBoundary } from 'h3-js'
import type { AnomalyCell } from '../api/types'

// Matches --anom-high (#c49bff) and --anom-low (#3d6fd9) in docs/08-frontend.md.
const HIGH: [number, number, number] = [196, 155, 255]
const LOW: [number, number, number] = [61, 111, 217]

export function anomalyColor(cell: AnomalyCell): [number, number, number, number] {
  const [r, g, b] = cell.direction === 'high' ? HIGH : LOW
  return [r, g, b, Math.round(Math.min(0.15 + 0.1 * Math.abs(cell.z), 0.6) * 255)]
}

/** H3 cells are converted to lon/lat rings; the historical trail and aircraft stay on top. */
export function anomalyLayer(cells: AnomalyCell[], visible = true) {
  return new PolygonLayer<AnomalyCell>({
    id: 'anomaly-heatmap',
    data: visible ? cells : [],
    getPolygon: (cell) => cellToBoundary(cell.h3).map(([lat, lon]) => [lon, lat]),
    getFillColor: anomalyColor,
    getLineColor: (cell): [number, number, number, number] =>
      cell.persistent ? [255, 255, 255, 40] : [255, 255, 255, 130],
    getLineWidth: 1,
    lineWidthUnits: 'pixels',
    stroked: true,
    filled: true,
    pickable: false,
    updateTriggers: {
      getFillColor: [cells],
      getLineColor: [cells],
    },
  })
}

import { H3HexagonLayer } from '@deck.gl/geo-layers'
import type { AnomalyCell } from '../api/types'

const HIGH: [number, number, number] = [214, 69, 69]
const LOW: [number, number, number] = [74, 144, 226]

export function anomalyColor(cell: AnomalyCell): [number, number, number, number] {
  const [r, g, b] = cell.direction === 'high' ? HIGH : LOW
  return [r, g, b, Math.round(Math.min(0.15 + 0.1 * Math.abs(cell.z), 0.6) * 255)]
}

export function anomalyLayer(cells: AnomalyCell[], visible = true) {
  return new H3HexagonLayer<AnomalyCell>({
    id: 'anomaly-heatmap',
    data: visible ? cells : [],
    getHexagon: (cell) => cell.h3,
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

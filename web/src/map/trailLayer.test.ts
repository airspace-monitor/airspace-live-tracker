import { describe, expect, it } from 'vitest'
import {
  buildTrail,
  liveGapDegrees,
  liveTailSegment,
  LIVE_TRAIL_MAX_GAP_DEG,
} from './trailLayer'

describe('buildTrail', () => {
  it('builds one segment per consecutive pair and uses the destination altitude', () => {
    const segments = buildTrail([
      [100, 16.0, 48.0, 1000],
      [160, 16.1, 48.1, null],
      [220, 16.2, 48.2, 11000],
    ])

    expect(segments).toEqual([
      { from: [16.0, 48.0], to: [16.1, 48.1], alt_m: 1000 },
      { from: [16.1, 48.1], to: [16.2, 48.2], alt_m: 11000 },
    ])
  })

  it('skips non-finite coordinates', () => {
    const segments = buildTrail([
      [100, 16.0, 48.0, 1000],
      [160, Number.NaN, 48.1, 2000],
      [220, 16.2, 48.2, 3000],
    ])
    expect(segments).toEqual([])
  })
})

describe('liveTailSegment', () => {
  it('uses a capped geographic gap at low zoom and pixels at high zoom', () => {
    expect(liveGapDegrees(48, 4)).toBe(LIVE_TRAIL_MAX_GAP_DEG)
    const highZoom = liveGapDegrees(48, 16)
    expect(highZoom).toBeGreaterThan(0)
    expect(highZoom).toBeLessThan(LIVE_TRAIL_MAX_GAP_DEG)
  })

  it('extends the newest trail point most of the way to the moving aircraft', () => {
    const segments = buildTrail([
      [100, 16.0, 48.0, 1000],
      [160, 16.1, 48.1, 2000],
    ])

    const live = liveTailSegment(segments, [16.2, 48.2], 3000)

    expect(live?.from).toEqual([16.1, 48.1])
    expect(live?.to[0]).toBeCloseTo(16.1986, 3)
    expect(live?.to[1]).toBeCloseTo(48.1986, 3)
    expect(live?.alt_m).toBe(3000)
  })

  it('does not create a segment when there is no history or no movement', () => {
    expect(liveTailSegment([], [16.2, 48.2], 3000)).toBeNull()

    const segments = buildTrail([[100, 16.0, 48.0, 1000]])
    expect(liveTailSegment(segments, [16.0, 48.0], 1000)).toBeNull()
  })
})

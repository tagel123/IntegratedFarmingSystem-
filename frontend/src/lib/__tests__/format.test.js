import { describe, expect, it } from 'vitest'
import { STATUS_COLORS, STATUS_ORDER, colorRamp, fmt } from '../format'

describe('format helpers', () => {
  it('formats numbers and blanks', () => {
    expect(fmt(1.23456, 2)).toBe('1.23')
    expect(fmt(null)).toBe('–')
    expect(fmt(NaN)).toBe('–')
  })
  it('has a colour for all six irrigation statuses', () => {
    for (const s of ['NORMAL', 'MONITOR', 'IRRIGATION REQUIRED', 'RAINFALL DELAY', 'SENSOR WARNING', 'SYSTEM ERROR']) {
      expect(STATUS_COLORS[s]).toMatch(/^#/)
    }
    expect(STATUS_ORDER.length).toBe(6)
  })
  it('clamps the colour ramp', () => {
    expect(colorRamp(-10, 0, 1)).toBe(colorRamp(0, 0, 1))
    expect(colorRamp(10, 0, 1)).toBe(colorRamp(1, 0, 1))
  })
})

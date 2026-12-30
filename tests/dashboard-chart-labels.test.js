import { describe, expect, it } from 'vitest';
import { HBAR_CATEGORY_Y } from '../js/dashboard-charts.js';

describe('horizontal dashboard bar category axis', () => {
  it('draws every category tick with even padding', () => {
    expect(HBAR_CATEGORY_Y.clip).toBe(false);
    expect(HBAR_CATEGORY_Y.ticks.autoSkip).toBe(false);
    expect(HBAR_CATEGORY_Y.ticks.padding).toBe(4);
    expect(HBAR_CATEGORY_Y.ticks.crossAlign).toBe('near');
    expect(HBAR_CATEGORY_Y.grid.display).toBe(false);
  });
});

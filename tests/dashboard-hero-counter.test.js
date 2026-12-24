/**
 * heroCounterAction: dashboard hero total must never be reset to the old value
 * and left there (custom game added off the dashboard, reduced motion, hidden tab).
 */

import { describe, expect, it } from 'vitest';
import { heroCounterAction } from '../js/dashboard-shared.js';

const fmt = (n) => Math.round(n).toLocaleString('en-US');

describe('heroCounterAction', () => {
  it('animates up to the new total when the node still shows the old one (add on another tab)', () => {
    expect(
      heroCounterAction({ prev: 1946, to: 1947, animating: false, currentText: '1,946', format: fmt }),
    ).toBe('animate');
  });

  it('leaves the node alone when a flash already settled on the new total', () => {
    expect(
      heroCounterAction({ prev: 1946, to: 1947, animating: false, currentText: '1,947', format: fmt }),
    ).toBe('skip');
  });

  it('skips while a roll is in flight', () => {
    expect(
      heroCounterAction({ prev: 1946, to: 1947, animating: true, currentText: '1,946', format: fmt }),
    ).toBe('skip');
  });

  it('snaps on decreases and unchanged totals', () => {
    expect(
      heroCounterAction({ prev: 1947, to: 1946, animating: false, currentText: '1,947', format: fmt }),
    ).toBe('snap');
    expect(
      heroCounterAction({ prev: 5, to: 5, animating: false, currentText: '0', format: fmt }),
    ).toBe('snap');
  });

  it('snaps when there is no previous value', () => {
    expect(
      heroCounterAction({ prev: undefined, to: 10, animating: false, currentText: '', format: fmt }),
    ).toBe('snap');
  });
});

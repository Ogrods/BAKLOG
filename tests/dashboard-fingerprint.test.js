/**
 * Tests for js/dashboard.js::dashboardFingerprint — dashboard re-render inputs.
 */

import { describe, expect, it, beforeEach } from 'vitest';
import { state } from '../js/state.js';
import { loadSessionPrefs } from '../js/prefs.js';
import { dashboardFingerprint } from '../js/dashboard.js';

function resetState() {
  state.prefs = { quickWinMaxHours: 15 };
  state.sessionPrefs = loadSessionPrefs();
  state.itchGames = [];
  window._dataVersion = 0;
}

beforeEach(() => {
  resetState();
});

describe('dashboardFingerprint', () => {
  it('is stable when tracked inputs are unchanged', () => {
    const a = dashboardFingerprint();
    const b = dashboardFingerprint();
    expect(a).toBe(b);
  });

  it('changes when quickWinMaxHours, itch presence, or itchHideNonGames change', () => {
    const base = dashboardFingerprint();

    state.prefs.quickWinMaxHours = 20;
    expect(dashboardFingerprint()).not.toBe(base);

    resetState();
    const b2 = dashboardFingerprint();
    state.itchGames = [{ store: 'itch', id: 'x', name: 'Demo' }];
    expect(dashboardFingerprint()).not.toBe(b2);

    resetState();
    const b3 = dashboardFingerprint();
    state.sessionPrefs.itchHideNonGames = false;
    expect(dashboardFingerprint()).not.toBe(b3);
  });

  it('changes when a no-discount wishlist entry is added (deal scoreboard total)', () => {
    state.wishlistGames = [];
    const before = dashboardFingerprint();
    state.wishlistGames = [{ store: 'wishlist', id: 'wish-manual-x', name: 'Wish X', manual: true, wishlist: true }];
    expect(dashboardFingerprint()).not.toBe(before);
    state.wishlistGames = [];
  });

  it('changes when a native sale price changes at the same discount', () => {
    state.wishlistGames = [{
      store: 'wishlist',
      id: 'psn-1',
      name: 'Console Sale',
      wishlist_store: 'psn',
      price: '$20.00',
      discount_percent: 50,
    }];
    const before = dashboardFingerprint();
    state.wishlistGames = [{
      store: 'wishlist',
      id: 'psn-1',
      name: 'Console Sale',
      wishlist_store: 'psn',
      price: '$15.00',
      discount_percent: 50,
    }];
    expect(dashboardFingerprint()).not.toBe(before);
    state.wishlistGames = [];
  });

  it('does NOT change when _dataVersion bumps (avoids chart teardown on no-op refetches)', () => {
    const b4 = dashboardFingerprint();
    window._dataVersion = (window._dataVersion || 0) + 2;
    expect(dashboardFingerprint()).toBe(b4);
  });
});

import { describe, it, expect, beforeEach } from 'vitest';
import { state } from '../js/state.js';
import { loadSessionPrefs } from '../js/prefs.js';
import { collectActiveFilters } from '../js/active-filters.js';
import { setAuthStatusSnapshot } from '../js/connections-status.js';

beforeEach(() => {
  state.activeView = 'library';
  state.allGames = [];
  state.sessionPrefs = loadSessionPrefs();
  state.prefs = {
    storeFilter: '',
    wishlistStoreFilter: '',
    releaseYearFilter: '',
    hltbBucket: null,
    genreFilters: [],
  };
});

describe('collectActiveFilters', () => {
  it('omits dedup pill when library catalog is empty', () => {
    const pills = collectActiveFilters();
    expect(pills.some((p) => p.kind === 'dedup')).toBe(false);
  });

  it('includes dedup pill when library has games and dedup is on', () => {
    state.allGames = [{ store: 'steam', id: '1', name: 'Hades' }];
    const pills = collectActiveFilters();
    expect(pills.some((p) => p.kind === 'dedup')).toBe(true);
  });

  it('shows native deal pills on wishlist without ITAD', () => {
    state.activeView = 'wishlist';
    setAuthStatusSnapshot([{ key: 'itad', status: 'disconnected' }]);
    state.prefs = {
      ...state.prefs,
      dealOnSaleOnly: true,
      dealHideOwned: true,
      dealMinDiscount: 40,
      dealMaxPrice: 20,
      dealHistoricalLowOnly: true,
      dealStealsOnly: true,
    };
    const pills = collectActiveFilters();
    const kinds = pills.map((p) => p.kind);
    expect(kinds).toContain('dealOnSale');
    expect(kinds).toContain('dealHideOwned');
    expect(kinds).toContain('dealMinDiscount');
    expect(kinds).toContain('dealMaxPrice');
    expect(kinds).not.toContain('dealLow');
    expect(kinds).not.toContain('dealSteals');
  });
});

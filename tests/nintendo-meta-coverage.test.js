/**
 * Switch info enricher: coverage universe, pending counts, tooltip copy.
 */
import { beforeEach, describe, expect, it } from 'vitest';
import { state } from '../js/state.js';
import {
  ENRICH_ORDER,
  coverageLabel,
  coverageTooltipLine,
  nintendoMetaRows,
  pendingForEnrich,
} from '../js/fetcher/source-meta.js';

describe('nintendoMeta coverage', () => {
  beforeEach(() => {
    state.allGames = [
      { store: 'nintendo', id: 'a', name: 'AER Memories of Old', nintendo_nsuid: '70010000019050' },
      { store: 'nintendo', id: 'b', name: 'Spellbreak' },
      { store: 'nintendo', id: 'c', name: 'Some Indie' },
      { store: 'nintendo', id: 'n', name: 'Nintendo Switch Online individual membership', tags: ['noise'] },
      { store: 'steam', id: '1', name: 'Portal' },
    ];
    state.wishlistGames = [
      { store: 'wishlist', wishlist_store: 'nintendo', id: 'nintendo-1', name: 'Brothership', nintendo_nsuid: '70010000084613' },
      { store: 'wishlist', wishlist_store: 'steam', id: '9', name: 'Hades II' },
    ];
    state.libraryMeta = { nintendoMeta: { no_match: ['nintendo:b'], rows_matched: 2 } };
  });

  it('targets Nintendo library and wishlist rows without noise', () => {
    expect(nintendoMetaRows().map(g => g.id)).toEqual(['a', 'b', 'c', 'nintendo-1']);
  });

  it('splits pending rows into unchecked and cached misses', () => {
    expect(pendingForEnrich('nintendoMeta')).toEqual({ unchecked: 1, retry: 0, noMatch: 1 });
  });

  it('labels coverage and names the eShop in the tooltip', () => {
    expect(coverageLabel('nintendoMeta')).toBe('50% · 1 new');
    expect(coverageTooltipLine('nintendoMeta')).toBe('2 of 4 have Nintendo eShop details. 1 still to try.');
  });

  it('runs before the Steam enrichers', () => {
    expect(ENRICH_ORDER[0]).toBe('nintendoMeta');
  });
});

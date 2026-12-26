import { afterEach, describe, expect, it } from 'vitest';
import { mergeMirrorLibrary, sortMirrorRows } from '../web/mirror/mirror-merge.js';
import { scoreInfo } from '../js/score.js';
import { ENRICH_RELOAD_WISHLIST_KEYS } from '../js/fetcher-registry.js';
import { dashboardFingerprint } from '../js/dashboard.js';
import { state } from '../js/state.js';

const originalTz = process.env.TZ;
afterEach(() => {
  if (originalTz === undefined) delete process.env.TZ;
  else process.env.TZ = originalTz;
  state.allGames = [];
  state.wishlistGames = [];
});

function mirror(games, personal = {}) {
  return mergeMirrorLibrary([{ path: 'games_gog.json', doc: { games }, personal }]);
}

describe('v0.9.37 frontend regressions', () => {
  it('reloads the wishlist after standalone Steam review and tag enrichment', () => {
    expect(ENRICH_RELOAD_WISHLIST_KEYS.has('steamReviews')).toBe(true);
    expect(ENRICH_RELOAD_WISHLIST_KEYS.has('steamTags')).toBe(true);
  });

  it('displays date-only release dates on the same calendar day', () => {
    process.env.TZ = 'America/Los_Angeles';
    const [row] = mirror([{ id: 1, name: 'A', release_date: '2024-03-15' }]);
    expect(row.released).toBe(
      new Date(2024, 2, 15).toLocaleDateString(undefined, { year: 'numeric', month: 'short', day: 'numeric' }),
    );
  });

  it.each(['asc', 'desc'])('sorts unscored games last for %s score order', (direction) => {
    const rows = mirror([
      { id: 1, name: 'None' },
      { id: 2, name: 'Zero', steam_review_percent: 0, steam_review_count: 80, metacritic_score: 0 },
      { id: 3, name: 'High', steam_review_percent: 90, steam_review_count: 80, metacritic_score: 85 },
      { id: 4, name: 'Low', steam_review_percent: 40, steam_review_count: 80, metacritic_score: 50 },
    ]);
    const steam = sortMirrorRows(rows, { column: 'steam', direction }).map((r) => r.title);
    expect(steam).toEqual(direction === 'asc' ? ['Zero', 'Low', 'High', 'None'] : ['High', 'Low', 'Zero', 'None']);
    const mc = sortMirrorRows(rows, { column: 'metacritic', direction }).map((r) => r.title);
    expect(mc.slice(0, 2)).toEqual(direction === 'asc' ? ['Low', 'High'] : ['High', 'Low']);
    expect(mc.slice(2).sort()).toEqual(['None', 'Zero']);
  });

  it('matches local scoring for unknown review counts and invalid scores', () => {
    const games = [
      { id: 1, name: 'Unknown count', steam_review_percent: 95, metacritic_score: 70 },
      { id: 2, name: 'Invalid canonical', steam_review_percent: -1, rating: 88 },
      { id: 3, name: 'Canonical metacritic', metacritic: 60, metacritic_score: 80 },
      { id: 4, name: 'Normal', steam_review_percent: 80, steam_review_count: 100 },
    ];
    const rows = mirror(games);
    for (const g of games) {
      const row = rows.find((r) => r.title === g.name);
      const local = scoreInfo(g, { mcFallback: true });
      expect([row.title, row.scoreSource, row.displayScore]).toEqual([g.name, local.source, local.shown]);
    }
  });

  it('honors a disabled Metacritic fallback preference', () => {
    const [row] = mirror(
      [{ id: 1, name: 'Critic', steam_review_percent: 100, steam_review_count: 3, metacritic_score: 70 }],
      { personal: {}, prefs: { mcScoreFallback: false } },
    );
    expect(row.scoreSource).toBe('steam');
    expect(row.displayScore).toBe(100);
    const [only] = mirror(
      [{ id: 2, name: 'Critic only', metacritic_score: 70 }],
      { personal: {}, prefs: { mcScoreFallback: false } },
    );
    expect(only.scoreSource).toBeNull();
    expect(only.displayScore).toBeNull();
  });

  it.each([
    ['allGames', 'steam_review_percent', 91],
    ['allGames', 'steam_review_count', 1200],
    ['allGames', 'metacritic_score', 77],
    ['wishlistGames', 'steam_review_percent', 65],
  ])('changes the dashboard fingerprint when %s %s changes', (collection, field, value) => {
    const game = { store: collection === 'allGames' ? 'steam' : 'wishlist', id: 1, name: 'A' };
    state[collection] = [game];
    const before = dashboardFingerprint();
    game[field] = value;
    expect(dashboardFingerprint()).not.toBe(before);
  });
});

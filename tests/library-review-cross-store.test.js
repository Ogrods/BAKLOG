import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { hydrateIndexDocument } from './a11y/hydrate-index.js';

let state, core, storage, bulk;

const steam = { store: 'steam', id: 'steam-10', appid: 10, name: 'Shared Adventure', stale: true, playtime_minutes: 30 };
const gog = { store: 'gog', id: '20', name: 'Shared Adventure', playtime_minutes: 90 };

beforeEach(async () => {
  vi.resetModules();
  localStorage.clear();
  vi.useFakeTimers();
  vi.stubGlobal('confirm', vi.fn(() => true));
  hydrateIndexDocument();
  ({ state } = await import('../js/state.js'));
  core = await import('../js/game-core.js');
  storage = await import('../js/personal-storage.js');
  bulk = await import('../js/table-ui.js');
  state.personal = {};
  state.allGames = [{ ...steam }, { ...gog }];
  state.wishlistGames = [];
  state.itchGames = [];
  state.selectedKeys = new Set();
  state.sessionPrefs.crossStoreDedup = true;
  state.sessionPrefs.staleOnly = false;
  core.rebuildGameKeyIndex();
  core.recomputeCrossStoreHidden();
});

afterEach(() => {
  bulk.hideUndoToast();
  vi.clearAllTimers();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

const visible = () => storage.libraryGamesBase().map(core.gameKey);

describe('cross-store representative', () => {
  it('shows the owned GOG copy after clearing a missing Steam copy and restores on undo', () => {
    expect(visible()).toEqual(['steam:steam-10']);
    storage.addDroppedId('steam', '10', { silent: true });
    storage.markGameClearedMissing(state.allGames[0], { silent: true });
    expect(visible()).toEqual(['gog:20']);
    expect(core.combinedPlaytime(state.allGames[1])).toBe(120);
    expect(state.crossStoreOwnedStores.get('gog:20')).toEqual(['steam', 'gog']);
  });

  it('skips store-specific auto-hidden noise', () => {
    state.allGames = [
      { store: 'steam', id: 's1', name: 'Shared Adventure', tags: ['noise'], playtime_minutes: 5 },
      { ...gog },
    ];
    core.rebuildGameKeyIndex();
    core.recomputeCrossStoreHidden();
    storage.seedNoiseAutoHidden(state.allGames);
    expect(state.personal['steam:s1'].hidden_scope).toBe('store');
    expect(visible()).toEqual(['gog:20']);
    expect(core.combinedPlaytime(state.allGames[1])).toBe(95);
  });

  it('returns to the preferred copy when a store-specific hide is restored', () => {
    state.personal['steam:steam-10'] = { hidden: true, hidden_scope: 'store' };
    window._dataVersion = (window._dataVersion || 0) + 1;
    storage.bumpPersonalMemo();
    core.recomputeCrossStoreHidden();
    expect(visible()).toEqual(['gog:20']);
    storage.setGameHidden(state.allGames[0], false, { silent: true });
    expect(visible()).toEqual(['steam:steam-10']);
    expect(core.combinedPlaytime(state.allGames[0])).toBe(120);
  });

  it('includes duplicate missing rows in bulk Clear', () => {
    state.allGames[1].stale = true;
    bulk.clearMissingFromSync();
    expect(state.personal.__dropped_ids_v1).toEqual({ gog: ['20'], steam: ['10'] });
    expect(visible()).toEqual([]);
    bulk.performUndo();
    expect(state.personal.__dropped_ids_v1 || {}).toEqual({});
    expect(visible()).toEqual(['steam:steam-10']);
  });
});

describe('undo removal records', () => {
  it('undoing Clear reverses only that action and preserves later changes', () => {
    state.personal.__dropped_ids_v1 = { epic: ['expired'], psn: ['keep'] };
    state.selectedKeys = new Set([core.gameKey(state.allGames[0])]);
    bulk.bulkRemove();
    expect(state.personal.__dropped_ids_v1.steam).toEqual(['10']);

    storage.removeDroppedId('epic', 'expired', { silent: true });
    storage.addDroppedId('amazon', 'later', { silent: true });
    bulk.performUndo();

    expect(state.personal.__dropped_ids_v1).toEqual({ psn: ['keep'], amazon: ['later'] });
  });

  it.each(['.hidden-restore-one', '#hiddenPanelRestoreAll'])('undoing restore via %s preserves later removal changes', async (selector) => {
    state.allGames = [{ ...steam }, { store: 'gog', id: '30', name: 'Other Game', stale: true }];
    core.rebuildGameKeyIndex();
    core.recomputeCrossStoreHidden();
    bulk.clearMissingFromSync();
    const panel = await import('../js/hidden-panel.js');
    panel.bindHiddenPanelUI();
    panel.openHiddenPanel();
    const btn = selector === '.hidden-restore-one'
      ? document.querySelector(`${selector}[data-key="steam:steam-10"]`)
      : document.querySelector(selector);
    expect(btn).toBeTruthy();
    btn.click();
    expect(storage.isDroppedId('steam', '10')).toBe(false);

    storage.removeDroppedId('gog', '30', { silent: true });
    storage.addDroppedId('amazon', 'later', { silent: true });
    bulk.performUndo();

    expect(storage.isDroppedId('steam', '10')).toBe(true);
    expect(storage.isDroppedId('amazon', 'later')).toBe(true);
    expect(storage.isDroppedId('gog', '30')).toBe(selector === '#hiddenPanelRestoreAll');
  });
});

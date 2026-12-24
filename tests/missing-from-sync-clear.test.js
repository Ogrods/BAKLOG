/**
 * "Missing from last sync" rows (on-disk `stale` marker) can be cleared in-app:
 * the summary chip's Clear action and plain Remove both record a per-store
 * dropped id so the next sync of that store stops carrying the row forward.
 * Fresh (non-stale) rows are only hidden, never marked dropped.
 */
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { hydrateIndexDocument } from './a11y/hydrate-index.js';

let state;
let bulkRemove;
let clearMissingFromSync;
let performUndo;
let hideUndoToast;
let gameKey;
let isDroppedId;
let addDroppedId;
let removeDroppedId;
let droppedIdForGame;
let DROPPED_IDS_KEY;

const staleSteam = { store: 'steam', id: 'steam-10', appid: 10, name: 'Gone Steam', stale: true };
const staleGog = { store: 'gog', id: 'g-5', name: 'Gone GOG', stale: true };
const fresh = { store: 'steam', id: 'steam-20', appid: 20, name: 'Still Here' };

beforeEach(async () => {
  vi.resetModules();
  localStorage.clear();
  vi.useFakeTimers();
  vi.stubGlobal('confirm', vi.fn(() => true));
  hydrateIndexDocument();

  ({ state } = await import('../js/state.js'));
  ({ bulkRemove, clearMissingFromSync, performUndo, hideUndoToast } = await import('../js/table-ui.js'));
  ({ isDroppedId, addDroppedId, removeDroppedId, droppedIdForGame, DROPPED_IDS_KEY } =
    await import('../js/personal-storage.js'));
  ({ gameKey } = await import('../js/game-core.js'));

  state.personal = {};
  state.allGames = [staleSteam, staleGog, fresh];
  state.wishlistGames = [];
  state.itchGames = [];
  state.selectedKeys = new Set();
  state.crossStoreHiddenKeys = new Set();
  state.sessionPrefs.staleOnly = false;
  state.activeView = 'library';
  window._dataVersion = 0;
});

afterEach(() => {
  hideUndoToast();
  vi.clearAllTimers();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe('dropped id helpers', () => {
  it('uses appid for Steam and id for other stores', () => {
    expect(droppedIdForGame(staleSteam)).toBe('10');
    expect(droppedIdForGame(staleGog)).toBe('g-5');
  });

  it('add / remove round-trip per store', () => {
    expect(addDroppedId('gog', 'g-5', { silent: true })).toBe(true);
    expect(addDroppedId('gog', 'g-5', { silent: true })).toBe(false);
    expect(isDroppedId('gog', 'g-5')).toBe(true);
    expect(isDroppedId('steam', 'g-5')).toBe(false);
    expect(state.personal[DROPPED_IDS_KEY]).toEqual({ gog: ['g-5'] });
    expect(removeDroppedId('gog', 'g-5', { silent: true })).toBe(true);
    expect(state.personal[DROPPED_IDS_KEY]).toEqual({});
  });
});

describe('Clear on the Missing from last sync chip', () => {
  it('hides every missing row and records dropped ids, leaving fresh rows alone', () => {
    clearMissingFromSync();
    expect(state.personal[gameKey(staleSteam)].hidden).toBe(true);
    expect(state.personal[gameKey(staleGog)].hidden).toBe(true);
    expect(state.personal[gameKey(fresh)]?.hidden).toBeFalsy();
    expect(state.personal[DROPPED_IDS_KEY]).toEqual({ steam: ['10'], gog: ['g-5'] });
  });

  it('does nothing when the user cancels', () => {
    globalThis.confirm.mockReturnValueOnce(false);
    clearMissingFromSync();
    expect(state.personal[DROPPED_IDS_KEY]).toBeUndefined();
    expect(state.personal[gameKey(staleSteam)]?.hidden).toBeFalsy();
  });

  it('does not prompt when nothing is missing', () => {
    state.allGames = [fresh];
    clearMissingFromSync();
    expect(globalThis.confirm).not.toHaveBeenCalled();
  });

  it('drops the Missing-only filter once nothing is left to show', () => {
    state.sessionPrefs.staleOnly = true;
    clearMissingFromSync();
    expect(state.sessionPrefs.staleOnly).toBe(false);
  });

  it('undo restores hidden flags and dropped ids', () => {
    clearMissingFromSync();
    performUndo();
    expect(state.personal[gameKey(staleSteam)]?.hidden).toBeFalsy();
    expect(state.personal[DROPPED_IDS_KEY]?.steam).toBeUndefined();
  });
});

describe('plain Remove on a missing row', () => {
  it('records a dropped id only for rows flagged stale', () => {
    state.selectedKeys = new Set([gameKey(staleGog), gameKey(fresh)]);
    bulkRemove();
    expect(state.personal[DROPPED_IDS_KEY]).toEqual({ gog: ['g-5'] });
    expect(state.personal[gameKey(fresh)].hidden).toBe(true);
  });
});

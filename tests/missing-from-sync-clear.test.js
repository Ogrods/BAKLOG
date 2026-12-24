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
let setGameHidden;
let applyHiddenTitleNorms;
let reconcileReturnedMissingGames;
let HIDDEN_TITLE_NORMS_LIBRARY_KEY;
let openHiddenPanel;
let bindHiddenPanelUI;
let createGlobalKeydownHandler;
let rebuildGameKeyIndex;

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
  ({
    isDroppedId,
    addDroppedId,
    removeDroppedId,
    droppedIdForGame,
    DROPPED_IDS_KEY,
    setGameHidden,
    applyHiddenTitleNorms,
    reconcileReturnedMissingGames,
    HIDDEN_TITLE_NORMS_LIBRARY_KEY,
  } = await import('../js/personal-storage.js'));
  ({ gameKey, rebuildGameKeyIndex } = await import('../js/game-core.js'));
  ({ openHiddenPanel, bindHiddenPanelUI } = await import('../js/hidden-panel.js'));
  ({ createGlobalKeydownHandler } = await import('../js/events.js'));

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

describe('Clear scope, relist recovery, restore undo, and keyboard activation', () => {
  it('Clear hides only the missing copy and leaves a fresh same-title copy visible', () => {
    const freshTwin = { store: 'steam', id: 'steam-99', appid: 99, name: 'Shared Title' };
    const staleTwin = { store: 'gog', id: 'gog-99', name: 'Shared Title', stale: true };
    state.sessionPrefs.crossStoreDedup = false;
    state.allGames = [freshTwin, staleTwin];
    rebuildGameKeyIndex();

    clearMissingFromSync();

    expect(state.personal[gameKey(staleTwin)]?.hidden).toBe(true);
    expect(state.personal[gameKey(staleTwin)]?.cleared_missing).toBe(true);
    expect(state.personal[gameKey(freshTwin)]?.hidden).toBeFalsy();
    expect(state.personal[HIDDEN_TITLE_NORMS_LIBRARY_KEY]).toBeUndefined();
  });

  it('reconcileReturnedMissingGames unhides Clear-hidden games on relist without unhiding user-hidden games', () => {
    clearMissingFromSync();
    setGameHidden(fresh, true, { silent: true });
    addDroppedId('steam', '20', { silent: true });

    const returnedSteam = { store: 'steam', id: 'steam-10', appid: 10, name: 'Gone Steam' };
    state.allGames = [returnedSteam, staleGog, fresh];
    rebuildGameKeyIndex();
    reconcileReturnedMissingGames(state.allGames, { silent: true });
    applyHiddenTitleNorms({ silent: true });

    expect(state.personal[gameKey(returnedSteam)]?.hidden).toBe(false);
    expect(state.personal[gameKey(returnedSteam)]?.cleared_missing).toBeUndefined();
    expect(isDroppedId('steam', '10')).toBe(false);
    expect(isDroppedId('steam', '20')).toBe(false);
    expect(isDroppedId('gog', 'g-5')).toBe(true);
    expect(state.personal[gameKey(fresh)]?.hidden).toBe(true);
  });

  it('Hidden games Restore clears dropped ids across same-title copies and Undo restores them', () => {
    const steamTwin = { store: 'steam', id: 'steam-77', appid: 77, name: 'Twin Game', stale: true };
    const gogTwin = { store: 'gog', id: 'gog-77', name: 'Twin Game', stale: true };
    state.allGames = [steamTwin, gogTwin];
    rebuildGameKeyIndex();
    state.selectedKeys = new Set([gameKey(steamTwin), gameKey(gogTwin)]);
    bulkRemove();
    expect(state.personal[DROPPED_IDS_KEY]).toEqual({ gog: ['gog-77'], steam: ['77'] });

    bindHiddenPanelUI();
    openHiddenPanel();
    const restoreBtn = document.querySelector(`.hidden-restore-one[data-key="${gameKey(steamTwin)}"]`);
    expect(restoreBtn).toBeTruthy();
    restoreBtn.click();

    expect(state.personal[gameKey(steamTwin)]?.hidden).toBe(false);
    expect(state.personal[gameKey(gogTwin)]?.hidden).toBe(false);
    expect(state.personal[DROPPED_IDS_KEY]).toEqual({});

    performUndo();
    expect(state.personal[gameKey(steamTwin)]?.hidden).toBe(true);
    expect(state.personal[DROPPED_IDS_KEY]).toEqual({ gog: ['gog-77'], steam: ['77'] });
  });

  it('global keydown lets Enter and Space reach the Clear button instead of table shortcuts', () => {
    const openStoreForFocused = vi.fn();
    const toggleSelection = vi.fn();
    const handler = createGlobalKeydownHandler({
      canUndo: () => false,
      performUndo: () => {},
      closeFiltersDrawer: () => {},
      updateBulkBar: () => {},
      renderTable: () => {},
      visibleListForKeyboard: () => [fresh],
      scrollToRowIndex: () => {},
      openStoreForFocused,
      setPersonal: () => {},
      gameKey,
      toggleSelection,
    });
    state.focusedRowIndex = 0;
    const btn = document.createElement('button');
    btn.className = 'summary-stale-clear';
    document.body.appendChild(btn);

    const enterEvt = new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true });
    btn.dispatchEvent(enterEvt);
    expect(enterEvt.defaultPrevented).toBe(false);
    expect(openStoreForFocused).not.toHaveBeenCalled();

    const spaceEvt = new KeyboardEvent('keydown', { key: ' ', bubbles: true, cancelable: true });
    btn.dispatchEvent(spaceEvt);
    expect(spaceEvt.defaultPrevented).toBe(false);
    expect(toggleSelection).not.toHaveBeenCalled();

    document.addEventListener('keydown', handler);
    const enterEvt2 = new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true });
    btn.dispatchEvent(enterEvt2);
    expect(enterEvt2.defaultPrevented).toBe(false);
    expect(openStoreForFocused).not.toHaveBeenCalled();
    const spaceEvt2 = new KeyboardEvent('keydown', { key: ' ', bubbles: true, cancelable: true });
    btn.dispatchEvent(spaceEvt2);
    expect(spaceEvt2.defaultPrevented).toBe(false);
    expect(toggleSelection).not.toHaveBeenCalled();
    document.removeEventListener('keydown', handler);
  });
});

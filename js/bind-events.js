import { state } from './state.js';
import { escapeHtml, isSafeHttpUrl } from './dom-util.js';
import {
  gameKey,
  findGameByKey,
} from './game-core.js';
import {
  getPersonal,
  setPersonal,
  exportPersonalDoc,
  mergeImportedPersonalDoc,
} from './personal-storage.js';
import {
  exportLibraryBackupDoc,
  importLibraryBackupDoc,
} from './library-backup.js';
import {
  savePrefs,
  persistCurrentSort,
  setCoopFilterMode,
  setPicksLimitForView,
} from './prefs.js';
import {
  renderTable,
  invalidateTableCacheInPlace,
  updateBulkBar,
  updateRowInPlace,
  updateHasNotesIndicatorInPlace,
  toggleSelection,
  bulkSetStatus,
  bulkRemove,
  clearMissingFromSync,
  performUndo,
  canUndo,
  hideUndoToast,
  initAlphaNav,
  focusGame,
  focusRow,
  preloadRowHeroEl,
  warmVisibleRowHeroes,
  visibleListForKeyboard,
  scrollToRowIndex,
  openStoreForFocused,
  filteredGames,
  sortedGames,
  cancelPendingScrollTarget,
  setPendingScrollTarget,
  scheduleScrollAfterChromeSettled,
  clearRowAdAnchor,
  initTablePhoneLayout,
  initTableDensity,
  syncSponsoredTableAfterDismiss,
  syncRowCountLabel,
} from './table-ui.js';
import {
  bindNotesDialog,
  handleNotesAffordanceClick,
} from './notes-dialog.js';
import {
  renderPicks,
  normalizePicksLimit,
  renderPicksLimitButtons,
  applyPicksCollapsedState,
  picksLimitView,
  effectivePicksTab,
} from './picks-ui.js';
import {
  addKeysToCustomList,
  removeKeysFromCustomList,
  parseCustomListTabId,
  renderCustomPickTabs,
  CUSTOM_LIST_MAX_KEYS,
} from './custom-lists.js';
import {
  initCustomListsUi,
  renderBulkAddToListMenu,
  showCustomListNotice,
} from './custom-lists-ui.js';
import { initCustomListPicksDnd } from './custom-lists-picks-dnd.js';
import { stopSpotlightRotation } from './dashboard-spotlight.js';
import { recordSponsoredClick } from './anon-metrics.js';
import { dismissSponsoredDeal, isProPromoSponsorId, refreshSponsoredSurfaces } from './sponsored-deals.js';
import { goToProView, canOpenProView } from './pro-view.js';
import { baklogFetch } from './api-client.js';
import { openCoverGallery } from './cover-gallery.js';
import { initTrophyPopover } from './trophy-popover.js';
import {
  openFiltersDrawer,
  closeFiltersDrawer,
  updateCleanupBtnState,
  updateGenreChipsCollapse,
  refreshFilterUI,
  refreshFilterUIDebounced,
  scheduleTableRerender,
  renderSummary,
  renderWishlistStoreChips,
  renderCustomListFilterChips,
  renderGenreChips,
  switchView,
  scrollToItchCard,
  download,
  applyPrefsChange,
  clearAllFilters,
  showItchNonGamesFromEmptyState,
} from './filters-ui.js';
import { isItchTabAvailable } from './connections.js';
import {
  getDealInfo,
  syncDealFilterControls,
  drillWishlistDealFilter,
} from './deals.js';
import { reloadGames } from './library-load.js';
import { bindAddGameModal } from './add-game-modal.js';
import { openBugReportDialog } from './bug-report.js';
import { initFullscreenToggle } from './fullscreen-toggle.js';
import { initHeaderNavMenu } from './header-nav-menu.js';
import { reportError } from './error-boundary.js';
import { bindOrphanPruneUI } from './orphan-prune.js';
import { bindHiddenPanelUI, openHiddenPanel } from './hidden-panel.js';
import { bindColumnPicker } from './column-picker.js';
import { createGlobalKeydownHandler } from './events.js';
import { bindFetcherHealthEvents } from './bind-events-fetcher.js';
import { bindClaimableEvents } from './bind-events-claims.js';
import { dashDrillCoop } from './dashboard.js';

function handleSponsoredDealClick(el) {
  if (!el) return;
  if (!el.dataset.sponsorHouse) recordSponsoredClick(el.dataset.sponsorId);
  if (isProPromoSponsorId(el.dataset.sponsorId)) {
    goToProView();
    return;
  }
  if (isSafeHttpUrl(el.dataset.sponsorUrl)) {
    window.open(el.dataset.sponsorUrl, '_blank', 'noopener,noreferrer');
  }
}

/**
 * Collapse the picks panel if it's currently expanded.
 *
 * Called when the user clicks a filter chip in #summary (status / store /
 * deal / wishlist-reset). Picks lives above the table, so leaving it open
 * pushes the row count + filtered rows below the fold and the user can't
 * see their click take effect. Collapsing here keeps the persisted pref in
 * sync with the actual DOM state and updates the toggle button label.
 * No-op when picks is already collapsed.
 */
function closePicksIfOpen() {
  if (state.prefs.picksCollapsed === true) return;
  state.prefs.picksCollapsed = true;
  savePrefs();
  applyPicksCollapsedState();
}

const SUMMARY_FILTER_CHIP_SELECTOR =
  ".status-chip, .summary-store-chip, .summary-stale-chip, .summary-deal-chip[data-wishlist-deal-filter], .summary-wishlist-reset";

let _eventsBound = false;

/** Capture key before stopSpotlightRotation: veil cancel restores paintedKey. */
export function handleDashListJump(row) {
  if (!row?.dataset?.key) return;
  const key = row.dataset.key;
  if (row.id === "dashboardSpotlight") stopSpotlightRotation();
  focusGame(key);
}

function handleSponsoredDismiss(dismissEl) {
  const id = dismissEl.dataset.sponsorId;
  dismissSponsoredDeal(id);
  // A table-row dismiss swaps the next creative into the slot in place, so skip
  // the full table re-render below (it would re-rotate the slot and flicker).
  const inTableRow = !!dismissEl.closest('.sponsored-table-row');
  if (inTableRow) {
    syncSponsoredTableAfterDismiss();
  }
  refreshSponsoredSurfaces(id, { skipTableRow: inTableRow });
}

export function bindEvents() {
  if (_eventsBound) return;
  _eventsBound = true;
  initTrophyPopover();
  initFullscreenToggle();

  document.getElementById("undoToast")?.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-undo-action]");
    if (!btn) return;
    if (btn.dataset.undoAction === "undo") performUndo();
    else if (btn.dataset.undoAction === "dismiss") hideUndoToast();
  });

  bindFetcherHealthEvents();

  const onWishlistStatsClick = (e) => {
    const card = e.target.closest("[data-action]");
    if (!card) return;
    const action = card.dataset.action;
    // On the wishlist view itself the deal-hero card opens the actual sale URL
    // (ITAD shop link or Steam store) instead of refocusing the same row that's
    // already visible in the table below. Dashboard path still drills into the row.
    if (action === "deal-hero" && card.dataset.dealUrl && state.activeView === "wishlist") {
      if (isSafeHttpUrl(card.dataset.dealUrl)) window.open(card.dataset.dealUrl, "_blank", "noopener,noreferrer");
      return;
    }
    if ((action === "deal-hero" || action === "deal-steal-jump") && card.dataset.key) {
      focusGame(card.dataset.key);
      return;
    }
    if (action === "sponsored-dismiss") {
      e.preventDefault();
      e.stopPropagation();
      handleSponsoredDismiss(card);
      return;
    }
    if (action === "sponsored-deal") {
      handleSponsoredDealClick(card);
      return;
    }
    if (action === "deal-on-sale") {
      drillWishlistDealFilter({ onSaleOnly: true });
      setPendingScrollTarget({ kind: "toolbar", smooth: false });
      scheduleScrollAfterChromeSettled();
      return;
    }
    if (action === "deal-steals") {
      drillWishlistDealFilter({ stealsOnly: true });
      setPendingScrollTarget({ kind: "toolbar", smooth: false });
      scheduleScrollAfterChromeSettled();
    }
  };
  document.getElementById("dashboardWishlistStats")?.addEventListener("click", onWishlistStatsClick);
  document.getElementById("wishlistDealRadar")?.addEventListener("click", onWishlistStatsClick);

  bindClaimableEvents();

  const onDashListClick = e => {
    const row = e.target.closest('[data-action="dash-list-jump"]');
    if (!row) return;
    handleDashListJump(row);
  };
  document.getElementById("dashPicksVersusCard")?.addEventListener("click", onDashListClick);
  document.getElementById("dashRecentAdditions")?.addEventListener("click", onDashListClick);
  document.getElementById("dashItchRecap")?.addEventListener("click", onDashListClick);
  document.addEventListener('click', (e) => {
    const inDealRail = e.target.closest('#dashboardWishlistStats, #wishlistDealRadar');
    const dismiss = e.target.closest('[data-action="sponsored-dismiss"]');
    if (dismiss && !inDealRail) {
      e.preventDefault();
      e.stopPropagation();
      handleSponsoredDismiss(dismiss);
      return;
    }
    const deal = e.target.closest('[data-action="sponsored-deal"]');
    if (deal && !inDealRail) {
      e.preventDefault();
      e.stopPropagation();
      handleSponsoredDealClick(deal);
    }
  });

  // The sponsored/spotlight dismiss controls render as role="button" spans
  // (they can't be real <button>s when nested inside the card <button>), so
  // keyboard users need an explicit Enter/Space activation to match the mouse
  // click path above.
  document.addEventListener('keydown', (e) => {
    if (e.key !== 'Enter' && e.key !== ' ' && e.key !== 'Spacebar') return;
    const dismiss = e.target.closest?.('[data-action="sponsored-dismiss"]');
    if (!dismiss) return;
    e.preventDefault();
    e.stopPropagation();
    handleSponsoredDismiss(dismiss);
  });

  document.getElementById("dashboardMega")?.addEventListener("click", onDashListClick);

  const handleCoopActivate = (e) => {
    const target = e.target.closest("[data-action]");
    if (!target) return;
    const action = target.dataset.action;
    if (action === "coop-pick-jump" && target.dataset.key) {
      e.stopPropagation();
      focusGame(target.dataset.key);
      return;
    }
    if (action === "coop-drill") {
      try {
        const args = JSON.parse(target.dataset.drill || "{}");
        dashDrillCoop(args);
      } catch (err) { console.error("co-op drill payload error", err); }
    }
  };
  const coopSpotlightEl = document.getElementById("dashboardCoopSpotlight");
  if (coopSpotlightEl) {
    coopSpotlightEl.addEventListener("click", handleCoopActivate);
    coopSpotlightEl.addEventListener("keydown", (e) => {
      if (e.key !== "Enter" && e.key !== " ") return;
      const target = e.target.closest('[role="button"][data-action]');
      if (!target) return;
      e.preventDefault();
      handleCoopActivate(e);
    });
  }

  document.querySelectorAll("th[data-sort]").forEach(th => {
    th.addEventListener("click", e => {
      let key = th.dataset.sort;
      // Price header: shift-click swaps to discount % so power users can still
      // surface biggest sales. Plain click sorts by the current price after
      // sales (the visible value), which is what "Price" implies.
      if (key === "deal_price" && e.shiftKey) {
        key = "discount_percent";
      }
      if (state.sortKey === key) state.sortDir *= -1;
      else {
        state.sortKey = key;
        // discount_percent → big sale first; deal_price → cheapest first;
        // everything else → A-Z / oldest first.
        state.sortDir = key === "discount_percent" ? -1 : 1;
      }
      persistCurrentSort();
      renderTable();
    });
  });
  document.getElementById("openFiltersBtn").addEventListener("click", openFiltersDrawer);
  document.getElementById("closeFiltersBtn").addEventListener("click", closeFiltersDrawer);
  document.getElementById("resetDrawerFiltersBtn")?.addEventListener("click", clearAllFilters);
  document.getElementById("filterDrawerBackdrop").addEventListener("click", closeFiltersDrawer);
  document.getElementById("toggleGenreChipsBtn").addEventListener("click", () => {
    state.genreChipsExpanded = !state.genreChipsExpanded;
    updateGenreChipsCollapse();
  });
  const kebabBtn = document.getElementById("kebabBtn");
  const kebabMenu = document.getElementById("kebabMenu");
  if (kebabBtn && kebabMenu) {
    kebabBtn.addEventListener("click", e => {
      e.stopPropagation();
      const open = !kebabMenu.classList.contains("open");
      kebabMenu.classList.toggle("open", open);
      kebabBtn.setAttribute("aria-expanded", open ? "true" : "false");
    });
    document.addEventListener("click", () => {
      kebabMenu.classList.remove("open");
      kebabBtn.setAttribute("aria-expanded", "false");
    });
    document.addEventListener("keydown", e => {
      if (e.key !== "Escape" || !kebabMenu.classList.contains("open")) return;
      kebabMenu.classList.remove("open");
      kebabBtn.setAttribute("aria-expanded", "false");
      if (kebabMenu.contains(document.activeElement)) kebabBtn.focus({ preventScroll: true });
      e.stopPropagation();
    }, true);
  }
  document.getElementById("coopFilterSegmented")?.addEventListener("click", e => {
    const btn = e.target.closest(".filter-segment[data-coop-mode]");
    if (!btn) return;
    setCoopFilterMode(btn.dataset.coopMode);
    refreshFilterUI();
  });
  // The 6 live filters are stored in state.sessionPrefs (single source of
  // truth); every input event pushes the DOM value into state, then triggers
  // a debounced refresh. The min/max slider value labels also live here so
  // the readout follows the slider without code anywhere else having to know.
  const FILTER_DOM_TO_STATE = {
    search:           el => ({ key: "search",          val: el.value }),
    statusFilter:     el => ({ key: "statusFilter",    val: el.value }),
    unplayedOnly:     el => ({ key: "unplayedOnly",    val: !!el.checked }),
    earlyAccessOnly:  el => ({ key: "earlyAccessOnly", val: !!el.checked }),
    minRating:        el => ({ key: "minRating",       val: +el.value || 0 }),
    maxHours:         el => ({ key: "maxHours",        val: +el.value || 0 }),
  };
  Object.entries(FILTER_DOM_TO_STATE).forEach(([id, extract]) => {
    const el = document.getElementById(id);
    if (!el) return;
    el.addEventListener("input", () => {
      const { key, val } = extract(el);
      state.sessionPrefs[key] = val;
      if (id === "minRating") {
        document.getElementById("minRatingVal").textContent = String(val);
      } else if (id === "maxHours") {
        document.getElementById("maxHoursVal").textContent = val >= 200 ? "200+" : String(val);
      }
      refreshFilterUIDebounced({ skipPicks: id === "search" });
    });
  });
  const itchShowNonGamesEl = document.getElementById("itchShowNonGames");
  if (itchShowNonGamesEl) {
    itchShowNonGamesEl.addEventListener("change", () => {
      state.sessionPrefs.itchHideNonGames = !itchShowNonGamesEl.checked;
      refreshFilterUI();
    });
  }
  initAlphaNav();
  const bindDealCheckbox = (id, key) => {
    const el = document.getElementById(id);
    if (!el) return;
    el.checked = !!state.prefs[key];
    el.addEventListener("change", () => {
      // Manual deal toggles leave the steals drill mode.
      applyPrefsChange({ prefs: { [key]: el.checked, dealStealsOnly: false } });
    });
  };
  bindDealCheckbox("dealOnSaleOnly", "dealOnSaleOnly");
  bindDealCheckbox("dealHistoricalLowOnly", "dealHistoricalLowOnly");
  bindDealCheckbox("dealHideOwned", "dealHideOwned");
  const dealMinDiscountEl = document.getElementById("dealMinDiscount");
  const dealMinDiscountVal = document.getElementById("dealMinDiscountVal");
  if (dealMinDiscountEl) {
    dealMinDiscountEl.value = String(state.prefs.dealMinDiscount || 0);
    dealMinDiscountVal.textContent = String(state.prefs.dealMinDiscount || 0);
    dealMinDiscountEl.addEventListener("input", () => {
      const v = +dealMinDiscountEl.value;
      dealMinDiscountVal.textContent = String(v);
      applyPrefsChange({ prefs: { dealMinDiscount: v, dealStealsOnly: false } }, { debounced: true });
    });
  }
  const dealMaxPriceEl = document.getElementById("dealMaxPrice");
  const dealMaxPriceVal = document.getElementById("dealMaxPriceVal");
  if (dealMaxPriceEl) {
    const initMax = state.prefs.dealMaxPrice ?? 100;
    dealMaxPriceEl.value = String(initMax);
    dealMaxPriceVal.textContent = initMax >= 100 ? "any" : `$${initMax}`;
    dealMaxPriceEl.addEventListener("input", () => {
      const v = +dealMaxPriceEl.value;
      dealMaxPriceVal.textContent = v >= 100 ? "any" : `$${v}`;
      applyPrefsChange({ prefs: { dealMaxPrice: v, dealStealsOnly: false } }, { debounced: true });
    });
  }
  const resetDealFiltersBtn = document.getElementById("resetDealFiltersBtn");
  if (resetDealFiltersBtn) {
    resetDealFiltersBtn.addEventListener("click", () => {
      applyPrefsChange(
        {
          prefs: {
            dealOnSaleOnly: false,
            dealHistoricalLowOnly: false,
            dealHideOwned: false,
            dealStealsOnly: false,
            dealMinDiscount: 0,
            dealMaxPrice: 100,
          },
        },
        {
          renderers: [
            () => {
              if (dealMinDiscountEl) { dealMinDiscountEl.value = "0"; dealMinDiscountVal.textContent = "0"; }
              if (dealMaxPriceEl) { dealMaxPriceEl.value = "100"; dealMaxPriceVal.textContent = "any"; }
              ["dealOnSaleOnly", "dealHistoricalLowOnly", "dealHideOwned"]
                .forEach(id => { const el = document.getElementById(id); if (el) el.checked = false; });
            },
          ],
        },
      );
    });
  }
  document.getElementById("genreMode").addEventListener("change", e => {
    applyPrefsChange({ prefs: { genreFilterMode: e.target.value } });
  });
  document.getElementById("rowHeroBackdrop").addEventListener("change", e => {
    state.prefs.rowHeroBackdrop = e.target.checked;
    state.prefs.rowHeroBackdropDefaulted = true;
    savePrefs();
    document.body.classList.toggle("row-hero-on", e.target.checked);
    if (e.target.checked) warmVisibleRowHeroes();
  });
  document.getElementById("mcScoreFallback")?.addEventListener("change", e => {
    state.prefs.mcScoreFallback = e.target.checked;
    savePrefs();
    renderTable();
  });
  document.getElementById("quickWinMax").addEventListener("input", e => {
    state.prefs.quickWinMaxHours = +e.target.value;
    document.getElementById("quickWinMaxVal").textContent = state.prefs.quickWinMaxHours;
    savePrefs();
    // Only the Quick Wins tab consumes quickWinMaxHours; re-rendering the picks
    // grid on other tabs would needlessly reload every cover (and bounce the
    // landscape detection). Refresh only when the visible tab is affected.
    if (state.prefs.picksTab === "quickWins") renderPicks();
  });
  normalizePicksLimit();
  renderPicksLimitButtons();
  document.getElementById("picksLimitGroup").addEventListener("click", e => {
    const btn = e.target.closest(".picks-limit-btn");
    if (!btn) return;
    setPicksLimitForView(picksLimitView(), +btn.dataset.limit || 16);
    renderPicksLimitButtons();
    renderPicks();
  });
  document.getElementById("togglePicks").addEventListener("click", () => {
    state.prefs.picksCollapsed = !(state.prefs.picksCollapsed === true);
    savePrefs();
    applyPicksCollapsedState();
    if (!state.prefs.picksCollapsed) renderPicks();
  });
  document.querySelectorAll(".pick-tab").forEach(btn => {
    btn.addEventListener("click", () => {
      const tab = btn.dataset.tab;
      // Tabs without an explicit pick-view (e.g., the shared "Top Rated") apply
      // to whichever pickView the active view maps to, so save against that.
      const rawViews = String(btn.dataset.pickView || "")
        .split(",")
        .map(s => s.trim())
        .filter(Boolean);
      const pv = state.activeView === "wishlist"
        ? "wishlist"
        : state.activeView === "itch"
          ? "itch"
          : (rawViews[0] || "library");
      if (pv === "library") {
        state.prefs.picksTab = tab;
        state.prefs.libraryPicksTab = tab;
      } else if (pv === "itch") {
        state.prefs.itchPicksTab = tab;
      } else {
        state.prefs.picksTab = tab;
      }
      savePrefs();
      renderPicks();
    });
  });
  // The drawer's store-chip row was removed in the filter consolidation;
  // the top-bar summary chips are the only store-filter UI now. Click handling
  // for those lives in the #summary listener below.
  document.getElementById("wishlistStoreChips")?.addEventListener("click", e => {
    const chip = e.target.closest(".wishlist-store-chip");
    if (!chip) return;
    applyPrefsChange(
      { prefs: { wishlistStoreFilter: chip.dataset.wishlistStore || "" } },
      { renderers: [renderWishlistStoreChips] },
    );
  });
  document.getElementById("customListFilterChips")?.addEventListener("click", e => {
    const chip = e.target.closest(".custom-list-filter-chip");
    if (!chip) return;
    const idx = Number(chip.dataset.customListFilter);
    if (!Number.isInteger(idx)) return;
    const current = state.prefs.customListFilter;
    const next = current === idx ? null : idx;
    applyPrefsChange(
      { prefs: { customListFilter: next } },
      { renderers: [renderCustomListFilterChips] },
    );
  });
  document.getElementById("summary").addEventListener("click", e => {
    // Collapse picks first when the user clicks a filter chip above the table.
    // Picks sits between #summary and the table, so leaving it open hides the
    // filter result below the fold. Excludes .summary-jump-chip (those switch
    // views, not apply filters in-place).
    if (e.target.closest(SUMMARY_FILTER_CHIP_SELECTOR)) {
      closePicksIfOpen();
    }
    const statusChip = e.target.closest(".status-chip");
    if (statusChip) {
      const val = statusChip.dataset.statusFilter;
      const next = state.sessionPrefs.statusFilter === val ? "" : val;
      applyPrefsChange({ sessionPrefs: { statusFilter: next } });
      return;
    }
    const storeChip = e.target.closest(".summary-store-chip");
    if (storeChip) {
      const val = storeChip.dataset.storeFilter || "";
      const next = state.prefs.storeFilter === val ? "" : val;
      applyPrefsChange({ prefs: { storeFilter: next } });
      return;
    }
    if (e.target.closest(".summary-stale-clear")) {
      clearMissingFromSync();
      return;
    }
    const staleChip = e.target.closest(".summary-stale-chip");
    if (staleChip) {
      applyPrefsChange({ sessionPrefs: { staleOnly: !state.sessionPrefs.staleOnly } });
      return;
    }
    const noiseChip = e.target.closest(".summary-noise-chip[data-open-noise-hidden]");
    if (noiseChip) {
      openHiddenPanel({ noiseOnly: true });
      return;
    }
    const dealChip = e.target.closest(".summary-deal-chip[data-wishlist-deal-filter]");
    if (dealChip) {
      const kind = dealChip.dataset.wishlistDealFilter;
      const patch = {};
      if (kind === "onSale") patch.dealOnSaleOnly = !state.prefs.dealOnSaleOnly;
      else if (kind === "historicalLow") patch.dealHistoricalLowOnly = !state.prefs.dealHistoricalLowOnly;
      else if (kind === "hideOwned") patch.dealHideOwned = !state.prefs.dealHideOwned;
      applyPrefsChange({ prefs: patch }, { renderers: [syncDealFilterControls] });
      return;
    }
    const chip = e.target.closest(".summary-jump-chip");
    if (!chip) return;
    const view = chip.dataset.jumpView;
    if (view) switchView(view);
  });
  document.getElementById("dashboardContent")?.addEventListener("click", e => {
    const chip = e.target.closest("[data-jump-view]");
    if (chip?.dataset.jumpView) switchView(chip.dataset.jumpView);
  });
  document.getElementById("dashboardContainer")?.addEventListener("click", e => {
    if (e.target.closest("[data-dash-goto-connections]")) {
      e.preventDefault();
      switchView("connections");
    }
    if (e.target.closest("[data-dash-goto-library]")) {
      e.preventDefault();
      switchView("library");
    }
  });
  const dedupEl = document.getElementById("crossStoreDedup");
  if (dedupEl) {
    dedupEl.addEventListener("change", () => {
      applyPrefsChange(
        { sessionPrefs: { crossStoreDedup: dedupEl.checked } },
        { recomputeDedup: true, skipDomSync: true },
      );
    });
  }
  document.getElementById("genreChips").addEventListener("click", e => {
    const chip = e.target.closest(".genre-chip");
    if (!chip) return;
    const genre = chip.dataset.genre;
    const cur = state.prefs.genreFilters || [];
    const next = cur.includes(genre) ? cur.filter(x => x !== genre) : [...cur, genre];
    applyPrefsChange({ prefs: { genreFilters: next } }, { renderers: [renderGenreChips] });
  });
  document.getElementById("tbody")?.addEventListener("click", (e) => {
    if (e.target.closest("[data-table-clear-filters]")) {
      e.preventDefault();
      clearAllFilters();
      return;
    }
    if (e.target.closest("[data-table-show-itch-nongames]")) {
      e.preventDefault();
      showItchNonGamesFromEmptyState();
      return;
    }
    if (e.target.closest("[data-table-goto-connections]")) {
      e.preventDefault();
      switchView("connections");
    }
  });
  document.getElementById("tbody").addEventListener("change", e => {
    const t = e.target;
    if (t.classList.contains("row-select")) {
      const tr = t.closest("tr");
      toggleSelection(t.dataset.gameKey, t.checked);
      if (tr) tr.classList.toggle("row-selected", t.checked);
      return;
    }
    if (!t.dataset.gameKey || !t.dataset.field) return;
    const g = findGameByKey(t.dataset.gameKey);
    if (!g) return;
    const field = t.dataset.field;
    if (field === "count_in_total") {
      setPersonal(g, "exclude_from_count", !t.checked);
      syncRowCountLabel();
      return;
    }
    setPersonal(g, field, t.value);
    const tr = t.closest("tr");
    if (tr) {
      updateRowInPlace(tr, g);
      if (field === "notes") updateHasNotesIndicatorInPlace(tr, g);
    }
    const statusFilterActive = !!state.sessionPrefs?.statusFilter;
    const sortAffected = state.sortKey === field || state.sortKey === "status";
    if ((field === "status" && (statusFilterActive || state.cleanupModeActive)) || sortAffected) {
      scheduleTableRerender();
    }
  });
  document.getElementById("selectAllVisible").addEventListener("change", e => {
    const list = state._visibleList || sortedGames(filteredGames());
    if (e.target.checked) list.forEach(g => state.selectedKeys.add(gameKey(g)));
    else list.forEach(g => state.selectedKeys.delete(gameKey(g)));
    updateBulkBar();
    invalidateTableCacheInPlace();
    renderTable();
  });
  document.getElementById("brandMark")?.addEventListener("click", () => {
    window.scrollTo(0, 0);
  });
  document.querySelectorAll(".view-tab").forEach(btn => {
    btn.addEventListener("click", () => {
      let view = btn.dataset.view || "library";
      // itch tab with no itch account: jump to the dashboard itch card instead
      // of opening the (quarantined) itch view.
      const jumpToItchCard = view === "itch" && !isItchTabAvailable();
      if (jumpToItchCard) view = "dashboard";
      if (view === state.activeView) {
        if (jumpToItchCard) scrollToItchCard();
        return;
      }
      // Pro users should not open Support (house promos use goToProView with the same guard).
      // Local admin (BAKLOG_ADMIN=1) can still open it to preview the pitch.
      if (view === 'pro' && !canOpenProView()) return;
      // Top-tab clicks (never drill-ins, never the dashboard drill helpers)
      // should land the user at the top of the page so they see the header,
      // summary, then picks, then table. Scroll BEFORE switchView so the
      // overlay → new content paints from y=0. Drill-ins go through
      // dashboard-drilldown.js which manages its own scroll target.
      cancelPendingScrollTarget();
      clearRowAdAnchor();
      const fromView = state.activeView;
      // Hide dashboard before scrollTo — otherwise jumping to y=0 while still on
      // the dashboard tab briefly exposes the mega hero at the top of the page.
      if (fromView === "dashboard" && view !== "dashboard") {
        document.getElementById("dashboardContainer")?.classList.add("hidden");
      }
      window.scrollTo(0, 0);
      switchView(view);
      if (jumpToItchCard) scrollToItchCard();
    });
  });
  document.getElementById("cleanupModeBtn").addEventListener("click", () => {
    if (state.activeView !== "library") return;
    state.cleanupModeActive = !state.cleanupModeActive;
    updateCleanupBtnState();
    state.selectedKeys.clear();
    updateBulkBar();
    state.focusedRowIndex = 0;
    refreshFilterUI();
  });
  document.getElementById("bulkBar")?.addEventListener("click", e => {
    if (e.target.closest("#bulkRemove")) {
      bulkRemove();
      return;
    }
    if (e.target.closest("#bulkRemoveFromListBtn")) {
      const idx = parseCustomListTabId(effectivePicksTab());
      if (idx < 0) return;
      const keys = [...state.selectedKeys];
      const removed = removeKeysFromCustomList(idx, keys);
      if (removed) {
        state.selectedKeys.clear();
        updateBulkBar();
        invalidateTableCacheInPlace();
        renderTable();
        renderCustomPickTabs();
        renderCustomListFilterChips();
        renderPicks();
        showCustomListNotice(`Removed ${removed} from list.`);
      }
      return;
    }
    const addBtn = e.target.closest(".bulk-add-list");
    if (addBtn) {
      const idx = Number(addBtn.dataset.listIndex);
      if (!Number.isFinite(idx)) return;
      const keys = [...state.selectedKeys];
      const { added, skippedFull } = addKeysToCustomList(idx, keys);
      document.getElementById("bulkAddToListMenu")?.classList.add("hidden");
      document.getElementById("bulkAddToListBtn")?.setAttribute("aria-expanded", "false");
      state.selectedKeys.clear();
      updateBulkBar();
      invalidateTableCacheInPlace();
      renderTable();
      renderCustomPickTabs();
      renderCustomListFilterChips();
      renderPicks();
      if (added && skippedFull) {
        showCustomListNotice(`Added ${added}; ${skippedFull} skipped (${CUSTOM_LIST_MAX_KEYS} max).`);
      } else if (added) {
        showCustomListNotice(`Added ${added} to list.`);
      } else if (skippedFull) {
        showCustomListNotice(`List is full (${CUSTOM_LIST_MAX_KEYS} max).`);
      }
      return;
    }
    const btn = e.target.closest(".bulk-status");
    if (btn?.dataset.status) bulkSetStatus(btn.dataset.status);
  });
  const bulkAddBtn = document.getElementById("bulkAddToListBtn");
  const bulkAddMenu = document.getElementById("bulkAddToListMenu");
  bulkAddBtn?.addEventListener("click", e => {
    e.stopPropagation();
    renderBulkAddToListMenu();
    const open = bulkAddMenu?.classList.toggle("hidden") === false;
    bulkAddBtn.setAttribute("aria-expanded", open ? "true" : "false");
  });
  document.addEventListener("click", e => {
    if (!e.target.closest("#bulkAddToListBtn") && !e.target.closest("#bulkAddToListMenu")) {
      bulkAddMenu?.classList.add("hidden");
      bulkAddBtn?.setAttribute("aria-expanded", "false");
    }
  });
  document.getElementById("bulkClear").addEventListener("click", () => {
    state.selectedKeys.clear();
    updateBulkBar();
    invalidateTableCacheInPlace();
    renderTable();
  });
  document.getElementById("tbody").addEventListener("keydown", e => {
    const t = e.target;
    if (!t.classList.contains("notes-input") || e.key !== "Escape") return;
    e.preventDefault();
    const g = findGameByKey(t.dataset.gameKey);
    if (g) t.value = getPersonal(g).notes || "";
    t.blur();
  });
  document.getElementById("tbody").addEventListener("mouseover", e => {
    const tr = e.target.closest("tr.row-has-hero");
    if (tr) preloadRowHeroEl(tr);
  });
  document.getElementById("tbody").addEventListener("click", e => {
    if (handleNotesAffordanceClick(e.target)) {
      e.stopPropagation();
      return;
    }
    const coverEl = e.target.closest(".cover-wrap, .cover");
    if (coverEl) {
      const tr = coverEl.closest("tr[data-row-key]");
      if (tr) {
        e.stopPropagation();
        openCoverGallery(tr.dataset.rowKey);
        return;
      }
    }
    if (!e.target.closest("select, input, a, button, [data-hltb-edit], .has-notes-dot, .notes-open-btn")) {
      const tr = e.target.closest("tr[data-row-key]");
      if (tr) {
        state.focusedRowIndex = Number(tr.dataset.rowIndex || -1);
        focusRow(tr.dataset.rowKey);
      }
    }
    const steamCell = e.target.closest("[data-steam-match]");
    if (steamCell && (e.shiftKey || e.altKey)) {
      const g = findGameByKey(steamCell.dataset.steamMatch);
      if (!g) return;
      const existing = getPersonal(g).steam_match_override ?? "";
      const next = prompt("Steam app id for this game (blank to reset, none for no Steam match):", existing);
      if (next === null) return;
      const value = String(next).trim().toLowerCase();
      if (value === "") setPersonal(g, "steam_match_override", null);
      else if (value === "none" || value === "0") setPersonal(g, "steam_match_override", "none");
      else {
        const appid = Number(value);
        if (!Number.isInteger(appid) || appid <= 0) return;
        setPersonal(g, "steam_match_override", appid);
      }
      renderTable();
      return;
    }
    const btn = e.target.closest("[data-hltb-edit]");
    if (!btn) return;
    const g = findGameByKey(btn.dataset.hltbEdit);
    if (!g) return;
    if (e.shiftKey || e.altKey) {
      const existing = getPersonal(g).hltb_override ?? "";
      const next = prompt("Override HLTB main hours (blank to reset):", existing);
      if (next === null) return;
      const value = String(next).trim();
      setPersonal(g, "hltb_override", value === "" ? null : Number(value));
      renderTable();
      return;
    }
    const hltbName = g.hltb_name || g.name || "";
    if (!hltbName) return;
    const url = `https://howlongtobeat.com/?q=${encodeURIComponent(hltbName)}`;
    window.open(url, "_blank", "noopener");
  });
  document.addEventListener("click", e => {
    if (e.target.closest(".pick-card-drag-handle")) return;
    const card = e.target.closest(".pick-card");
    if (!card) return;
    focusGame(card.dataset.gameKey);
  });
  document.addEventListener("keydown", createGlobalKeydownHandler({
    canUndo,
    performUndo,
    closeFiltersDrawer,
    updateBulkBar,
    renderTable,
    visibleListForKeyboard,
    scrollToRowIndex,
    openStoreForFocused,
    setPersonal,
    gameKey,
    toggleSelection,
  }));
  const runPickForMe = (e) => {
    let list = filteredGames();
    if (state.activeView === "library") {
      if (!e.shiftKey) list = list.filter(g => getPersonal(g).status === "backlog");
    } else if (!e.shiftKey) {
      const onSale = list.filter(g => { const d = getDealInfo(g); return d && (d.cut || 0) > 0; });
      if (onSale.length) list = onSale;
    }
    if (!list.length) return;
    const pick = list[Math.floor(Math.random() * list.length)];
    focusGame(gameKey(pick));
  };
  document.getElementById("pickForMe").addEventListener("click", runPickForMe);
  document.getElementById("pickForMeKebab")?.addEventListener("click", (e) => {
    document.getElementById("kebabMenu")?.classList.remove("open");
    runPickForMe(e);
  });
  document.getElementById("reloadData").addEventListener("click", async () => {
    kebabMenu.classList.remove("open");
    try { await reloadGames(); } catch { alert("Could not reload library files. Run the fetch scripts (fetch_games.py, fetch_gog.py, etc.) and reload."); }
  });
  kebabMenu.querySelectorAll("button, label").forEach(el => {
    el.addEventListener("click", () => kebabMenu.classList.remove("open"));
  });
  bindAddGameModal();
  bindOrphanPruneUI();
  bindHiddenPanelUI();
  initCustomListsUi();
  initCustomListPicksDnd();
  bindColumnPicker();
  document.getElementById("exportPersonal").addEventListener("click", () => {
    download("baklog-personal.json", JSON.stringify(exportPersonalDoc(), null, 2), "application/json");
  });
  document.getElementById("exportLibraryBackup")?.addEventListener("click", async () => {
    kebabMenu.classList.remove("open");
    try {
      const doc = await exportLibraryBackupDoc();
      const count = Object.keys(doc.catalogs || {}).length;
      if (!count) {
        showKebabBanner("No library catalogs found to export.", { error: true });
        return;
      }
      download("baklog-library-backup.json", JSON.stringify(doc), "application/json");
    } catch (err) {
      showKebabBanner(`Library export failed: ${err?.message || err}`, { error: true });
    }
  });
  function showKebabBanner(message, { error = false } = {}) {
    const banner = document.getElementById('bootErrorBanner');
    if (!banner) return;
    const tone = error ? 'text-red-400' : 'text-amber-400';
    banner.innerHTML = `<div class="migration-banner-body"><span class="${tone}">${escapeHtml(message)}</span></div>`;
    banner.classList.remove('hidden');
    void import('./notice-toast.js').then(({ adoptNoticeToast }) => {
      adoptNoticeToast(banner, { variant: 'boot', role: error ? 'alert' : 'status' });
    });
  }

  for (const btn of document.querySelectorAll("#reportBug, #reportBugHeader")) {
    btn.addEventListener("click", () => {
      openBugReportDialog();
    });
  }
  document.getElementById("checkUpdates")?.addEventListener("click", async () => {
    kebabMenu.classList.remove("open");
    try {
      const { checkForUpdates, showUpdateToast } = await import('./update-check.js');
      let frozen;
      try {
        const cfg = await (await fetch('/api/config')).json();
        frozen = cfg?.frozen === true;
      } catch {
        /* optional */
      }
      await checkForUpdates({
        source: 'manual',
        frozen,
        onNotice: (msg, opts) => showUpdateToast(msg, opts),
      });
    } catch (err) {
      showKebabBanner(`Update check failed: ${err?.message || err}`, { error: true });
    }
  });
  const bootUpdateRow = document.getElementById('checkUpdatesOnBootRow');
  const bootUpdateToggle = document.getElementById('checkUpdatesOnBoot');
  if (bootUpdateToggle) {
    bootUpdateToggle.checked = state.prefs.checkUpdatesOnBoot !== false;
    bootUpdateToggle.addEventListener('change', () => {
      state.prefs.checkUpdatesOnBoot = bootUpdateToggle.checked;
      savePrefs();
    });
  }
  fetch('/api/config').then((res) => res.json()).then((cfg) => {
    if (cfg?.frozen === true && bootUpdateRow) bootUpdateRow.classList.remove('hidden');
    const version =
      typeof cfg?.version === "string" ? cfg.version.trim() : "";
    const versionEl = document.getElementById('kebabAppVersion');
    if (versionEl && version) {
      versionEl.textContent = `Version ${version}`;
      versionEl.classList.remove('hidden');
    }
    const badge = document.getElementById("brandVersionBadge");
    const badgeWrap = document.getElementById("brandVersionBadgeWrap");
    if (badge && version) {
      badge.textContent = `v${version}`;
      badge.classList.remove("hidden");
      badge.removeAttribute("aria-hidden");
      if (badgeWrap) {
        badgeWrap.setAttribute("aria-label", `Beta version ${version}`);
        const runtime =
          typeof cfg?.runtime_label === "string"
            ? cfg.runtime_label.trim()
            : "";
        badgeWrap.title = runtime
          ? `BAKLOG v${version} (${runtime})`
          : `BAKLOG v${version}`;
      }
    }
  }).catch(() => {});
  document.getElementById("copyDiagnostics")?.addEventListener("click", async () => {
    kebabMenu.classList.remove("open");
    try {
      const res = await baklogFetch('/api/diagnostics');
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || 'Diagnostics request failed');
      await navigator.clipboard.writeText(JSON.stringify(data, null, 2));
      showKebabBanner('Diagnostics copied to clipboard.');
    } catch (err) {
      showKebabBanner(`Copy diagnostics failed: ${err?.message || err}`, { error: true });
    }
  });
  document.getElementById("joinDiscord")?.addEventListener("click", () => {
    kebabMenu.classList.remove("open");
  });
  document.getElementById("importNotes").addEventListener("change", async e => {
    const file = e.target.files[0];
    if (!file) return;
    try {
      mergeImportedPersonalDoc(JSON.parse(await file.text()));
      applyPrefsChange();
      renderSummary();
      renderPicks();
      renderTable();
    } catch (err) {
      console.warn('[importNotes] invalid JSON', err);
      reportError(err, { source: 'importNotes', kind: 'import' });
      showKebabBanner('Personal data import failed - file is not valid JSON.', { error: true });
    }
    e.target.value = "";
  });
  document.getElementById("importLibraryBackup")?.addEventListener("change", async e => {
    const file = e.target.files[0];
    if (!file) return;
    kebabMenu.classList.remove("open");
    try {
      const result = await importLibraryBackupDoc(JSON.parse(await file.text()));
      await reloadGames();
      applyPrefsChange();
      renderSummary();
      renderPicks();
      renderTable();
      const count = result?.count ?? Object.keys(result?.imported || {}).length;
      showKebabBanner(`Library backup imported (${count} catalog file${count === 1 ? '' : 's'}).`);
    } catch (err) {
      console.warn('[importLibraryBackup] failed', err);
      reportError(err, { source: 'importLibraryBackup', kind: 'import' });
      showKebabBanner(`Library import failed: ${err?.message || err}`, { error: true });
    }
    e.target.value = "";
  });
  initTablePhoneLayout();
  initTableDensity();
  bindNotesDialog();
  initHeaderNavMenu();
}
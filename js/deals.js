import { state } from './state.js';
import { displayCurrency, formatMoney, normalizeCurrencyCode } from './currency.js';
import { escapeHtml, escapeAttr } from './dom-util.js';
import {
  gameKey,
  gameId,
  gameStore,
  normalizeGame,
  normalizeNameForDedup,
  scoreInfoFor,
  reviewScoreCellHtml,
  reviewScoreTitle,
  reviewSourcesTitle,
  hltbMain,
  coverFallbackFor,
  libraryCoverFor,
  formatDollar,
  wishlistBadgeHtml,
  earlyAccessRibbonHtml,
  isCleanupCandidate,
  wishlistEntryStore,
} from './game-core.js';
import { isPlatformToken } from './genres.js';
import {
  isEarlyAccess,
  nativeSaleUsable,
  originalCurrencyPrice,
  qualifiedHistoricalLows,
  selectBestDeal,
  visibleCrossStoreOffers,
} from './table-query.js';
import { savePrefs } from './prefs.js';
import { refreshFilterUI, switchView } from './filters-ui.js';
import { affiliateUrl } from './affiliate.js';
import { isItadDealsAvailable } from './connections-status.js';

/** Cut-depth modifier class — emerald default, big-gradient for 50%+,
 *  amber→red→pink gradient for 75%+. Matches the pre-CSS-extract project. */
/** Weighted on-base average for deal quality (mirrors sabermetrics.wishlistWoba). */
export function computeWishlistWoba(g, d, cutOverride) {
  const dinfo = d || getDealInfo(g);
  if (!dinfo) return null;
  const cut = cutOverride ?? (dinfo.cut || 0);
  const score = scoreInfoFor(g);
  const r = score.credible ? (score.shown ?? 0) : 0;
  let woba = cut * 0.4 + (dinfo.isHistoricalLow ? 25 : 0) + (r >= 80 ? 10 : r >= 70 ? 5 : 0);
  if (dinfo.price != null) woba -= Math.max(0, dinfo.price - 20) * 0.2;
  return Math.round(woba * 10) / 10;
}

export function cutBucketClass(cut) {
  if (!Number.isFinite(cut) || cut <= 0) return "";
  if (cut >= 75) return "deal-cut-huge";
  if (cut >= 50) return "deal-cut-big";
  return "";
}

export function isStealDeal(g) {
  const d = getDealInfo(g);
  if (!d) return false;
  const cut = d.cut || 0;
  if (cut <= 0) return false;
  const score = scoreInfoFor(g);
  if (!score.credible || score.shown < 80) return false;
  return cut >= 50 || d.isHistoricalLow;
}

export function wishlistGamesWithDeals(wl) {
  return wl.filter(g => {
    const d = getDealInfo(g);
    return d && (d.cut || 0) > 0;
  });
}

/** Tooltip on the Today's top deal label (deal score, not lowest price). */
export const TOP_DEAL_LABEL_TOOLTIP =
  'Picks the on-sale wishlist title with the highest deal score: discount %, plus bonuses for historical lows and strong review scores, with a small penalty for prices above $30. Not always the cheapest price.';

export function syncDealFilterControls() {
  const onSaleEl = document.getElementById("dealOnSaleOnly");
  if (onSaleEl) onSaleEl.checked = !!state.prefs.dealOnSaleOnly;
  const lowEl = document.getElementById("dealHistoricalLowOnly");
  if (lowEl) lowEl.checked = !!state.prefs.dealHistoricalLowOnly;
  const hideOwnedEl = document.getElementById("dealHideOwned");
  if (hideOwnedEl) hideOwnedEl.checked = !!state.prefs.dealHideOwned;
  const minEl = document.getElementById("dealMinDiscount");
  const minVal = document.getElementById("dealMinDiscountVal");
  if (minEl) minEl.value = String(state.prefs.dealMinDiscount || 0);
  if (minVal) minVal.textContent = String(state.prefs.dealMinDiscount || 0);
}

export function drillWishlistDealFilter({ onSaleOnly, minDiscount, stealsOnly } = {}) {
  if (stealsOnly) {
    state.prefs.dealStealsOnly = true;
    // Steals card uses isStealDeal (rating ≥ 80 and cut ≥ 50 or historical low).
    // Clear looser deal toggles so the wishlist matches the card exactly.
    state.prefs.dealOnSaleOnly = false;
    state.prefs.dealHistoricalLowOnly = false;
    state.prefs.dealMinDiscount = 0;
  } else {
    if (state.prefs.dealStealsOnly) state.prefs.dealStealsOnly = false;
    if (onSaleOnly) state.prefs.dealOnSaleOnly = true;
    if (minDiscount != null) state.prefs.dealMinDiscount = minDiscount;
  }
  syncDealFilterControls();
  savePrefs();
  if (state.activeView !== "wishlist") switchView("wishlist");
  else refreshFilterUI();
  // Defer import to avoid deals ↔ table-ui cycle at module load.
  import('./table-ui.js').then(({ setPendingScrollTarget, scheduleScrollAfterChromeSettled }) => {
    setPendingScrollTarget({ kind: 'toolbar', smooth: false });
    scheduleScrollAfterChromeSettled();
  }).catch(() => { /* audit/dev only best-effort */ });
}

/** Display a deal in its original currency when no conversion is available. */
export function formatDealPrice(d, { regular = false } = {}) {
  if (!d) return null;
  const unconverted = d.price == null && d.originalPrice != null;
  const price = unconverted ? d.originalPrice : d.price;
  if (price == null) return null;
  const currency = unconverted ? d.originalCurrency : d.currency;
  if (regular) {
    const reg = unconverted ? d.originalRegular : d.regular;
    if (reg == null || !(reg > price)) return null;
    return currency ? formatMoney(reg, currency) : formatDollar(reg);
  }
  return currency ? formatMoney(price, currency) : formatDollar(price);
}

export function dealHeroCardHtml(g) {
  const d = getDealInfo(g);
  const key = gameKey(g);
  const cover = libraryCoverFor(g);
  const headerFallback = coverFallbackFor(g);
  const cut = d?.cut || 0;
  const priceLabel = formatDealPrice(d);
  const regularLabel = formatDealPrice(d, { regular: true });
  const shop = d?.shop ? `@ ${escapeHtml(d.shop)}` : "";
  const lowPin = dealLowBadgeHtml(d);
  const droppedPin = dealDroppedBadgeHtml(g);
  const ownedPin = ownedElsewhereBadgeHtml(g);
  const priceHtml = priceLabel != null
    ? `<span class="deal-hero-price">${priceLabel}</span>${regularLabel != null ? `<span class="deal-hero-regular">${regularLabel}</span>` : ""}`
    : `<span class="deal-hero-price">${cut > 0 ? `${cut}% off` : "On sale"}</span>`;
  const reviewPct = scoreInfoFor(g).source ? reviewScoreCellHtml(g) : null;
  const hltb = hltbMain(g);
  const hltbLabel = hltb != null && hltb > 0 ? `${hltb}h` : null;
  const genres = (g.genres || []).filter(x => !isPlatformToken(x) && !/^early access$/i.test(x)).slice(0, 2);
  const statPills = [];
  if (reviewPct) statPills.push(`<span class="deal-hero-stat" title="${escapeAttr(reviewScoreTitle(g))}"><span class="deal-hero-stat-dot deal-hero-stat-dot-review"></span>${reviewPct}</span>`);
  if (hltbLabel) statPills.push(`<span class="deal-hero-stat" title="HLTB main story"><span class="deal-hero-stat-dot deal-hero-stat-dot-hltb"></span>${hltbLabel}</span>`);
  const genreLine = genres.length
    ? `<span class="deal-hero-genres">${genres.map(escapeHtml).join(" · ")}</span>`
    : "";
  const statStrip = (statPills.length || genreLine)
    ? `<div class="deal-hero-stats">
        <div class="deal-hero-stats-row">${statPills.join("")}${genreLine}</div>
      </div>`
    : "";
  const heroBadges = [];
  if (cut > 0) heroBadges.push(`<span class="deal-cut-badge ${cutBucketClass(cut)}">-${cut}%</span>`);
  const woba = computeWishlistWoba(g, d, cut);
  if (woba != null && woba > 0) {
    heroBadges.push(`<span class="deal-woba-pill" title="Weighted on-base average (deal quality)">wOBA ${woba}</span>`);
  }
  if (lowPin) heroBadges.push(lowPin);
  if (droppedPin) heroBadges.push(droppedPin);
  const wlBadge = wishlistBadgeHtml(g);
  if (wlBadge) heroBadges.push(wlBadge);
  if (ownedPin) heroBadges.push(ownedPin);
  const heroBadgesHtml = heroBadges.slice(0, 4).join("");
  // On the wishlist view the row is right there in the table below — wire the
  // card to jump to the actual sale page (deal URL) instead of re-focusing the
  // same row. The bind-events click handler picks up data-deal-url on wishlist.
  const dealUrl = d?.url ? ` data-deal-url="${escapeAttr(d.url)}"` : "";
  return `<button type="button" class="deal-card-clickable deal-hero dash-card deal-rail-card text-left w-full" data-action="deal-hero" data-key="${escapeAttr(key)}"${dealUrl} title="Jump to ${escapeAttr(g.name)} on Wishlist">
    <div class="dash-kpi-label" title="${escapeAttr(TOP_DEAL_LABEL_TOOLTIP)}">Today&apos;s top deal</div>
    <div class="deal-hero-body mt-2">
      <span class="cover-wrap deal-hero-cover-wrap${window.coverLandscapeAttr(cover)}">
        <img class="deal-hero-cover${window.coverLandscapeAttr(cover)}" src="${escapeAttr(cover)}" data-fallback="${escapeAttr(headerFallback)}" data-name="${escapeAttr(g.name)}" alt="" loading="lazy" onload="window.markLandscape(this)" onerror="window.coverFallback(this)" />
        ${earlyAccessRibbonHtml(g)}
      </span>
      <div class="deal-hero-meta min-w-0 flex-1">
        <div class="deal-hero-top">
          <div class="deal-hero-name font-medium text-slate-100">${escapeHtml(g.name)}</div>
          <div class="deal-hero-prices mt-1">${priceHtml}${shop ? `<span class="text-xs text-slate-400 ml-1">${shop}</span>` : ""}</div>
        </div>
        <div class="deal-hero-badges flex flex-wrap items-center gap-1.5">
          ${heroBadgesHtml}
        </div>
        ${statStrip}
      </div>
    </div>
  </button>`;
}

export function dealHeroEmptyHtml(opts = {}) {
  const hint = opts.noWishlist
    ? "Connect a store and run its wishlist fetcher to start tracking deals."
    : "No active deals right now - check back after the next price refresh.";
  return `<div class="dash-card deal-rail-card deal-hero-empty">
    <div class="dash-kpi-label" title="${escapeAttr(TOP_DEAL_LABEL_TOOLTIP)}">Today&apos;s top deal</div>
    <div class="text-sm text-slate-400 mt-3">${hint}</div>
  </div>`;
}

const CUT_BUCKETS = [
  { id: "light", label: "Light", short: "<25%", min: 1, max: 24, cls: "sale-bucket-light" },
  { id: "medium", label: "Medium", short: "25–49%", min: 25, max: 49, cls: "sale-bucket-medium" },
  { id: "deep", label: "Deep", short: "50–74%", min: 50, max: 74, cls: "sale-bucket-deep" },
  { id: "huge", label: "Huge", short: "75%+", min: 75, max: 100, cls: "sale-bucket-huge" },
];

function bucketCuts(cuts) {
  const counts = CUT_BUCKETS.map(b => ({ ...b, count: 0 }));
  for (const c of cuts) {
    if (!Number.isFinite(c) || c <= 0) continue;
    for (const bucket of counts) {
      if (c >= bucket.min && c <= bucket.max) { bucket.count++; break; }
    }
  }
  return counts;
}

export function dealSaleScoreboardCardHtml({ onSaleCount, totalCount, avgCut, bestCut, bestCutGame, hasPricing, cuts }) {
  if (!hasPricing) {
    return `<button type="button" class="deal-card-clickable dash-card deal-rail-card text-left w-full" data-action="deal-on-sale" title="Show wishlist items on sale">
      <div class="dash-kpi-label" title="Wishlist sale stats from store prices and ITAD">Sale scoreboard</div>
      <div class="text-xs text-slate-400 mt-2">Refresh a wishlist from Fetcher health to see store sale stats.</div>
    </button>`;
  }
  const noSale = onSaleCount === 0;
  const bestLabel = bestCutGame ? `<div class="sale-stat-caption truncate" title="${escapeAttr(bestCutGame)}">${escapeHtml(bestCutGame)}</div>` : "";
  const buckets = bucketCuts(cuts || []);
  const total = buckets.reduce((a, b) => a + b.count, 0);
  const distHtml = total
    ? `<div class="sale-distribution">
        <div class="sale-distribution-label">Cut distribution</div>
        <div class="sale-distribution-bar" role="img" aria-label="Cut depth distribution">
          ${buckets.map(b => b.count
            ? `<span class="sale-distribution-seg ${b.cls}" style="flex: ${b.count};" title="${b.label} (${b.short}): ${b.count}"></span>`
            : ""
          ).join("")}
        </div>
        <div class="sale-distribution-legend">
          ${buckets.map(b => `<span class="sale-distribution-tick ${b.count ? "" : "sale-distribution-tick-empty"}" title="${b.label} (${b.short})">
            <span class="sale-distribution-swatch ${b.cls}"></span>
            <span class="sale-distribution-tick-label">${b.label}</span>
            <span class="sale-distribution-tick-count">${b.count}</span>
          </span>`).join("")}
        </div>
      </div>`
    : "";
  return `<button type="button" class="deal-card-clickable dash-card deal-rail-card text-left w-full" data-action="deal-on-sale" title="Show wishlist items on sale">
    <div class="dash-kpi-label" title="Wishlist sale stats from store prices and ITAD">Sale scoreboard</div>
    <div class="sale-scoreboard mt-2">
      <div class="sale-stat" title="Wishlist items with an active discount">
        <div class="sale-stat-label">On sale</div>
        <div class="sale-stat-value">${onSaleCount}<span class="sale-stat-suffix"> / ${totalCount}</span></div>
      </div>
      <div class="sale-stat" title="Average discount % across on-sale wishlist items">
        <div class="sale-stat-label">Avg cut</div>
        <div class="sale-stat-value sale-stat-cut ${noSale ? "sale-stat-muted" : cutBucketClass(avgCut)}">${noSale ? " - " : `-${avgCut}%`}</div>
      </div>
      <div class="sale-stat" title="Deepest discount on the wishlist right now">
        <div class="sale-stat-label">Best cut</div>
        <div class="sale-stat-value sale-stat-cut ${noSale ? "sale-stat-muted" : `sale-stat-best ${cutBucketClass(bestCut)}`}">${noSale ? " - " : `-${bestCut}%`}</div>
        ${noSale ? "" : bestLabel}
      </div>
    </div>
    ${distHtml}
  </button>`;
}

export function dealStealsCardHtml(steals) {
  if (!steals.length) {
    return `<button type="button" class="deal-card-clickable dash-card deal-rail-card text-left w-full" data-action="deal-steals" title="Show wishlist steals (50%+ off, 80%+ rated)">
      <div class="dash-kpi-label" title="Wishlist games 50%+ off (or historical low) with a Steam/MC score of 80 or higher. ${escapeAttr(reviewSourcesTitle())}">Steals waiting</div>
      <div class="text-xs text-slate-400 mt-1">50%+ off or historical low · 80%+ rated</div>
      <div class="text-xs text-slate-400 mt-3">No steals match right now.</div>
    </button>`;
  }
  const ranked = [...steals].sort((a, b) => dealScore(b) - dealScore(a));
  const shown = ranked.slice(0, 6);
  const remaining = ranked.length - shown.length;
  const rows = shown.map(g => {
    const cover = libraryCoverFor(g);
    const fb = coverFallbackFor(g);
    const d = getDealInfo(g) || {};
    const cut = d.cut || 0;
    const cutLabel = cut > 0 ? `-${cut}%` : "★";
    const cutCls = cut > 0 ? cutBucketClass(cut) : "";
    const low = d.isHistoricalLow ? `<span class="steal-row-low" title="${d.lowKind === "year" ? "1-year low" : "All-time low"}">★</span>` : "";
    const dropped = itadPriceDropped(g) ? '<span class="deal-badge-drop" title="Price dropped">↓</span>' : "";
    const owned = isOwnedByTitle(g.name) ? '<span class="owned-elsewhere-pill">own</span>' : "";
    const priceLabel = formatDealPrice(d);
    const price = priceLabel != null ? `<span class="steal-row-price">${priceLabel}</span>` : "";
    const shopFull = d.shop || "";
    const shopShort = dealShopShort(shopFull);
    const shopCls = `steal-row-shop steal-row-shop-${shopSlug(shopFull)}`;
    const shop = shopShort ? `<span class="${shopCls}" title="Deal on ${escapeAttr(shopFull)}">${escapeHtml(shopShort)}</span>` : "";
    const scoreHtml = scoreInfoFor(g).source
      ? `<span class="steal-row-score" title="${escapeAttr(reviewScoreTitle(g))}">${reviewScoreCellHtml(g)}</span>`
      : "";
    const key = gameKey(g);
    return `<button type="button" class="steal-row" data-action="deal-steal-jump" data-key="${escapeAttr(key)}" title="Jump to ${escapeAttr(g.name)} on Wishlist${shopFull ? ` (deal on ${escapeAttr(shopFull)})` : ""}">
      <img class="steal-row-cover" src="${escapeAttr(cover)}" data-fallback="${escapeAttr(fb)}" data-name="${escapeAttr(g.name)}" alt="" loading="lazy" onerror="window.coverFallback(this)" />
      <span class="steal-row-name truncate">${escapeHtml(g.name)}</span>
      ${shop}
      ${dropped}
      ${low}
      ${owned}
      ${scoreHtml}
      <span class="steal-row-cut ${cutCls}">${cutLabel}</span>
      ${price}
    </button>`;
  }).join("");
  // The "view on wishlist" passive footer is useful on the dashboard but
  // redundant when the user is already on the wishlist view — hidden via CSS
  // (html[data-init-view="wishlist"] .steal-list-footer-passive).
  const footer = remaining > 0
    ? `<div class="steal-list-footer" data-action="deal-steals" title="Show all steals">+${remaining} more · view all →</div>`
    : `<div class="steal-list-footer steal-list-footer-passive" data-action="deal-steals" title="Show all steals on wishlist">View on wishlist →</div>`;
  return `<div class="dash-card steal-card deal-rail-card" title="50%+ off or historical low · 80%+ rated">
    <div class="flex items-baseline justify-between gap-2">
      <div>
        <div class="dash-kpi-label" title="Wishlist games 50%+ off (or historical low) with a Steam/MC score of 80 or higher. ${escapeAttr(reviewSourcesTitle())}">Steals waiting</div>
        <div class="text-[10px] text-slate-400 mt-0.5">50%+ off or historical low · 80%+ rated</div>
      </div>
      <div class="text-sm font-semibold text-slate-300">${steals.length}</div>
    </div>
    <div class="steal-list mt-2">${rows}</div>
    ${footer}
  </div>`;
}

export function buildOwnedNormNames() {
  state.ownedNormNames = new Set();
  state.ownedSteamAppids = new Set();
  for (const g of state.allGames) {
    // Steam identifiers remain known even when another store's copy is displayed.
    if (!state.crossStoreHiddenKeys.has(gameKey(g))) {
      const n = normalizeNameForDedup(g.name);
      if (n) state.ownedNormNames.add(n);
    }
    // Precompute owned Steam appids so isClaimOwned() is an O(1) lookup instead
    // of scanning state.allGames per claim (the Claimable Now clear-lag path
    // calls it ~5× per claim per dismiss). Mirror both appid resolutions used
    // by isClaimOwned: g.appid??g.id for explicit steam rows, and gameId(g)
    // (id-first) for the gameKey('steam:<id>') match.
    if (g.store === 'steam') {
      const a = g.appid ?? g.id;
      if (a != null && a !== '') state.ownedSteamAppids.add(String(a));
    }
    if (gameStore(g) === 'steam') {
      const gid = gameId(g);
      if (gid != null && gid !== '') state.ownedSteamAppids.add(String(gid));
    }
  }
}

export function isOwnedByTitle(name) {
  const n = normalizeNameForDedup(name);
  return n && state.ownedNormNames.has(n);
}

export { isCleanupCandidate };

export function getItadForGame(g) {
  if (!isItadDealsAvailable()) return null;
  const key = gameKey(g);
  if (state.itadByKey[key]) return state.itadByKey[key];
  const ng = normalizeGame(g);
  if (ng.store === "steam" || ng.store === "wishlist") {
    const alt = state.itadByKey[`steam:${ng.id}`] || state.itadByKey[`wishlist:${ng.id}`];
    if (alt) return alt;
  }
  return null;
}

function itadKeysForGame(g) {
  const keys = [gameKey(g)];
  const ng = normalizeGame(g);
  if (ng.store === "steam" || ng.store === "wishlist") {
    keys.push(`steam:${ng.id}`, `wishlist:${ng.id}`);
  }
  return keys;
}

export function itadPriceDropped(g) {
  if (!isItadDealsAvailable()) return false;
  for (const k of itadKeysForGame(g)) {
    if (state.itadPriceDroppedKeys.has(k)) return true;
  }
  return false;
}

function historicalLowTooltip(d, kind) {
  const amount = kind === "year" ? d?.historyLowYear : d?.historyLowAll;
  const label = kind === "year"
    ? "Lowest price in the past year"
    : "Lowest recorded price (all-time)";
  if (amount != null && Number.isFinite(Number(amount))) {
    return `${label} - was ${formatDollar(Number(amount))}`;
  }
  return label;
}

export function dealDroppedBadgeHtml(g) {
  return itadPriceDropped(g)
    ? '<span class="deal-badge-drop" title="Price dropped since your last ITAD refresh">↓ dropped</span>'
    : "";
}

export function ownedElsewhereBadgeHtml(g) {
  return isOwnedByTitle(g.name)
    ? '<span class="owned-elsewhere-pill" title="You already own this (matched by title in your library)">owned</span>'
    : "";
}

export function dealLowBadgeHtml(d) {
  if (!d) return "";
  if (d.lowKind === "all" || (d.isHistoricalLow && !d.isHistoricalLowYear)) {
    return `<span class="deal-badge-low" title="${escapeAttr(historicalLowTooltip(d, "all"))}">★ all-time</span>`;
  }
  if (d.lowKind === "year" || d.isHistoricalLowYear) {
    return `<span class="deal-badge-low deal-badge-low-year" title="${escapeAttr(historicalLowTooltip(d, "year"))}">★ 1yr low</span>`;
  }
  if (d.isHistoricalLow) {
    const tip = historicalLowTooltip(d, "all") || historicalLowTooltip(d, "year") || "Historical low";
    return `<span class="deal-badge-low" title="${escapeAttr(tip)}">★ low</span>`;
  }
  return "";
}

/** Compact star-only variant for the library/wishlist price column. Mirrors
 *  the dashboard steals-row visual (small amber star, tooltip carries the
 *  meaning) so the cell stays narrow. */
export function priceLowStarHtml(d) {
  if (!d) return "";
  const allTime = d.lowKind === "all" || (d.isHistoricalLow && !d.isHistoricalLowYear);
  const yearLow = d.lowKind === "year" || d.isHistoricalLowYear;
  if (allTime) {
    return `<span class="price-low-star" title="${escapeAttr(historicalLowTooltip(d, "all"))}">★</span>`;
  }
  if (yearLow) {
    return `<span class="price-low-star price-low-star-year" title="${escapeAttr(historicalLowTooltip(d, "year"))}">★</span>`;
  }
  if (d.isHistoricalLow) {
    const tip = historicalLowTooltip(d, "all") || historicalLowTooltip(d, "year") || "Historical low";
    return `<span class="price-low-star" title="${escapeAttr(tip)}">★</span>`;
  }
  return "";
}

export function applyItadPriceSnapshot(prevByKey, nextByKey) {
  state.itadPriceDroppedKeys = new Set();
  for (const [key, n] of Object.entries(nextByKey || {})) {
    const p = prevByKey?.[key];
    if (!p || n?.price == null || p.price == null) continue;
    if (n.price < p.price - 0.009) state.itadPriceDroppedKeys.add(key);
  }
}

export function slimItadSnapshot(byKey) {
  const slim = {};
  for (const [k, v] of Object.entries(byKey || {})) {
    if (v?.price != null) slim[k] = { price: v.price, cut: v.cut || 0 };
  }
  return slim;
}

export function parsePriceLike(v) {
  if (v == null) return null;
  if (typeof v === "number") return v;
  if (/^\s*free\s*$/i.test(String(v))) return 0;
  // Drop grouping commas so ¥9,000 / $1,234.56 compare as 9000 / 1234.56.
  const normalized = String(v).replace(/,(?=\d{3}(?:\D|$))/g, "");
  const m = normalized.match(/-?\d+(?:\.\d+)?/);
  return m ? parseFloat(m[0]) : null;
}

/** Numeric store price for sort/filter — prefers FX-converted price_amount from fetch. */
export function gameComparablePrice(g, displayCcy) {
  const disp = normalizeCurrencyCode(displayCcy || displayCurrency());
  if (g?.price_amount != null) {
    const n = Number(g.price_amount);
    if (Number.isFinite(n)) return n;
  }
  const rowCur = normalizeCurrencyCode(g?.currency);
  if (rowCur && rowCur !== disp) return null;
  return parsePriceLike(g.price);
}

function gameComparableRegularPrice(g, displayCcy) {
  if (g?.price_amount_initial != null) {
    const n = Number(g.price_amount_initial);
    if (Number.isFinite(n)) return n;
  }
  // Mirror gameComparablePrice: never sum a native price_initial that is in a
  // different currency than the display currency (that was the old inaccuracy).
  const disp = normalizeCurrencyCode(displayCcy || displayCurrency());
  const rowCur = normalizeCurrencyCode(g?.currency);
  if (rowCur && rowCur !== disp) return null;
  return parsePriceLike(g.price_initial);
}

const NATIVE_SHOP_LABELS = {
  steam: "Steam",
  gog: "GOG",
  epic: "Epic",
  psn: "PlayStation",
  xbox: "Xbox",
  nintendo: "Nintendo",
  ubisoft: "Ubisoft",
  humble: "Humble",
  manual: "Manual",
  itch: "itch.io",
};

export function nativeShopLabel(g) {
  const store = String(
    g?.store === "wishlist" || g?.wishlist_store || g?.manual
      ? wishlistEntryStore(g)
      : g?.store || "steam",
  ).toLowerCase();
  return NATIVE_SHOP_LABELS[store] || (store ? store.charAt(0).toUpperCase() + store.slice(1) : "Steam");
}

function isWishlistRow(g) {
  return !!(g && (g.store === "wishlist" || g.wishlist_store || g.manual));
}

/** Native store sale on the catalog row. Independent of ITAD. */
export function getNativeDealInfo(g) {
  if (!g) return null;
  const price = gameComparablePrice(g);
  const regular = gameComparableRegularPrice(g);
  const cut = g.price_unverified_since ? 0 : Number(g.discount_percent) || 0;
  const hasPrice = g.price != null && String(g.price).trim() !== "";
  if (price == null && !cut && !hasPrice && g.discount_percent == null) return null;
  return {
    source: "native",
    ...(g.price_unverified_since ? { unverified: true } : {}),
    price,
    regular,
    cut,
    isHistoricalLow: false,
    shop: nativeShopLabel(g),
    url: g.store_url ? affiliateUrl(g.store_url) : null,
    ...originalCurrencyPrice(g, price, displayCurrency()),
  };
}

export function nativeDiscountPercent(g) {
  if (g?.price_unverified_since) return 0;
  return Number(g?.discount_percent) || 0;
}

export function itadDiscountPercent(g) {
  const itad = getItadForGame(g);
  if (!itad || itad.price == null) return 0;
  return Number(itad.cut) || 0;
}

export function isWishlistOnSale(g) {
  if (nativeDiscountPercent(g) > 0 || itadDiscountPercent(g) > 0) return true;
  return visibleCrossStoreOffers(g).some(o =>
    nativeDiscountPercent(o) > 0 || itadDiscountPercent(o) > 0);
}

function cheaperDealPrice(a, b) {
  const left = a != null && Number.isFinite(Number(a)) ? Number(a) : null;
  const right = b != null && Number.isFinite(Number(b)) ? Number(b) : null;
  if (left == null) return right;
  if (right == null) return left;
  return Math.min(left, right);
}

/** Cheapest comparable buy price: native store vs ITAD when both exist. */
export function wishlistFilterPrice(g) {
  if (isWishlistRow(g)) {
    const native = gameComparablePrice(g);
    const itad = getItadForGame(g);
    let cheapest = cheaperDealPrice(native, itad?.price);
    for (const offer of visibleCrossStoreOffers(g)) {
      if (nativeDiscountPercent(offer) > 0) {
        cheapest = cheaperDealPrice(cheapest, gameComparablePrice(offer));
      }
      const otherItad = getItadForGame(offer);
      if (otherItad && Number(otherItad.cut) > 0) {
        cheapest = cheaperDealPrice(cheapest, otherItad.price);
      }
    }
    if (cheapest != null) return cheapest;
  }
  const d = getDealInfo(g);
  if (d && d.price != null) return d.price;
  return gameComparablePrice(g);
}

function itadDealInfo(itad) {
  if (!itad || itad.price == null) return null;
  const isAllTime = !!itad.is_historical_low;
  const isYear = !!itad.is_historical_low_year;
  return {
    source: "itad",
    price: itad.price,
    regular: itad.regular,
    cut: itad.cut || 0,
    isHistoricalLow: isAllTime || isYear,
    isHistoricalLowYear: isYear,
    lowKind: isAllTime ? "all" : isYear ? "year" : null,
    historyLowAll: itad.history_low_all ?? null,
    historyLowYear: itad.history_low_year ?? null,
    shop: itad.shop,
    url: itad.url,
    ...(itad.currency ? { currency: itad.currency } : {}),
  };
}

function withItadLows(native, itad) {
  return {
    ...native,
    source: "native",
    ...qualifiedHistoricalLows(native, itad, displayCurrency()),
    historyLowAll: itad?.historyLowAll ?? null,
    historyLowYear: itad?.historyLowYear ?? null,
  };
}

// Sale resolver: lowest comparable price among active native and ITAD sales.
// Manual wishlist entries can supply price/discount.
export function getDealInfo(g) {
  const itad = itadDealInfo(getItadForGame(g));
  const native = getNativeDealInfo(g);
  const candidates = [itad, nativeSaleUsable(native) ? native : null];
  for (const offer of visibleCrossStoreOffers(g)) {
    const other = getNativeDealInfo(offer);
    if (nativeSaleUsable(other) && other.cut > 0) {
      other.crossStoreOffer = offer;
      candidates.push(other);
    }
    const otherItad = itadDealInfo(getItadForGame(offer));
    if (otherItad && otherItad.cut > 0) {
      otherItad.crossStoreItad = getItadForGame(offer);
      candidates.push(otherItad);
    }
  }
  const best = selectBestDeal(candidates, displayCurrency());
  if (!best) return null;
  if (best.source === "itad") return best;
  const history = itad || candidates.find(d => d?.source === "itad") || null;
  return withItadLows(best, history);
}

const DEAL_SHOP_SHORT = {
  "steam": "Steam",
  "gog": "GOG",
  "humble store": "Humble",
  "humble": "Humble",
  "fanatical": "Fanatical",
  "greenmangaming": "GMG",
  "green man gaming": "GMG",
  "indiegala": "IndieGala",
  "indie gala": "IndieGala",
  "microsoft store": "Microsoft",
  "epic games store": "Epic",
  "epic": "Epic",
  "ubisoft store": "Ubisoft",
  "ubisoft connect": "Ubisoft",
  "ea app": "EA",
  "origin": "Origin",
  "gamersgate": "GamersGate",
  "gamesplanet": "GamesPlanet",
  "battle.net": "Battle.net",
  "nintendo eshop": "Nintendo",
  "playstation store": "PSN",
  "wingamestore": "WGS",
  "dlgamer": "DLGamer",
};

export function dealShopShort(shop) {
  if (!shop) return "";
  const k = String(shop).trim().toLowerCase();
  if (DEAL_SHOP_SHORT[k]) return DEAL_SHOP_SHORT[k];
  return shop.length > 10 ? shop.slice(0, 10) + "…" : shop;
}

export function shopSlug(shop) {
  const short = dealShopShort(shop);
  return String(short || shop || "").trim().toLowerCase().replace(/[^a-z0-9]+/g, "");
}

/** Fields that affect displayed deal prices and badges on dashboard and picks. */
export function dealRenderSignature(g) {
  const d = getDealInfo(g);
  return JSON.stringify([
    d?.price ?? null,
    d?.currency || displayCurrency(),
    displayCurrency(),
    d?.regular ?? null,
    d?.originalPrice ?? null,
    d?.originalRegular ?? null,
    d?.originalCurrency ?? null,
    d?.cut ?? null,
    effectiveDiscountPercent(g),
    d?.shop ?? "",
    d?.source ?? "",
    d?.url ?? null,
    !!d?.isHistoricalLow,
    !!d?.isHistoricalLowYear,
    d?.lowKind ?? null,
    d?.historyLowAll ?? null,
    d?.historyLowYear ?? null,
    itadPriceDropped(g),
    !!isOwnedByTitle(g.name),
    wishlistEntryStore(g),
    state.wishlistCrossStoreOwnedStores?.get(gameKey(g)) || [],
    !!g.manual,
    isEarlyAccess(g),
    g.steam_review_percent ?? null,
    g.metacritic_score ?? null,
    state.prefs?.mcScoreFallback !== false,
    d ? computeWishlistWoba(g, d, d.cut || 0) : null,
  ]);
}

export function effectiveDiscountPercent(g) {
  return Math.max(nativeDiscountPercent(g), itadDiscountPercent(g), getDealInfo(g)?.cut || 0);
}

export function effectiveSortPrice(g) {
  return wishlistFilterPrice(g);
}

export function dealScore(g) {
  const d = getDealInfo(g);
  if (!d) return -Infinity;
  const woba = computeWishlistWoba(g, d);
  if (woba == null) return -Infinity;
  const ownedPenalty = isOwnedByTitle(g.name) ? 1000 : 0;
  return woba - ownedPenalty;
}

export function passesDealFilters(g) {
  if (state.prefs.dealHideOwned && isOwnedByTitle(g.name)) return false;
  if (state.prefs.dealStealsOnly && !isStealDeal(g)) return false;
  const d = getDealInfo(g);
  const onSale = state.prefs.dealOnSaleOnly;
  const lowOnly = state.prefs.dealHistoricalLowOnly;
  const minCut = +(state.prefs.dealMinDiscount || 0);
  const maxPrice = +(state.prefs.dealMaxPrice ?? 100);
  const cut = effectiveDiscountPercent(g);
  if (onSale && cut <= 0) return false;
  if (lowOnly && !(d && d.isHistoricalLow)) return false;
  if (minCut > 0 && cut < minCut) return false;
  if (maxPrice < 100) {
    const price = wishlistFilterPrice(g);
    if (price == null) {
      // Manual wishlist with a discount but no price still passes max-price filter.
      if (g.manual && cut > 0) return true;
      return false;
    }
    if (price > maxPrice) return false;
  }
  return true;
}

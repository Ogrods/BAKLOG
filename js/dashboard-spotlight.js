// Rotating dashboard spotlight (hero card with auto-fade).
// Extracted from dashboard.js as part of the dashboard module split.

import { state } from "./state.js";
import { escapeAttr, escapeHtml } from "./dom-util.js";
import { renderMetaParts } from "./spotlight-meta.js";
import {
  gameKey,
  hltbMain,
  ratingValue,
  shownRatingValue,
  scoreInfoFor,
  steamRatingValue,
  reviewScoreLabel,
  steamAppIdFromGame,
  spotlightArtCandidates,
  hasEnoughReviews,
  combinedPlaytime,
  parseReleaseForSort,
  parseLastPlayedMs,
  normalizeGame,
} from "./game-core.js";
import { storeLogoHtml, storeDisplayName } from "./store-logos.js";
import { getPersonal, wishlistGamesBase } from "./personal-storage.js";
import { spotlightRecentKeysStorageKey } from "./profiles.js";
import { getDealInfo, formatDealPrice, cutBucketClass, isWishlistOnSale, effectiveDiscountPercent } from "./deals.js";
import { isWishlistDealSurfacesAvailable } from "./itad-deal-gate.js";
import {
  isBarrel,
  isLeveragePick,
  getLibrarySnapshot,
  topWarGame,
  metacriticScore,
} from "./sabermetrics.js";
import { computeSpotlightSuperlatives } from "./creative-metrics.js";
import * as MetricTips from "./metric-tips.js";
import { familyForEyebrow, spreadByFamily, FAMILY } from "./stat-families.js";
import { registerPausable } from "./visibility.js";
import {
  getAdsForLocation,
  getSpotlightHouseAds,
  sponsorToSpotlightGame,
  spotlightLogoMarkHtml,
  SPOTLIGHT_PREMIUM_SCHEMES,
  sponsorActionAttrs,
} from "./sponsored-deals.js";
import { isDebugEnabled } from "./debug-overlay.js";

// Namespace import avoids link-time failure if metric-tips.js is stale/truncated
// (data maps may load while named function exports are missing).
const eyebrowTip =
  MetricTips.eyebrowTip ??
  ((eyebrow) => {
    if (!eyebrow) return "";
    return MetricTips.EYEBROW_TIPS?.[eyebrow] || "";
  });
const eyebrowVariant =
  MetricTips.eyebrowVariant ??
  ((canonical) => {
    if (!canonical) return "";
    const variants = MetricTips.EYEBROW_VARIANTS?.[canonical];
    return variants?.[0] || canonical;
  });

function releasedWithinMonths(g, months) {
  const t = parseReleaseForSort(g.release_date);
  return t > 0 && Date.now() - t <= months * 30 * 24 * 60 * 60 * 1000;
}

function releasedBeforeYears(g, years) {
  const t = parseReleaseForSort(g.release_date);
  return t > 0 && Date.now() - t >= years * 365 * 24 * 60 * 60 * 1000;
}

/** ProtonDB tier indicating the game runs great on Steam Deck / Linux. */
function isDeckReady(g) {
  const t = String(g.protondb_tier || "").toLowerCase();
  return t === "platinum" || t === "gold" || t === "native";
}

function isOnSale(g) {
  const d = getDealInfo(g);
  return isWishlistOnSale(g) || !!(d && d.isHistoricalLow);
}

export const SPOTLIGHT_INTERVAL_MS = 9000;
/** Veil fade-out (current slide → theme bg). */
export const SPOTLIGHT_FADE_OUT_MS = 320;
/** Veil fade-in (theme bg → next slide). */
export const SPOTLIGHT_FADE_IN_MS = 480;
/** Cap waiting for next-slide art decode under the veil. */
export const SPOTLIGHT_DECODE_WAIT_MS = 1200;
/** Compat alias used by rotation-phase tests; equals fade-out duration. */
export const SPOTLIGHT_FADE_MS = SPOTLIGHT_FADE_OUT_MS;
const RECENT_SPOTLIGHT_CAP = 5;
const RECENT_QUOTA = 5;

// No-repeat window: once a game is shown it shouldn't surface again for roughly
// this many rotations. The pool is reshuffled on every dashboard rebuild, so
// without this guard a just-seen title could reappear a slide or two later.
// Capped to pool.length - 1 at lookup time so small libraries can't deadlock.
export const SPOTLIGHT_NO_REPEAT_WINDOW = 25;

/** Minimum game slides between permanent Pro house spotlight creatives. */
export const SPOTLIGHT_HOUSE_AD_INTERVAL = 17;

/** Fraction of art-eligible library rows that can enter the rotating pool. */
export const SPOTLIGHT_POOL_FRACTION = 0.5;
/** Max share of the pool that RATING-family eyebrows may occupy. */
export const RATING_FAMILY_CAP = 0.45;
/** Bounded random jitter (+/-) applied to spotlight scores before pool selection. */
export const SPOTLIGHT_SCORE_JITTER = 5;

let _scoreJitterAmount = SPOTLIGHT_SCORE_JITTER;

/** Test seam: override score jitter amplitude (0 disables jitter). */
export function setScoreJitterForTest(amount) {
  _scoreJitterAmount = amount;
}

function loadSpotlightRecentKeys() {
  if (typeof localStorage === "undefined") return [];
  try {
    const raw = localStorage.getItem(spotlightRecentKeysStorageKey());
    const arr = raw ? JSON.parse(raw) : [];
    return Array.isArray(arr)
      ? arr.filter((k) => typeof k === "string" && k)
      : [];
  } catch {
    return [];
  }
}

function writeSpotlightRecentKeys(keys) {
  if (typeof localStorage === "undefined") return;
  try {
    localStorage.setItem(spotlightRecentKeysStorageKey(), JSON.stringify(keys));
  } catch {
    /* ignore storage failures */
  }
}

function applyScoreJitter(tagged) {
  if (!_scoreJitterAmount) return;
  for (const t of tagged) {
    const delta = (Math.random() * 2 - 1) * _scoreJitterAmount;
    t.reason = { ...t.reason, score: t.reason.score + delta };
  }
}

/** Dedupe tagged rows by game key (highest score wins). */
function dedupeTaggedByGame(tagged) {
  const byKey = new Map();
  for (const t of tagged) {
    const k = gameKey(t.g);
    const prev = byKey.get(k);
    if (!prev || t.reason.score > prev.reason.score) byKey.set(k, t);
  }
  return [...byKey.values()].sort((a, b) => b.reason.score - a.reason.score);
}

/**
 * Fill the spotlight pool with round-robin pulls across stat families so one
 * family (usually RATING) cannot dominate membership.
 */
function pickFamilyBalancedPool(tagged, target, ratingCapFraction) {
  const all = dedupeTaggedByGame(tagged);
  if (!all.length) return [];

  const buckets = new Map();
  const familyOrder = [];
  for (const item of all) {
    const fam = familyForEyebrow(item.reason.eyebrow);
    if (!buckets.has(fam)) {
      buckets.set(fam, []);
      familyOrder.push(fam);
    }
    buckets.get(fam).push(item);
  }

  const ratingMax = Math.max(1, Math.round(target * ratingCapFraction));
  const familyCounts = new Map();
  const pickedKeys = new Set();
  const out = [];
  let famIdx = 0;
  let stagnant = 0;
  const maxStagnant = Math.max(1, familyOrder.length * 2 + 1);

  while (out.length < target && stagnant < maxStagnant) {
    if (!familyOrder.length) break;
    const fam = familyOrder[famIdx % familyOrder.length];
    famIdx++;
    const bucket = buckets.get(fam);
    if (!bucket?.length) {
      stagnant++;
      continue;
    }
    if (fam === FAMILY.RATING && (familyCounts.get(fam) || 0) >= ratingMax) {
      stagnant++;
      continue;
    }
    let picked = false;
    while (bucket.length && !picked) {
      const cand = bucket.shift();
      const k = gameKey(cand.g);
      if (pickedKeys.has(k)) continue;
      pickedKeys.add(k);
      familyCounts.set(fam, (familyCounts.get(fam) || 0) + 1);
      out.push(cand);
      picked = true;
      stagnant = 0;
    }
    if (!picked) stagnant++;
  }

  if (out.length < target) {
    for (const item of all) {
      if (out.length >= target) break;
      const k = gameKey(item.g);
      if (pickedKeys.has(k)) continue;
      const fam = familyForEyebrow(item.reason.eyebrow);
      if (fam === FAMILY.RATING && (familyCounts.get(fam) || 0) >= ratingMax)
        continue;
      pickedKeys.add(k);
      familyCounts.set(fam, (familyCounts.get(fam) || 0) + 1);
      out.push(item);
    }
  }

  return out;
}

/** Tagged candidates not already in the selected pool, highest score first. */
function taggedExtras(tagged, top) {
  const inTop = new Set(top.map((t) => gameKey(t.g)));
  return dedupeTaggedByGame(tagged).filter((t) => !inTop.has(gameKey(t.g)));
}

// Rare "stinker" easter egg: occasionally the spotlight surfaces the
// lowest-rated game in your catalog with a tongue-in-cheek eyebrow. Same rarity
// as the rare boot-loading tip (RARE_CHANCE in js/tips.js).
const STINKER_EYEBROW = "Rare stinker";

/** Saber superlatives never replace these curated spotlight categories. */
const SABER_PROTECTED_EYEBROWS = new Set([
  "Recently added",
  "Replay",
  "On sale now",
  STINKER_EYEBROW,
  "Co-op campaign",
  "Couch co-op",
  "Almost mastered",
  "Pick back up",
  "Return to",
  "Up next",
  "Clutch deal",
  "Barrel",
  "New release",
  "Long haul",
  "Weekend-sized",
  "Quick win",
  "Top-rated quick pick",
  "Random pick",
  "Cat game",
]);

let _stinkerChance = 0.02;

/** Test seam: override the stinker easter-egg probability (0 disables it). */
export function setStinkerChanceForTest(chance) {
  _stinkerChance = chance;
}

// "Random pick" / "Dealer's choice" — a wildcard library title pulled uniformly
// at random. Rolls once per pool build and surfaces only occasionally (low
// chance), so it stays a treat rather than a fixture. Only fires for
// non-trivial libraries so single-game/tiny pools stay predictable.
const MIN_LIBRARY_FOR_RANDOM_PICK = 8;
let _randomPickChance = 0.08;

/** Test seam: override the random-pick probability (0 disables, 1 forces it). */
export function setRandomPickChanceForTest(chance) {
  _randomPickChance = chance;
}

const CAT_GAME_EYEBROW = "Cat game";
let _catGameChance = 0.04;

/** Test seam: override the cat-game probability (0 disables, 1 forces it). */
export function setCatGameChanceForTest(chance) {
  _catGameChance = chance;
}

const CAT_TITLE_RE = /\bcats?\b/i;

/** One library title whose name contains "cat"/"cats" as a whole word. */
function pickCatGame(eligible, excludeKeys) {
  const cats = eligible.filter((g) => {
    const status = getPersonal(g).status || "backlog";
    if (status === "skip" || status === "live") return false;
    if (excludeKeys.has(gameKey(g))) return false;
    return CAT_TITLE_RE.test(g.name || "");
  });
  if (!cats.length) return null;
  return cats[Math.floor(Math.random() * cats.length)];
}

/** One uniformly-random library title, skipping skip/live and any excluded keys. */
function pickRandomLibraryGame(eligible, excludeKeys) {
  const candidates = eligible.filter((g) => {
    const status = getPersonal(g).status || "backlog";
    if (status === "skip" || status === "live") return false;
    return !excludeKeys.has(gameKey(g));
  });
  if (!candidates.length) return null;
  return candidates[Math.floor(Math.random() * candidates.length)];
}

/** Lowest-rated catalog game with a real rating and art (for the stinker egg). */
function pickStinkerGame(eligible) {
  let worst = null;
  let worstRating = Infinity;
  for (const g of eligible) {
    if (!hasEnoughReviews(g)) continue;
    const r = shownRatingValue(g);
    if (r <= 0) continue;
    if (r < worstRating) {
      worstRating = r;
      worst = g;
    }
  }
  return worst;
}

let _spotlightTimer = null;
let _rotationWanted = false;
let _spotlightIndex = 0;
let _spotlightPool = [];
let _spotlightCurrentKey = null;
let _spotlightPaused = false;
let _spotlightPausedByUser = false;
/** In-flight veil transition: latest-wins retarget via .pendingNext. */
let _spotlightTransition = null;
/** URL → Promise for Image.decode preload cache. */
const _spotlightDecodeCache = new Map();
// Keys of recently-shown slides, oldest first. Persists across pool rebuilds and
// page reloads (profile-scoped localStorage). Self-capped in recordSpotlightShown.
let _spotlightRecentKeys = loadSpotlightRecentKeys();

/** Effective no-repeat window, never larger than pool.length - 1 (avoids deadlock). */
function spotlightNoRepeatWindow() {
  return Math.min(
    SPOTLIGHT_NO_REPEAT_WINDOW,
    Math.max(0, _spotlightPool.length - 1),
  );
}

function isSpotlightRecentlyShown(key) {
  const window = spotlightNoRepeatWindow();
  if (window <= 0) return false;
  const start = Math.max(0, _spotlightRecentKeys.length - window);
  for (let i = start; i < _spotlightRecentKeys.length; i++) {
    if (_spotlightRecentKeys[i] === key) return true;
  }
  return false;
}

function recordSpotlightShown(key) {
  if (!key) return;
  if (_spotlightRecentKeys[_spotlightRecentKeys.length - 1] === key) return;
  _spotlightRecentKeys.push(key);
  if (_spotlightRecentKeys.length > SPOTLIGHT_NO_REPEAT_WINDOW * 4) {
    _spotlightRecentKeys = _spotlightRecentKeys.slice(
      -SPOTLIGHT_NO_REPEAT_WINDOW * 2,
    );
  }
  writeSpotlightRecentKeys(_spotlightRecentKeys);
}

/** Test seam: inspect / reset the no-repeat history. */
export function getSpotlightRecentKeysForTest() {
  return _spotlightRecentKeys.slice();
}
export function resetSpotlightRecentKeysForTest() {
  _spotlightRecentKeys = [];
  writeSpotlightRecentKeys([]);
}

/**
 * Next auto-rotation index that skips any slide inside the no-repeat window.
 * Walks forward from the current index; if every candidate is still within the
 * window (shouldn't happen given the window cap) it falls back to the next slot.
 */
function nextSpotlightIndex() {
  const len = _spotlightPool.length;
  if (len <= 1) return _spotlightIndex;
  let idx = _spotlightIndex;
  for (let step = 0; step < len; step++) {
    idx = (idx + 1) % len;
    if (!isSpotlightRecentlyShown(gameKey(_spotlightPool[idx]))) return idx;
  }
  return (_spotlightIndex + 1) % len;
}

export function getSpotlightPaused() {
  return _spotlightPaused;
}

export function setSpotlightPausedForTest(paused) {
  _spotlightPaused = paused;
  _spotlightPausedByUser = true;
}

export function isSpotlightRotationActive() {
  return _spotlightTimer != null;
}

export function getSpotlightPool() {
  return _spotlightPool;
}
export function getSpotlightCurrentKey() {
  return _spotlightCurrentKey;
}
export function setSpotlightCurrentKey(key) {
  _spotlightCurrentKey = key;
}

function prefersReducedMotion() {
  return (
    window.matchMedia?.("(prefers-reduced-motion: reduce)")?.matches ?? false
  );
}

function spotlightVeil(el) {
  return el?.querySelector?.(".dash-spotlight-veil") || null;
}

function setVeilOpacity(veil, opacity) {
  if (!veil) return;
  veil.style.opacity = String(opacity);
}

function cancelSpotlightVeilAnimation(el) {
  const t = _spotlightTransition;
  if (!t) return;
  // Mark aborted before cancel so the async run loop sees it when finished settles.
  if (t.abort) t.abort.aborted = true;
  _spotlightTransition = null;
  if (t.timers) {
    for (const id of t.timers) clearTimeout(id);
    t.timers.length = 0;
  }
  try {
    t.animation?.cancel?.();
  } catch {
    /* ignore */
  }
  // Restore identity to the slide still painted in the DOM (dataset.key was
  // retargeted at fade start for mid-fade clicks).
  if (el && t.paintedKey !== undefined) {
    if (t.paintedKey) {
      el.dataset.key = t.paintedKey;
      _spotlightCurrentKey = t.paintedKey;
    } else {
      delete el.dataset.key;
      _spotlightCurrentKey = null;
    }
  }
  const veil = spotlightVeil(el);
  if (veil) {
    setVeilOpacity(veil, 0);
  }
}

function trackTransitionTimer(id) {
  if (_spotlightTransition?.timers && id != null) {
    _spotlightTransition.timers.push(id);
  }
  return id;
}

/**
 * Preload / decode cover art for a slide. Logo slides resolve immediately.
 * Cached by URL so rotation can warm the slide after next.
 */
export function preloadSpotlightArt(g) {
  if (!g || g._spotlightArtMode === "logo") return Promise.resolve();
  const url = spotlightArtCandidates(g)[0];
  if (!url) return Promise.resolve();
  const cached = _spotlightDecodeCache.get(url);
  if (cached) return cached;
  const promise = new Promise((resolve) => {
    try {
      const img = new Image();
      img.decoding = "async";
      img.onload = () => {
        const done = () => resolve();
        if (typeof img.decode === "function") {
          img.decode().then(done, done);
        } else {
          done();
        }
      };
      img.onerror = () => resolve();
      img.src = url;
      if (img.complete) {
        if (typeof img.decode === "function") {
          img.decode().then(resolve, resolve);
        } else {
          resolve();
        }
      }
    } catch {
      resolve();
    }
  });
  _spotlightDecodeCache.set(url, promise);
  // Bound cache growth (URLs are profile cover CDN paths).
  if (_spotlightDecodeCache.size > 40) {
    const first = _spotlightDecodeCache.keys().next().value;
    _spotlightDecodeCache.delete(first);
  }
  return promise;
}

function animateVeil(veil, toOpacity, durationMs, signal) {
  if (!veil) return Promise.resolve();
  if (signal?.aborted) return Promise.resolve();
  const from =
    Number.parseFloat(globalThis.getComputedStyle?.(veil)?.opacity) ||
    Number.parseFloat(veil.style.opacity) ||
    0;
  if (
    prefersReducedMotion() ||
    typeof veil.animate !== "function" ||
    durationMs <= 0
  ) {
    setVeilOpacity(veil, toOpacity);
    return Promise.resolve();
  }
  try {
    const anim = veil.animate(
      [{ opacity: from }, { opacity: toOpacity }],
      {
        duration: durationMs,
        easing: toOpacity > from ? "ease-in" : "ease-out",
        fill: "forwards",
      },
    );
    if (_spotlightTransition) {
      _spotlightTransition.animation = anim;
    }
    // Race a timer so fake-timer / incomplete WAAPI timelines still advance.
    // Browsers resolve finished first; tests advance durationMs to complete.
    return Promise.race([
      anim.finished.then(
        () => "anim",
        () => "anim",
      ),
      new Promise((resolve) => {
        trackTransitionTimer(setTimeout(() => resolve("timer"), durationMs));
      }),
    ]).then(() => {
      if (signal?.aborted) return;
      setVeilOpacity(veil, toOpacity);
      try {
        anim.cancel();
      } catch {
        /* ignore */
      }
    });
  } catch {
    if (!signal?.aborted) setVeilOpacity(veil, toOpacity);
    return Promise.resolve();
  }
}

function preloadSlideAfter(next) {
  const len = _spotlightPool.length;
  if (len <= 1 || !next) return;
  const key = gameKey(next);
  let idx = _spotlightPool.findIndex((g) => gameKey(g) === key);
  if (idx < 0) idx = _spotlightIndex;
  const after = _spotlightPool[(idx + 1) % len];
  if (after) void preloadSpotlightArt(after);
}

/**
 * Fade to theme bg, swap slide under the veil, fade back.
 * Latest click wins: a second call while running retargets pendingNext.
 *
 * Sequencing is timer-driven so Vitest fake timers (and a stalled WAAPI
 * timeline in happy-dom) still advance. WAAPI runs in parallel for the visual
 * fade when the browser supports it.
 */
export function transitionSpotlight(el, next) {
  if (!el || !next) return;
  const incomingKey = gameKey(next);
  // Capture the painted slide before retargeting identity for mid-fade clicks.
  const paintedBefore =
    el.dataset.key || _spotlightCurrentKey || "";

  // Point dataset.key at the incoming slide immediately so a mid-fade click
  // does not drill the previous game still painted in the DOM.
  el.dataset.key = incomingKey;
  _spotlightCurrentKey = incomingKey;

  if (_spotlightTransition) {
    _spotlightTransition.pendingNext = next;
    void preloadSpotlightArt(next);
    return;
  }

  const abort = { aborted: false };
  const state = {
    pendingNext: next,
    animation: null,
    abort,
    timers: [],
    paintedKey: paintedBefore,
  };
  _spotlightTransition = state;
  void preloadSpotlightArt(next);

  const finishTransition = () => {
    if (_spotlightTransition === state) _spotlightTransition = null;
  };

  const runDip = (target) => {
    if (abort.aborted || !target) {
      finishTransition();
      return;
    }

    if (prefersReducedMotion()) {
      applySpotlightSlide(el, target);
      state.paintedKey = gameKey(target);
      preloadSlideAfter(target);
      if (state.pendingNext) {
        const again = state.pendingNext;
        state.pendingNext = null;
        runDip(again);
      } else {
        finishTransition();
      }
      return;
    }

    const veil = spotlightVeil(el);
    // Kick WAAPI for the visual; completion is the timeout below.
    void animateVeil(veil, 1, SPOTLIGHT_FADE_OUT_MS, abort);

    trackTransitionTimer(
      setTimeout(() => {
        if (abort.aborted) {
          finishTransition();
          return;
        }
        // Prefer the latest retarget that arrived during fade-out.
        const swapTarget = state.pendingNext || target;
        state.pendingNext = null;
        const swapKey = gameKey(swapTarget);
        el.dataset.key = swapKey;
        _spotlightCurrentKey = swapKey;

        // Swap under full cover in this timer turn (fake-timer friendly).
        // Art was preloaded when the transition started; primeSpotlightArt
        // inside apply picks up the warm decode. Cap is kept as a soft wait
        // only when the caller wants to block on preloadSpotlightArt.
        void Promise.race([
          preloadSpotlightArt(swapTarget),
          new Promise((r) =>
            trackTransitionTimer(setTimeout(r, SPOTLIGHT_DECODE_WAIT_MS)),
          ),
        ]);

        applySpotlightSlide(el, swapTarget);
        // Markup now matches swapTarget; cancel must restore this key.
        state.paintedKey = swapKey;
        const veilAfter = spotlightVeil(el);
        setVeilOpacity(veilAfter, 1);
        void animateVeil(veilAfter, 0, SPOTLIGHT_FADE_IN_MS, abort);

        trackTransitionTimer(
          setTimeout(() => {
            if (abort.aborted) {
              finishTransition();
              return;
            }
            setVeilOpacity(spotlightVeil(el), 0);
            preloadSlideAfter(swapTarget);
            if (state.pendingNext) {
              const again = state.pendingNext;
              state.pendingNext = null;
              runDip(again);
            } else {
              finishTransition();
            }
          }, SPOTLIGHT_FADE_IN_MS),
        );
      }, SPOTLIGHT_FADE_OUT_MS),
    );
  };

  const first = state.pendingNext;
  state.pendingNext = null;
  runDip(first);
}

export function stopSpotlightRotation() {
  if (_spotlightTimer) clearInterval(_spotlightTimer);
  const el = document.getElementById("dashboardSpotlight");
  cancelSpotlightVeilAnimation(el);
  _spotlightTimer = null;
  // Intentionally NOT clearing _spotlightIndex / _spotlightCurrentKey / _spotlightPool —
  // see stopDashboardRotations / renderDashboardMega for the "preserve across revisits" rule.
}

function poolKeysEqual(a, b) {
  if (!a || !b || a.length !== b.length) return false;
  for (let i = 0; i < a.length; i++) {
    if (gameKey(a[i]) !== gameKey(b[i])) return false;
  }
  return true;
}

export function computeRecentSpotlightKeys(games) {
  if (!state.prefs.librarySeenSeeded) return new Set();
  const seen = state.libraryFirstSeenByKey || {};
  const keys = games
    .map((g) => ({ key: gameKey(g), at: seen[gameKey(g)] ?? 0 }))
    .filter((e) => e.at > 0)
    .sort((a, b) => b.at - a.at)
    .slice(0, RECENT_SPOTLIGHT_CAP)
    .map((e) => e.key);
  return new Set(keys);
}

function compareRecentAdditionEntries(a, b) {
  // Newest first. Within a batch (same first-seen timestamp, e.g. a bulk
  // fetch import) rank by rating, then fall back to alphabetical so ties
  // are deterministic even when neither game has a rating yet.
  if (b.at !== a.at) return b.at - a.at;
  const ra = ratingValue(a.g);
  const rb = ratingValue(b.g);
  if (rb !== ra) return rb - ra;
  return (a.g.name || "").localeCompare(b.g.name || "");
}

function parseAddedAtMs(g) {
  const raw = g.added_at;
  if (!raw) return 0;
  const ms = Date.parse(raw);
  return Number.isFinite(ms) ? ms : 0;
}

/** Sort key for backfill rows (baseline games without first-seen > 0). */
function backfillSortKey(g) {
  const added = parseAddedAtMs(g);
  if (added > 0) return { tier: 1, ms: added };
  const played = parseLastPlayedMs(g);
  if (played > 0) return { tier: 2, ms: played };
  const release = parseReleaseForSort(g.release_date);
  if (release > 0) return { tier: 3, ms: release };
  return { tier: 4, ms: 0 };
}

function compareBackfillEntries(a, b) {
  const ka = backfillSortKey(a.g);
  const kb = backfillSortKey(b.g);
  if (ka.tier !== kb.tier) return ka.tier - kb.tier;
  if (kb.ms !== ka.ms) return kb.ms - ka.ms;
  return (a.g.name || "").localeCompare(b.g.name || "");
}

function displayAddedAtForRecent(g, firstSeen) {
  if (firstSeen > 0) return firstSeen;
  const added = parseAddedAtMs(g);
  if (added > 0) return added;
  // Fall back to the catalog-side acquired_at timestamp (populated by some
  // store fetchers from their purchase/activation date), so games still
  // surface in recents even when the library-first-seen stamp was missed.
  if (g.acquired_at) {
    const acq = Date.parse(g.acquired_at);
    if (Number.isFinite(acq)) return acq;
  }
  return null;
}

/** Top N library games for the dashboard recents card.
 *  Genuinely-tracked additions (first-seen > 0) lead; remaining slots backfill
 *  from the rest of the library by added_at -> last_played -> release year.
 *  _addedAt is set only for true add dates (first-seen or added_at). */
export function computeRecentAdditions(games, cap = 10) {
  if (!games.length) return [];
  const seen = state.libraryFirstSeenByKey || {};
  const picked = new Set();
  const out = [];
  const debugEntries = isDebugEnabled() ? [] : null;

  // itch has its own tab and often imports large free/bundle libraries in one
  // batch, which would otherwise flood this card and bury additions from the
  // main stores. Demote itch rows below non-itch ones (newest-first within each
  // group) so the primary-store recents stay visible.
  const isItchEntry = (e) => gameKey(e.g).startsWith("itch:");
  const tracked = games
    .map((g) => ({ g, at: seen[gameKey(g)] ?? 0 }))
    .filter((e) => e.at > 0)
    .sort((a, b) => {
      const ia = isItchEntry(a) ? 1 : 0;
      const ib = isItchEntry(b) ? 1 : 0;
      if (ia !== ib) return ia - ib;
      return compareRecentAdditionEntries(a, b);
    });

  for (const e of tracked) {
    if (out.length >= cap) break;
    const key = gameKey(e.g);
    if (picked.has(key)) continue;
    picked.add(key);
    out.push({ ...e.g, _addedAt: e.at });
    debugEntries?.push({ name: e.g.name, _addedAt: e.at, source: "tracked" });
  }

  if (out.length < cap) {
    const backfill = games
      .filter((g) => !picked.has(gameKey(g)))
      .map((g) => ({ g }))
      .sort(compareBackfillEntries);
    for (const e of backfill) {
      if (out.length >= cap) break;
      const key = gameKey(e.g);
      picked.add(key);
      const addedAt = displayAddedAtForRecent(e.g, 0);
      out.push({ ...e.g, _addedAt: addedAt });
      debugEntries?.push({
        name: e.g.name,
        _addedAt: addedAt,
        source: "backfill",
      });
    }
  }

  if (debugEntries) {
    const trackedInCard = debugEntries.filter(
      (e) => e.source === "tracked",
    ).length;
    const backfillInCard = debugEntries.length - trackedInCard;
    console.debug("[baklog-recents] computeRecentAdditions", {
      inputCount: games.length,
      cap,
      trackedPool: tracked.length,
      trackedInCard,
      backfillInCard,
      entries: debugEntries,
    });
  }

  return out;
}

export function gameSpotlightReason(g, recentKeys) {
  const rating = ratingValue(g);
  const shown = shownRatingValue(g);
  const hltb = hltbMain(g);
  const personal = getPersonal(g);
  const enough = hasEnoughReviews(g);
  const playtime = combinedPlaytime(g);
  const status = personal.status || "backlog";
  if (status === "skip" || status === "live") return null;

  if (recentKeys?.has(gameKey(g))) {
    return { eyebrow: "Recently added", score: 96, isRecent: true };
  }

  if (status === "finished") {
    // "Replay" — capped to ~6% of pool in pickSpotlightGames so finished games
    // appear less often than the other categories. Only worth-revisiting
    // titles (well-reviewed, enough sample) qualify.
    if (shown >= 82 && enough) {
      return { eyebrow: "Replay", score: rating - 25, isReplay: true };
    }
    return null;
  }
  if (!["backlog", "next", "playing", "unfinished"].includes(status))
    return null;

  const trophy = g.trophy_progress;
  if ((status === "playing" || status === "unfinished") && trophy != null) {
    if (trophy >= 80 && trophy < 100) {
      return { eyebrow: "Almost mastered", score: rating + 8 };
    }
    if (trophy >= 20 && trophy < 80) {
      return { eyebrow: "Pick back up", score: rating + 3 };
    }
  }

  if (
    (status === "playing" || status === "unfinished") &&
    playtime >= 30 &&
    shown >= 70 &&
    enough
  ) {
    return { eyebrow: "Return to", score: rating + 6 };
  }
  if (status === "next" && shown >= 70 && enough) {
    return { eyebrow: "Up next", score: rating + 10 };
  }
  if (isWishlistDealSurfacesAvailable() && isLeveragePick(g)) {
    return { eyebrow: "Clutch deal", score: rating + 12, isLeverage: true };
  }
  // "Supposedly perfect" — a flawless 100% score on a thin sample (<50 reviews),
  // so the perfection deserves a grain of salt. Checked before Barrel/Quick win
  // so a suspicious perfect score isn't masked by a routine elite-short tag.
  const reviewCount = g.steam_review_count || 0;
  if (
    scoreInfoFor(g).source === "steam" &&
    steamRatingValue(g) >= 100 &&
    reviewCount < 50
  ) {
    return { eyebrow: "Supposedly perfect", score: rating - 2 };
  }
  if (isBarrel(g)) {
    return { eyebrow: "Barrel", score: rating + 6, isBarrel: true };
  }
  // "On sale now" is intentionally NOT tagged for library games — a discount on
  // something you already own isn't actionable. The category is sourced from the
  // wishlist instead (see wishlist on-sale injection in pickSpotlightGames).
  if (releasedWithinMonths(g, 12) && shown >= 70) {
    return { eyebrow: "New release", score: rating + 7 };
  }
  if (g.coop_online && shown >= 72 && enough) {
    return { eyebrow: "Co-op campaign", score: rating + 5 };
  }
  if (g.coop_local && shown >= 70) {
    return { eyebrow: "Couch co-op", score: rating + 4 };
  }
  const mc = metacriticScore(g);
  if (mc != null && mc >= 88 && shown >= 75) {
    return { eyebrow: "Critic darling", score: rating + 6 };
  }
  if (isDeckReady(g) && shown >= 75 && enough) {
    return { eyebrow: "Deck ready", score: rating + 2 };
  }
  if (releasedBeforeYears(g, 12) && shown >= 78 && enough) {
    return { eyebrow: "Aged classic", score: rating - 1 };
  }
  if (hltb && hltb >= 40 && shown >= 80 && enough) {
    return { eyebrow: "Long haul", score: rating + 1 };
  }
  if (shown >= 88 && enough && hltb && hltb <= 8) {
    return { eyebrow: "Top-rated quick pick", score: rating + 8 };
  }
  if (shown >= 90 && enough) {
    return { eyebrow: "Critically acclaimed", score: rating + 4 };
  }
  if (shown >= 78 && hltb && hltb <= 5) {
    return { eyebrow: "Quick win", score: rating + 2 };
  }
  if (shown >= 82 && enough) {
    return { eyebrow: "Highly rated", score: rating };
  }
  if (shown >= 80 && !enough) {
    return { eyebrow: "Hidden gem", score: rating - 3 };
  }
  if (shown >= 75 && enough) {
    return { eyebrow: "Solid pick", score: rating - 5 };
  }
  if (hltb && hltb >= 8 && hltb <= 15 && shown >= 72) {
    return { eyebrow: "Weekend-sized", score: rating - 4 };
  }
  if (hltb && hltb <= 4 && shown > 0) {
    return { eyebrow: "Fast finish", score: rating - 6 };
  }
  if (shown >= 70) {
    return { eyebrow: "Worth a look", score: rating - 10 };
  }
  // Discovery fallbacks for backlog titles that earned no rating-driven category
  // above. Ordered most-specific first so a blank-slate game reads as one rather
  // than picking up a partial label.
  const noRating = shown <= 0;
  const noHltb = !hltb;
  const neverPlayed = playtime <= 0;
  if (noRating && noHltb && neverPlayed) {
    return { eyebrow: "Total mystery", score: 42 };
  }
  if (noRating) {
    return { eyebrow: "Unreviewed", score: 40 };
  }
  if (neverPlayed) {
    return { eyebrow: "Unplayed", score: 38 };
  }
  return null;
}

export function pickSpotlightGames(games, snapIn) {
  const recentKeys = computeRecentSpotlightKeys(games);
  const failed =
    (typeof window !== "undefined" && window.__dashFailedCovers) || new Set();
  const hasArt = (g) => {
    if (failed.has(gameKey(g))) return false;
    if (g.header_image || g.library_image) return true;
    return steamAppIdFromGame(g) != null;
  };
  const eligible = games.filter(hasArt);
  const target = Math.max(
    60,
    Math.round(eligible.length * SPOTLIGHT_POOL_FRACTION),
  );

  const tagged = [];
  for (const g of eligible) {
    const reason = gameSpotlightReason(g, recentKeys);
    if (reason) tagged.push({ g, reason });
  }

  // "On sale now" is sourced exclusively from the wishlist: surface discounts on
  // games you want but don't own yet. Same visible-wishlist universe as the
  // deal radar (cross-store-hidden + user-hidden excluded).
  const wishlistOnSale = isWishlistDealSurfacesAvailable()
    ? wishlistGamesBase()
        .filter(hasArt)
        .filter((g) => isOnSale(g) && hasEnoughReviews(g) && shownRatingValue(g) >= 70)
        .map((g) => {
          const deal = getDealInfo(g);
          const cut = effectiveDiscountPercent(g);
          const ratingLabel = reviewScoreLabel(g);
          const metaParts = [`<strong>${escapeHtml(ratingLabel)}</strong> review`];
          if (cut > 0) {
            metaParts.push(
              `<strong class="dash-spotlight-cut ${cutBucketClass(cut)}">-${cut}%</strong> off`,
            );
          }
          const dealPriceLabel = formatDealPrice(deal);
          if (dealPriceLabel != null) {
            metaParts.push(
              `<strong class="dash-spotlight-price ${cutBucketClass(cut)}">${escapeHtml(dealPriceLabel)}</strong>`,
            );
          }
          return {
            g,
            reason: {
              eyebrow: "On sale now",
              score: ratingValue(g) + 9,
              isWishlistSale: true,
              metaParts,
            },
          };
        })
    : [];
  tagged.push(...wishlistOnSale);

  const snap = snapIn || getLibrarySnapshot(games);
  const saberPicks = computeSpotlightSuperlatives(eligible, snap);
  const mvp = topWarGame(snap);
  if (mvp?.g && hasArt(mvp.g)) {
    const rating = ratingValue(mvp.g);
    const hltb = hltbMain(mvp.g);
    const hltbStr = hltb != null ? `${Math.round(hltb)}h` : "?";
    saberPicks.push({
      key: gameKey(mvp.g),
      eyebrow: "MVP pick",
      score: rating + 11,
      metaParts: [
        `<strong>${mvp.war} WAR</strong>`,
        `<strong>${escapeHtml(reviewScoreLabel(mvp.g))}</strong> review`,
        `<strong>${escapeHtml(hltbStr)}</strong> main`,
      ],
    });
  }

  const saberByKey = new Map();
  for (const pick of saberPicks) {
    const prev = saberByKey.get(pick.key);
    if (!prev || pick.score >= prev.score) saberByKey.set(pick.key, pick);
  }
  for (const pick of saberByKey.values()) {
    const g = eligible.find((x) => gameKey(x) === pick.key);
    if (!g) continue;
    const reason = {
      eyebrow: pick.eyebrow,
      score: pick.score,
      metaParts: pick.metaParts,
      isSaber: true,
    };
    const idx = tagged.findIndex((t) => gameKey(t.g) === pick.key);
    if (idx >= 0) {
      const existing = tagged[idx].reason;
      if (SABER_PROTECTED_EYEBROWS.has(existing.eyebrow)) continue;
      if (pick.score >= existing.score) tagged[idx].reason = reason;
    } else {
      tagged.push({ g, reason });
    }
  }

  applyScoreJitter(tagged);
  const top = pickFamilyBalancedPool(tagged, target, RATING_FAMILY_CAP);

  const recentQuota = Math.min(RECENT_QUOTA, recentKeys.size);
  const recentsInTop = top.filter((t) => t.reason.isRecent).length;
  if (recentsInTop > recentQuota) {
    let toDrop = recentsInTop - recentQuota;
    for (let i = top.length - 1; i >= 0 && toDrop > 0; i--) {
      if (top[i].reason.isRecent) {
        top.splice(i, 1);
        toDrop--;
      }
    }
  } else if (recentsInTop < recentQuota) {
    const extras = taggedExtras(tagged, top).filter((t) => t.reason.isRecent);
    const need = Math.min(recentQuota - recentsInTop, extras.length);
    for (let i = 0; i < need; i++) top.push(extras[i]);
  }

  // Cap "Replay" entries at ~3.5% so finished games appear noticeably less often
  // than the other rotating categories. If the natural sort overshoots, drop
  // the lowest-scoring replays; if it undershoots, pull in additional replay
  // candidates that fell outside the score cutoff so the category still
  // surfaces (minimum of 1) in libraries with lots of high-rated finished
  // games.
  const REPLAY_RATIO = 0.035;
  const replayQuota = Math.max(1, Math.round(top.length * REPLAY_RATIO));
  const replaysInTop = top.filter((t) => t.reason.isReplay).length;
  if (replaysInTop > replayQuota) {
    let toDrop = replaysInTop - replayQuota;
    for (let i = top.length - 1; i >= 0 && toDrop > 0; i--) {
      if (top[i].reason.isReplay) {
        top.splice(i, 1);
        toDrop--;
      }
    }
  } else if (replaysInTop < replayQuota) {
    const extras = taggedExtras(tagged, top).filter((t) => t.reason.isReplay);
    const need = Math.min(replayQuota - replaysInTop, extras.length);
    for (let i = 0; i < need; i++) top.push(extras[i]);
  }

  const BARREL_RATIO = 0.04;
  const barrelQuota = Math.max(1, Math.round(top.length * BARREL_RATIO));
  let barrelsInTop = top.filter((t) => t.reason.isBarrel);
  if (barrelsInTop.length > barrelQuota) {
    barrelsInTop.sort((a, b) => a.reason.score - b.reason.score);
    const dropKeys = new Set(
      barrelsInTop
        .slice(0, barrelsInTop.length - barrelQuota)
        .map((t) => gameKey(t.g)),
    );
    for (let i = top.length - 1; i >= 0; i--) {
      if (dropKeys.has(gameKey(top[i].g))) top.splice(i, 1);
    }
  }

  for (let i = top.length - 1; i > 0; i--) {
    const j = Math.floor(Math.random() * (i + 1));
    [top[i], top[j]] = [top[j], top[i]];
  }
  const spreadTop = spreadByFamily(
    top,
    (t) => familyForEyebrow(t.reason.eyebrow),
    { wrap: true },
  );
  const pool = spreadTop.map(({ g, reason }) =>
    Object.assign({}, g, { _spotlightReason: reason }),
  );

  // "Random pick" wildcard: surface one library title at random (it may not have
  // earned any other category). Kept clear of the quota'd categories
  // (recents / replay / barrel) so it never eats their guaranteed slots, and
  // de-clustered as its own family so it never reads as a duplicate of a neighbor.
  if (
    eligible.length >= MIN_LIBRARY_FOR_RANDOM_PICK &&
    Math.random() < _randomPickChance
  ) {
    const protectedKeys = new Set(
      pool
        .filter(
          (g) =>
            g._spotlightReason?.isRecent ||
            g._spotlightReason?.isReplay ||
            g._spotlightReason?.isBarrel,
        )
        .map(gameKey),
    );
    const randomPick = pickRandomLibraryGame(eligible, protectedKeys);
    if (randomPick) {
      const key = gameKey(randomPick);
      const at = pool.findIndex((g) => gameKey(g) === key);
      if (at >= 0) pool.splice(at, 1);
      const entry = Object.assign({}, randomPick, {
        _spotlightReason: { eyebrow: "Random pick", score: 50, isRandom: true },
      });
      const insertAt = Math.floor(Math.random() * (pool.length + 1));
      pool.splice(insertAt, 0, entry);
    }
  }

  if (Math.random() < _catGameChance) {
    const protectedKeys = new Set(
      pool
        .filter(
          (g) =>
            g._spotlightReason?.isRecent ||
            g._spotlightReason?.isReplay ||
            g._spotlightReason?.isBarrel ||
            g._spotlightReason?.isRandom,
        )
        .map(gameKey),
    );
    const cat = pickCatGame(eligible, protectedKeys);
    if (cat) {
      const key = gameKey(cat);
      const at = pool.findIndex((g) => gameKey(g) === key);
      if (at >= 0) pool.splice(at, 1);
      const entry = Object.assign({}, cat, {
        _spotlightReason: {
          eyebrow: CAT_GAME_EYEBROW,
          score: 50,
          isCatGame: true,
        },
      });
      pool.splice(Math.floor(Math.random() * (pool.length + 1)), 0, entry);
    }
  }

  // Preserve the previously-displayed game across dashboard revisits: if it's still
  // eligible, rotate it to index 0 so re-paint doesn't visibly switch games.
  if (_spotlightCurrentKey) {
    const idx = pool.findIndex((g) => gameKey(g) === _spotlightCurrentKey);
    if (idx > 0) {
      const [head] = pool.splice(idx, 1);
      pool.unshift(head);
    }
  }

  // Rare stinker easter egg: roll once per pool build and, when it hits, drop the
  // lowest-rated catalog game at the front so it actually shows this render.
  if (Math.random() < _stinkerChance) {
    const stinker = pickStinkerGame(eligible);
    if (stinker) {
      const key = gameKey(stinker);
      const at = pool.findIndex((g) => gameKey(g) === key);
      if (at >= 0) pool.splice(at, 1);
      pool.unshift(
        Object.assign({}, stinker, {
          _spotlightReason: {
            eyebrow: STINKER_EYEBROW,
            score: 999,
            isStinker: true,
          },
        }),
      );
    }
  }

  // Best-effort paid sponsor spotlights from the feed (round-robin, dismissible).
  const spotlightAds = getAdsForLocation("dash-spotlight", { count: 3 }).map(
    sponsorToSpotlightGame,
  );
  for (let i = 0; i < spotlightAds.length; i++) {
    const insertAt = Math.min((i + 1) * 3, pool.length);
    pool.splice(insertAt, 0, spotlightAds[i]);
  }

  // Permanent Pro house spotlights: always present in the rotation, removed only
  // for Pro (getSpotlightHouseAds returns [] when isPro()). The large-logo slide
  // is pinned first on the initial dashboard load so the spotlight opens on the
  // brand/Pro pitch; on later rebuilds it stays in rotation without snapping back
  // to the front (the preserve-current-slide logic above keeps its place).
  const houseAds = getSpotlightHouseAds().map(sponsorToSpotlightGame);
  if (houseAds.length) {
    const [logoAd, ...restAds] = houseAds;
    if (!_spotlightCurrentKey) {
      pool.unshift(logoAd);
    } else {
      pool.splice(Math.min(2, pool.length), 0, logoAd);
    }
    let lastHouseAt = 0;
    for (const ad of restAds) {
      const targetAt = lastHouseAt + SPOTLIGHT_HOUSE_AD_INTERVAL;
      if (targetAt > pool.length) break;
      pool.splice(targetAt, 0, ad);
      lastHouseAt = targetAt;
    }
  }

  return pool;
}

const SPOTLIGHT_STATUS_LABEL = {
  backlog: "in backlog",
  next: "next up",
  playing: "in progress",
  unfinished: "unfinished",
  finished: "completed",
};

function spotlightJumpDest(g) {
  return g.store === "wishlist"
    ? "Wishlist"
    : g.store === "itch"
      ? "itch.io"
      : "Library";
}

// Secondary stat for the default spotlight meta line. Prefers HLTB main time,
// but when a game has no HLTB estimate we substitute the next most useful stat
// (playtime → completion → release year) instead of rendering a bare "? main".
function spotlightSecondaryStat(g) {
  const hltb = hltbMain(g);
  if (hltb != null) {
    return `<strong>${escapeHtml(`${Math.round(hltb)}h`)}</strong> main`;
  }
  const playtime = combinedPlaytime(g);
  if (playtime > 0) {
    return `<strong>${Math.round(playtime / 60)}h</strong> played`;
  }
  const trophy = g.trophy_progress;
  if (trophy != null && trophy > 0) {
    return `<strong>${Math.round(trophy)}%</strong> complete`;
  }
  const released = parseReleaseForSort(g.release_date);
  if (released > 0) {
    return `<strong>${new Date(released).getFullYear()}</strong> release`;
  }
  return null;
}

// Large-logo dashboard spotlight slide: the BAKLOG mark + wordmark on a premium
// brand backdrop with the Pro pitch, used for house creatives flagged art_mode:
// "logo". No cover art (so no art-fit/onload), no dismiss — permanent until Pro.
function spotlightSchemeSuffix(scheme) {
  const s = String(scheme || "").toLowerCase();
  return SPOTLIGHT_PREMIUM_SCHEMES.includes(s)
    ? ` dash-spotlight--scheme-${s}`
    : "";
}

function syncSpotlightSchemeClasses(el, scheme) {
  for (const s of SPOTLIGHT_PREMIUM_SCHEMES) {
    el.classList.remove(`dash-spotlight--scheme-${s}`);
  }
  const key = String(scheme || "").toLowerCase();
  if (SPOTLIGHT_PREMIUM_SCHEMES.includes(key)) {
    el.classList.add(`dash-spotlight--scheme-${key}`);
  }
}

const SPOTLIGHT_COPY_STOPWORDS = new Set([
  "the",
  "and",
  "your",
  "you",
  "for",
  "with",
  "that",
  "this",
  "our",
  "are",
  "its",
  "into",
  "across",
  "every",
  "all",
  "any",
  "off",
  "per",
  "mo",
  "now",
]);

/** Significant tokens (len > 2, non-stopword) for redundancy comparison. */
function spotlightCopyTokens(text) {
  return new Set(
    String(text)
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, " ")
      .trim()
      .split(" ")
      .filter((w) => w.length > 2 && !SPOTLIGHT_COPY_STOPWORDS.has(w)),
  );
}

function spotlightLogoBodyCopy(slogan, tagline) {
  const s = String(slogan || "").trim();
  const t = String(tagline || "").trim();
  if (!s) return { headline: t, sub: "" };
  if (!t) return { headline: s, sub: "" };
  const norm = (x) =>
    x
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, " ")
      .trim();
  const ns = norm(s);
  const nt = norm(t);
  if (ns === nt || ns.includes(nt) || nt.includes(ns)) {
    return { headline: s, sub: "" };
  }
  // Safety net: authors often restate the slogan as the tagline (e.g. "Keep
  // your library… no manual exports" vs "BAKLOG Pro keeps your library… no
  // manual exports"). Those aren't literal substrings, so collapse to a single
  // line when the shorter line's significant words are mostly shared.
  const a = spotlightCopyTokens(s);
  const b = spotlightCopyTokens(t);
  if (a.size && b.size) {
    const [small, big] = a.size <= b.size ? [a, b] : [b, a];
    let shared = 0;
    for (const w of small) if (big.has(w)) shared++;
    if (shared / small.size >= 0.7) return { headline: s, sub: "" };
  }
  return { headline: s, sub: t };
}

function spotlightLogoInnerHtml(g) {
  const eyebrow = g._spotlightReason?.eyebrow || "BAKLOG Pro";
  const displayEyebrow = eyebrowVariant(eyebrow, gameKey(g));
  const tagline =
    g._spotlightReason?.tagline || g._spotlightReason?.metaParts?.[0] || "";
  const slogan = g._spotlightAd?.slogan || g._spotlightReason?.slogan || "";
  const cta = g._spotlightAd?.cta || "";
  const { headline, sub } = spotlightLogoBodyCopy(slogan, tagline);
  const sloganHtml = headline
    ? `<span class="dash-spotlight-slogan">${escapeHtml(headline)}</span>`
    : "";
  const metaHtml = sub
    ? `<span class="dash-spotlight-meta">${escapeHtml(sub)}</span>`
    : "";
  return `
    <div class="dash-spotlight-logo-backdrop" aria-hidden="true"></div>
    <div class="dash-spotlight-logo-lockup" aria-hidden="true">
      <div class="dash-spotlight-logo-mark">${spotlightLogoMarkHtml()}</div>
      <span class="dash-spotlight-wordmark">BAKLOG</span>
    </div>
    <div class="dash-spotlight-gradient" aria-hidden="true"></div>
    <div class="dash-spotlight-body">
      <span class="dash-spotlight-eyebrow">${escapeHtml(displayEyebrow)}</span>
      ${sloganHtml}
      ${metaHtml}
      ${cta ? `<span class="dash-spotlight-logo-cta">${escapeHtml(cta)} &rarr;</span>` : ""}
    </div>
    <div class="dash-spotlight-veil" aria-hidden="true"></div>`;
}

export function spotlightInnerHtml(g) {
  if (g._spotlightArtMode === "logo") return spotlightLogoInnerHtml(g);
  const candidates = spotlightArtCandidates(g);
  const art = candidates[0] || "";
  const candidateAttr = escapeAttr(candidates.join("|"));
  const rating = reviewScoreLabel(g);
  const status = getPersonal(g).status || "backlog";
  const statusLabel =
    g.store === "wishlist"
      ? "on your wishlist"
      : SPOTLIGHT_STATUS_LABEL[status] || "in your library";
  const eyebrow = g._spotlightReason?.eyebrow || "Spotlight";
  const displayEyebrow = eyebrowVariant(eyebrow, gameKey(g));
  const eyebrowTipText = eyebrowTip(eyebrow);
  const eyebrowTitleAttr = eyebrowTipText
    ? ` title="${escapeAttr(eyebrowTipText)}"`
    : "";
  const storeKey = normalizeGame(g).store;
  const storeGlyph = storeLogoHtml(storeKey, {
    size: "sm",
    title: storeDisplayName(storeKey),
    className: "dash-spotlight-store",
  });
  const customMeta = g._spotlightReason?.metaParts;
  const secondaryStat = spotlightSecondaryStat(g);
  const metaParts = customMeta?.length
    ? [storeGlyph, ...customMeta]
    : [
        storeGlyph,
        `<strong>${escapeHtml(rating)}</strong> review`,
        ...(secondaryStat ? [secondaryStat] : []),
        escapeHtml(statusLabel),
      ];
  // Sponsored spotlights carry their disclosure in the eyebrow ("Sponsored"),
  // so no separate badge pill is shown; they're skippable via the rotation nav
  // rather than dismissible, so no close affordance either.
  return `
    <img class="dash-spotlight-art-bg" alt="" aria-hidden="true" />
    <img class="dash-spotlight-art" src="${escapeAttr(art)}" alt="" loading="eager" fetchpriority="high" decoding="async" data-name="${escapeAttr(g.name)}" data-spotlight-candidates="${candidateAttr}" data-spotlight-idx="0" onload="this.classList.add('is-loaded');window.applySpotlightArtFit(this)" onerror="window.spotlightArtFallback(this)" />
    <div class="dash-spotlight-sheen" aria-hidden="true"></div>
    <div class="dash-spotlight-gradient" aria-hidden="true"></div>
    <div class="dash-spotlight-body">
      <span class="dash-spotlight-eyebrow"${eyebrowTitleAttr}>${escapeHtml(displayEyebrow)}</span>
      <span class="dash-spotlight-title">${escapeHtml(g.name)}</span>
      <span class="dash-spotlight-meta" title="Review score · HLTB main · status (or sale info)">${renderMetaParts(metaParts)}</span>
    </div>
    <div class="dash-spotlight-veil" aria-hidden="true"></div>`;
}

function spotlightNavHtml() {
  return `<div class="dash-spotlight-nav" aria-label="Spotlight slides">
    <button type="button" class="dash-spotlight-nav-btn" data-spotlight-nav="prev" aria-label="Previous spotlight" title="Previous">‹</button>
    <button type="button" class="dash-spotlight-pause" data-spotlight-pause aria-pressed="false" aria-label="Pause rotation" title="Pause rotation">&#10074;&#10074;</button>
    <button type="button" class="dash-spotlight-nav-btn" data-spotlight-nav="next" aria-label="Next spotlight" title="Next">›</button>
  </div>`;
}

export function renderSpotlightHtml(g) {
  const key = gameKey(g);
  const ad = g._spotlightAd;
  const action = ad ? "sponsored-deal" : "dash-list-jump";
  const keyAttr = ad ? "" : ` data-key="${escapeAttr(key)}"`;
  const sponsorAttrs = ad ? ` ${sponsorActionAttrs(ad)}` : "";
  const title = ad
    ? escapeAttr(g.name)
    : `Jump to ${escapeAttr(g.name)} in ${escapeAttr(spotlightJumpDest(g))}`;
  const adClass = ad ? " dash-spotlight--ad" : "";
  const logoClass = g._spotlightArtMode === "logo" ? " has-logo-art" : "";
  const schemeClass =
    g._spotlightArtMode === "logo" ? spotlightSchemeSuffix(ad?.scheme) : "";
  return `<div class="dash-spotlight-wrap" id="dashboardSpotlightWrap" role="group" aria-roledescription="carousel">
    <span class="sr-only dash-spotlight-live" id="dashboardSpotlightLive" aria-live="polite"></span>
    <button type="button" class="dash-spotlight${adClass}${logoClass}${schemeClass}" id="dashboardSpotlight" data-action="${action}"${keyAttr}${sponsorAttrs} title="${title}">
      ${spotlightInnerHtml(g)}
    </button>
    ${spotlightNavHtml()}
  </div>`;
}

export function primeSpotlightArt(btn) {
  const img = btn?.querySelector(".dash-spotlight-art");
  if (!img) return;
  if (img.complete && img.naturalWidth > 0) {
    img.classList.add("is-loaded");
    window.applySpotlightArtFit?.(img);
  }
}

function announceSpotlightSlide(game) {
  const live = document.getElementById("dashboardSpotlightLive");
  if (!live || !game) return;
  const eyebrow = game._spotlightReason?.eyebrow || "Spotlight";
  live.textContent = `${eyebrowVariant(eyebrow, gameKey(game))}: ${game.name}`;
}

function updateSpotlightControlsUI() {
  const wrap = document.getElementById("dashboardSpotlightWrap");
  if (!wrap) return;
  const multi = _spotlightPool.length > 1;
  wrap.classList.toggle("dash-spotlight-wrap--multi", multi);

  const pauseBtn = wrap.querySelector("[data-spotlight-pause]");
  if (pauseBtn) {
    pauseBtn.setAttribute("aria-pressed", _spotlightPaused ? "true" : "false");
    pauseBtn.setAttribute(
      "aria-label",
      _spotlightPaused ? "Play rotation" : "Pause rotation",
    );
    pauseBtn.title = _spotlightPaused ? "Play rotation" : "Pause rotation";
    pauseBtn.innerHTML = _spotlightPaused ? "&#9654;" : "&#10074;&#10074;";
    pauseBtn.hidden = !multi;
  }
}

function navDeltaFromTarget(target) {
  const dir = target?.dataset?.spotlightNav;
  if (dir === "prev") return -1;
  if (dir === "next") return 1;
  return parseInt(dir, 10) || 0;
}

function wireSpotlightControls(wrap) {
  if (!wrap || wrap.dataset.controlsWired) return;
  wrap.dataset.controlsWired = "1";

  wrap.addEventListener("click", (e) => {
    const nav = e.target.closest("[data-spotlight-nav]");
    if (nav) {
      e.preventDefault();
      e.stopPropagation();
      stepSpotlight(navDeltaFromTarget(nav));
      return;
    }
    const pause = e.target.closest("[data-spotlight-pause]");
    if (pause) {
      e.preventDefault();
      e.stopPropagation();
      toggleSpotlightPause();
    }
  });

  wrap.addEventListener("keydown", (e) => {
    const nav = e.target.closest("[data-spotlight-nav]");
    if (nav && (e.key === "Enter" || e.key === " ")) {
      e.preventDefault();
      e.stopPropagation();
      stepSpotlight(navDeltaFromTarget(nav));
      return;
    }
    const pause = e.target.closest("[data-spotlight-pause]");
    if (pause && (e.key === "Enter" || e.key === " ")) {
      e.preventDefault();
      e.stopPropagation();
      toggleSpotlightPause();
      return;
    }
    if (e.key === "ArrowLeft") {
      e.preventDefault();
      e.stopPropagation();
      stepSpotlight(-1);
    } else if (e.key === "ArrowRight") {
      e.preventDefault();
      e.stopPropagation();
      stepSpotlight(1);
    }
  });
}

function applySpotlightSlide(el, next) {
  el.classList.remove(
    "has-portrait-art",
    "has-square-art",
    "has-art-placeholder",
    "is-lowres-art",
    "has-logo-art",
  );
  el.classList.remove("is-tilting");
  el._spotlightTiltReset?.();
  el.innerHTML = spotlightInnerHtml(next);
  el.classList.toggle("has-logo-art", next._spotlightArtMode === "logo");
  syncSpotlightSchemeClasses(
    el,
    next._spotlightArtMode === "logo" ? next._spotlightAd?.scheme : "",
  );
  el.dataset.key = gameKey(next);
  // Keep the click action, sponsor attrs, title, and ad styling in sync with the
  // rotated-in slide (mirrors renderSpotlightHtml). Sponsored slides open the ad
  // URL and have no "jump to … in library" tooltip — their title is just the name.
  const ad = next._spotlightAd;
  el.classList.toggle("dash-spotlight--ad", !!ad);
  if (ad) {
    el.dataset.action = "sponsored-deal";
    el.dataset.sponsorId = ad.id;
    el.dataset.sponsorUrl = ad.url || "";
    el.title = next.name;
  } else {
    el.dataset.action = "dash-list-jump";
    delete el.dataset.sponsorId;
    delete el.dataset.sponsorUrl;
    el.title = `Jump to ${next.name} in ${spotlightJumpDest(next)}`;
  }
  primeSpotlightArt(el);
  _spotlightCurrentKey = gameKey(next);
  recordSpotlightShown(_spotlightCurrentKey);
  el._spotlightSyncHover?.();
  announceSpotlightSlide(next);
  updateSpotlightControlsUI();
}

function stopSpotlightTimer() {
  if (_spotlightTimer) clearInterval(_spotlightTimer);
  _spotlightTimer = null;
}

function startSpotlightTimer(el) {
  stopSpotlightTimer();
  _spotlightTimer = setInterval(() => {
    const hoverPaused = el._spotlightPaused?.() ?? false;
    if (hoverPaused || _spotlightPaused) return;
    if (!document.getElementById("dashboardSpotlight")) {
      stopSpotlightRotation();
      return;
    }
    _spotlightIndex = nextSpotlightIndex();
    transitionSpotlight(el, _spotlightPool[_spotlightIndex]);
  }, SPOTLIGHT_INTERVAL_MS);
}

function wireSpotlightHover(el) {
  if (!el || el.dataset.hoverWired) return;
  el.dataset.hoverWired = "1";
  let paused = false;
  el.addEventListener("mouseenter", () => {
    paused = true;
  });
  el.addEventListener("mouseleave", () => {
    paused = false;
  });
  el._spotlightPaused = () => paused;

  const reduceMotion = window.matchMedia?.("(prefers-reduced-motion: reduce)");
  const MAX_YAW = 12;
  const MAX_PITCH = 7;
  // Shrink slightly while tilting so rotateY foreshortening stays inside
  // .dash-spotlight { overflow:hidden } (idle float is translateY-only).
  const HOVER_SCALE = 0.96;
  const EASE = 0.14;
  const BG_BASE_SCALE = 1.08;
  // Keep a sliver of the portrait's left edge interactive; detach in the faded
  // card area well before the full-width art rect's left edge.
  const PORTRAIT_LEFT_INSET = 0.08;

  const portraitArt = () =>
    el.classList.contains("has-portrait-art")
      ? el.querySelector(".dash-spotlight-art")
      : null;
  const portraitBg = () =>
    el.classList.contains("has-portrait-art")
      ? el.querySelector(".dash-spotlight-art-bg")
      : null;
  const portraitSheen = () =>
    el.classList.contains("has-portrait-art")
      ? el.querySelector(".dash-spotlight-sheen")
      : null;

  // Resting pose of the CSS float keyframes (the 0%/100% frame of each
  // spotlightFloatN). Idle float is translateY-only (no rotate), so release
  // eases to flat 0deg before the bob resumes.
  const FLOAT_ANCHORS = {
    "portrait-anim-1": { ry: 0, rx: 0 },
    "portrait-anim-2": { ry: 0, rx: 0 },
    "portrait-anim-3": { ry: 0, rx: 0 },
    "portrait-anim-4": { ry: 0, rx: 0 },
  };
  const floatAnchor = () => {
    for (const cls in FLOAT_ANCHORS) {
      if (el.classList.contains(cls)) return FLOAT_ANCHORS[cls];
    }
    return { ry: 0, rx: 0 };
  };

  const portraitInteractionRect = () => {
    const sheen = portraitSheen();
    const sr = sheen?.getBoundingClientRect();
    if (!sr?.width) return null;
    const inset = sr.width * PORTRAIT_LEFT_INSET;
    return {
      left: sr.left + inset,
      right: sr.right,
      top: sr.top,
      bottom: sr.bottom,
      width: sr.width - inset,
      height: sr.height,
      sheenRect: sr,
    };
  };

  const pointerInPortraitZone = (clientX, clientY) => {
    const zone = portraitInteractionRect();
    if (!zone) return false;
    if (clientX < zone.left || clientX > zone.right) return false;
    if (zone.height > 0 && (clientY < zone.top || clientY > zone.bottom))
      return false;
    return true;
  };

  let hovering = false;
  let rafId = null;
  let lastPointer = null;
  // sx = gleam position across the art (0..1); op = gleam opacity factor (0..1).
  const cur = { rx: 0, ry: 0, sc: 1, sx: 0.5, op: 0 };
  const target = { rx: 0, ry: 0, sc: 1, sx: 0.5, op: 0 };

  const writeTransform = (art) => {
    art.style.transform =
      `perspective(900px) rotateY(${cur.ry.toFixed(2)}deg) ` +
      `rotateX(${cur.rx.toFixed(2)}deg) scale(${cur.sc.toFixed(4)}) translateZ(0)`;
    const bg = portraitBg();
    if (bg) {
      bg.style.transform = `scale(${(BG_BASE_SCALE * cur.sc).toFixed(4)}) translateZ(0)`;
    }
    // The sheen ::before reads these via CSS: left tracks the cursor and the
    // opacity factor fades the gleam in/out (see .is-tilting sheen rule).
    el.style.setProperty("--sheen-x", `${(cur.sx * 100).toFixed(2)}%`);
    el.style.setProperty("--sheen-op", cur.op.toFixed(3));
  };

  const clearPortraitTransforms = () => {
    const art = portraitArt();
    const bg = portraitBg();
    if (art) art.style.transform = "";
    if (bg) bg.style.transform = "";
    el.style.removeProperty("--sheen-x");
    el.style.removeProperty("--sheen-op");
  };

  const frame = () => {
    const art = portraitArt();
    if (!art) {
      rafId = null;
      clearPortraitTransforms();
      el.classList.remove("is-tilting");
      return;
    }
    cur.rx += (target.rx - cur.rx) * EASE;
    cur.ry += (target.ry - cur.ry) * EASE;
    cur.sc += (target.sc - cur.sc) * EASE;
    cur.sx += (target.sx - cur.sx) * EASE;
    cur.op += (target.op - cur.op) * EASE;
    writeTransform(art);
    const settled =
      Math.abs(target.rx - cur.rx) < 0.02 &&
      Math.abs(target.ry - cur.ry) < 0.02 &&
      Math.abs(target.sc - cur.sc) < 0.0008 &&
      Math.abs(target.sx - cur.sx) < 0.005 &&
      Math.abs(target.op - cur.op) < 0.01;
    if (!hovering && settled) {
      cur.sc = 1;
      cur.sx = 0.5;
      cur.op = 0;
      clearPortraitTransforms();
      el.classList.remove("is-tilting");
      rafId = null;
      return;
    }
    rafId = requestAnimationFrame(frame);
  };
  const startLoop = () => {
    if (rafId == null) rafId = requestAnimationFrame(frame);
  };

  const updateTiltFromClient = (clientX, clientY) => {
    const art = portraitArt();
    if (!art) return;
    const zone = portraitInteractionRect();
    const r = zone || art.getBoundingClientRect();
    if (!r.width || !r.height) return;
    const px = Math.max(
      -0.5,
      Math.min(0.5, (clientX - r.left) / r.width - 0.5),
    );
    const py = Math.max(
      -0.5,
      Math.min(0.5, (clientY - r.top) / r.height - 0.5),
    );
    target.ry = px * MAX_YAW;
    target.rx = -py * MAX_PITCH;
    const sr = zone?.sheenRect || portraitSheen()?.getBoundingClientRect();
    if (sr?.width) {
      target.sx = Math.max(0, Math.min(1, (clientX - sr.left) / sr.width));
    } else {
      target.sx = px + 0.5;
    }
  };

  const engageTilt = (clientX, clientY) => {
    hovering = true;
    target.sc = HOVER_SCALE;
    target.op = 1;
    el.classList.add("is-tilting");
    updateTiltFromClient(clientX, clientY);
    cur.sx = target.sx;
    startLoop();
  };

  const endTilt = () => {
    hovering = false;
    // Ease back to the float keyframe's rest pose (not flat 0deg) so the swap
    // back to the CSS animation on settle is seamless.
    const anchor = floatAnchor();
    target.rx = anchor.rx;
    target.ry = anchor.ry;
    target.sc = 1;
    target.op = 0;
    startLoop();
  };

  el._spotlightSyncHover = () => {
    if (reduceMotion?.matches) return;
    if (!el.matches(":hover")) {
      endTilt();
      return;
    }
    if (!portraitArt()) {
      endTilt();
      return;
    }
    if (!lastPointer || !pointerInPortraitZone(lastPointer.x, lastPointer.y)) {
      endTilt();
      return;
    }
    engageTilt(lastPointer.x, lastPointer.y);
  };

  el.addEventListener("pointerenter", (e) => {
    if (e.pointerType === "touch" || reduceMotion?.matches) return;
    lastPointer = { x: e.clientX, y: e.clientY };
    el._spotlightSyncHover();
  });

  el.addEventListener("pointermove", (e) => {
    if (e.pointerType === "touch" || reduceMotion?.matches) return;
    lastPointer = { x: e.clientX, y: e.clientY };
    if (!portraitArt()) return;
    const inZone = pointerInPortraitZone(e.clientX, e.clientY);
    if (!hovering) {
      if (inZone) engageTilt(e.clientX, e.clientY);
      return;
    }
    if (!inZone) {
      endTilt();
      return;
    }
    updateTiltFromClient(e.clientX, e.clientY);
    startLoop();
  });

  el.addEventListener("pointerleave", endTilt);
  el.addEventListener("pointercancel", endTilt);

  el._spotlightTiltReset = () => {
    hovering = false;
    if (rafId != null) {
      cancelAnimationFrame(rafId);
      rafId = null;
    }
    cur.rx = 0;
    cur.ry = 0;
    cur.sc = 1;
    cur.sx = 0.5;
    cur.op = 0;
    target.rx = 0;
    target.ry = 0;
    target.sc = 1;
    target.sx = 0.5;
    target.op = 0;
    clearPortraitTransforms();
  };
}

export function toggleSpotlightPause() {
  _spotlightPausedByUser = true;
  _spotlightPaused = !_spotlightPaused;
  const el = document.getElementById("dashboardSpotlight");
  if (_spotlightPaused) {
    stopSpotlightTimer();
  } else if (el && _rotationWanted && _spotlightPool.length > 1) {
    startSpotlightTimer(el);
  }
  updateSpotlightControlsUI();
}

export function stepSpotlight(delta) {
  if (_spotlightPool.length <= 1) return;
  const el = document.getElementById("dashboardSpotlight");
  if (!el) return;
  const len = _spotlightPool.length;
  _spotlightIndex = (_spotlightIndex + delta + len) % len;
  transitionSpotlight(el, _spotlightPool[_spotlightIndex]);
  if (_rotationWanted && !_spotlightPaused) {
    stopSpotlightTimer();
    startSpotlightTimer(el);
  }
}

export function startSpotlightRotation(pool) {
  const wrap = document.getElementById("dashboardSpotlightWrap");
  const el = document.getElementById("dashboardSpotlight");
  if (!pool || pool.length <= 1) {
    stopSpotlightRotation();
    _spotlightPool = pool || [];
    _rotationWanted = false;
    updateSpotlightControlsUI();
    return;
  }
  _rotationWanted = true;
  if (!el) return;
  // Always autoplay when the pool has multiple slides unless the user paused.
  // OS prefers-reduced-motion must not leave the control stuck on Play.
  if (!_spotlightPausedByUser) {
    _spotlightPaused = false;
  }
  const domMatches = !!pool[0] && el.dataset.key === gameKey(pool[0]);
  _spotlightPool = pool;
  wireSpotlightControls(wrap);
  wireSpotlightHover(el);
  updateSpotlightControlsUI();
  announceSpotlightSlide(pool[_spotlightIndex] || pool[0]);
  // The initial slide is painted via renderSpotlightHtml (not applySpotlightSlide),
  // so seed the no-repeat history with whatever is actually on screen. Use the
  // live element key (not pool[0]) so a reshuffled pool whose front differs from
  // the displayed slide can't poison the recency window with an unseen game.
  recordSpotlightShown(el.dataset.key || (pool[0] && gameKey(pool[0])));
  if (domMatches) {
    if (_spotlightTimer) return;
    if (!_spotlightPaused) startSpotlightTimer(el);
    return;
  }
  stopSpotlightRotation();
  _spotlightIndex = 0;
  if (!_spotlightPaused) startSpotlightTimer(el);
}

export function syncSpotlightInMega(el, spotlight) {
  const hero = el.querySelector(".dash-mega-hero");
  const existingWrap = document.getElementById("dashboardSpotlightWrap");
  const existing = document.getElementById("dashboardSpotlight");
  const newKey = spotlight ? gameKey(spotlight) : null;
  if (spotlight && existing?.dataset.key === newKey) {
    primeSpotlightArt(existing);
    return;
  }
  if (spotlight && existingWrap) {
    stopSpotlightRotation();
    existingWrap.outerHTML = renderSpotlightHtml(spotlight);
    primeSpotlightArt(document.getElementById("dashboardSpotlight"));
    return;
  }
  if (spotlight && !existingWrap && hero) {
    hero.insertAdjacentHTML("afterbegin", renderSpotlightHtml(spotlight));
    primeSpotlightArt(document.getElementById("dashboardSpotlight"));
    return;
  }
  existingWrap?.remove();
}

if (typeof document !== "undefined") {
  registerPausable({
    pause: stopSpotlightRotation,
    resume() {
      if (_rotationWanted && _spotlightPool.length > 1 && !_spotlightPaused) {
        startSpotlightRotation(_spotlightPool);
      }
    },
  });
}

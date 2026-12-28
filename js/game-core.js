import {
  state,
  STATUS_CHIP_DEFS,
  ITCH_NON_GAME_CLASSIFICATIONS,
  isCleanupCandidateFromParts,
} from './state.js';
import { escapeHtml, escapeAttr, isSafeHttpUrl } from './dom-util.js';
import { isEarlyAccess } from './table-query.js';
import { STATUS_LABELS, WISHLIST_STATUS_LABELS } from './row-templates.js';
import { configureVisibilityChangeHandler, getPersonal, hasPersonalEntry } from './personal-storage.js';
import { COOP_NAME_OVERRIDES } from './coop-overrides.js';
import { formatMoney, displayCurrency } from './currency.js';
import { storeLogoHtml, storeLetter } from './store-logos.js';
import { affiliateUrl } from './affiliate.js';
import { MIN_REVIEW_COUNT, mcOffsetFor, scoreInfo, scoreValue, steamScore } from './score.js';
export { isJunkEntry, shouldAutoHideByTitle, JUNK_NAMES } from './library-noise.js';
export { storeLetter };

// === Constants & config ===
export const STORE_PRIORITY = ["steam", "psn", "gog", "epic", "amazon", "nintendo", "itch", "xbox", "battlenet", "ubisoft", "humble", "ea", "other", "manual"];

export { MIN_REVIEW_COUNT };

const RELEASE_MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

// === Game normalization & dedup ===
export function storePriority(store) {
  const idx = STORE_PRIORITY.indexOf(store);
  return idx === -1 ? STORE_PRIORITY.length : idx;
}

export function normalizeNameForDedup(name) {
  return String(name || "")
    .toLowerCase()
    .replace(/[\u2122\u00ae\u00a9]/g, "")
    .replace(/[^a-z0-9]+/g, " ")
    .replace(/\b(remastered|edition|complete|gold|definitive|enhanced|classic|goty|of the year|game of the year|special|standard|deluxe|collection|anthology|pack|the)\b/g, " ")
    .replace(/\s+/g, " ")
    .trim();
}

/**
 * Resolved at first call to keep startup ordering simple. Map<normalizedName, { coop_online?, coop_local? }>.
 */
let _coopOverrideMap = null;

function coopOverrideMap() {
  if (_coopOverrideMap) return _coopOverrideMap;
  _coopOverrideMap = new Map();
  for (const o of COOP_NAME_OVERRIDES) {
    const norm = normalizeNameForDedup(o.name);
    if (!norm) continue;
    _coopOverrideMap.set(norm, o);
  }
  return _coopOverrideMap;
}

/**
 * Applies COOP_NAME_OVERRIDES to a freshly-loaded library row.
 *
 * Mutates the row in place. Steam rows are skipped — fetch_games.py is
 * authoritative for Steam co-op flags. Override flags only ever turn co-op
 * ON (never clear an existing true), so a future Steam category change can't
 * silently override our hand-set non-Steam flags.
 */
export function applyCoopOverrides(g) {
  if (!g) return g;
  const store = (g.store || "").toLowerCase();
  if (store === "steam") return g;
  const norm = normalizeNameForDedup(g.name);
  if (!norm) return g;
  const o = coopOverrideMap().get(norm);
  if (!o) return g;
  if (o.coop_online) g.coop_online = true;
  if (o.coop_local) g.coop_local = true;
  return g;
}

export function dedupeWithinStore(games) {
  const byKey = new Map();
  for (const g of games) {
    if (!String(g?.name || "").trim()) continue;
    const ng = normalizeGame(g);
    const key = `${ng.store}:${ng.id}`;
    const existing = byKey.get(key);
    if (!existing || scoreEntry(g) > scoreEntry(existing)) byKey.set(key, g);
  }
  const byNorm = new Map();
  const noNameOut = [];
  for (const g of byKey.values()) {
    const ng = normalizeGame(g);
    const norm = normalizeNameForDedup(g.name);
    if (!norm) { noNameOut.push(g); continue; }
    const composite = `${ng.store}::${norm}`;
    const existing = byNorm.get(composite);
    if (!existing || scoreEntry(g) > scoreEntry(existing)) byNorm.set(composite, g);
  }
  return [...byNorm.values(), ...noNameOut];
}

export function scoreEntry(g) {
  let s = 0;
  if (g.header_image) s += 4;
  if (g.library_image) s += 2;
  if (g.hltb_main_hours) s += 2;
  if (g.steam_review_percent != null) s += 2;
  if (g.release_date) s += 1;
  if ((g.genres || []).length) s += 1;
  if (g.playtime_minutes) s += 1;
  return s;
}

let _lastHiddenSignature = null;

function _hiddenSignature() {
  const keys = [];
  for (const [key, rec] of Object.entries(state.personal || {})) {
    if (rec && typeof rec === 'object' && rec.hidden === true) keys.push(key);
  }
  return keys.join('\u0000');
}

function _onVisibilityChange() {
  if (_lastHiddenSignature === null) return;
  if (_hiddenSignature() !== _lastHiddenSignature) recomputeCrossStoreHidden();
}

export function recomputeCrossStoreHidden() {
  configureVisibilityChangeHandler(_onVisibilityChange);
  _lastHiddenSignature = _hiddenSignature();
  state.crossStoreHiddenKeys = new Set();
  state.crossStoreOwnedStores = new Map();
  state.crossStorePlaytimeByKey = new Map();
  state.playedTitleNorms = new Set();
  const groups = new Map();
  for (const g of state.allGames) {
    const norm = normalizeNameForDedup(g.name);
    if (!norm) continue;
    if (!groups.has(norm)) groups.set(norm, []);
    groups.get(norm).push(g);
  }
  for (const [, list] of groups) {
    if (list.length < 2) continue;
    list.sort((a, b) => {
      const pa = storePriority(normalizeGame(a).store);
      const pb = storePriority(normalizeGame(b).store);
      if (pa !== pb) return pa - pb;
      return scoreEntry(b) - scoreEntry(a);
    });
    const orderedStores = [];
    for (const g of list) {
      const s = normalizeGame(g).store;
      if (!orderedStores.includes(s)) orderedStores.push(s);
    }
    // A hidden copy must not represent (and thereby hide) visible copies.
    const rep = list.find((g) => !getPersonal(g).hidden) || list[0];
    const repKey = gameKey(rep);
    if (orderedStores.length > 1) {
      state.crossStoreOwnedStores.set(repKey, orderedStores);
    }
    let groupTotal = 0;
    for (const g of list) {
      groupTotal += Math.max(0, Number(g.playtime_minutes) || 0);
    }
    if (groupTotal > 0) {
      const playedNorm = normalizeNameForDedup(list[0].name);
      if (playedNorm) state.playedTitleNorms.add(playedNorm);
    }
    if (state.sessionPrefs.crossStoreDedup) {
      let total = 0;
      const perStore = [];
      for (const g of list) {
        const minutes = Math.max(0, Number(g.playtime_minutes) || 0);
        total += minutes;
        perStore.push({ store: normalizeGame(g).store, minutes });
      }
      // Only record an aggregate when at least one sibling has playtime;
      // otherwise combinedPlaytime() can short-circuit to the raw value.
      if (total > 0) {
        state.crossStorePlaytimeByKey.set(repKey, { total, perStore });
      }
      for (const g of list) {
        if (g !== rep) state.crossStoreHiddenKeys.add(gameKey(g));
      }
    }
  }
  recomputeWishlistCrossStore();
}

/**
 * Returns the playtime to display for a row. For cross-store dedup
 * representatives this is the SUM across every store in the group; otherwise
 * the row's own `playtime_minutes`. Always returns a finite number (0 when no
 * data). Read-only — there is no UI for editing this value.
 */
export function combinedPlaytime(g) {
  if (!g) return 0;
  const entry = state.crossStorePlaytimeByKey?.get(gameKey(g));
  if (entry) return entry.total;
  return Math.max(0, Number(g.playtime_minutes) || 0);
}

/** PSN session count when present on the row. */
export function playSessionCount(g) {
  if (!g) return null;
  const store = normalizeGame(g).store;
  if (store !== "psn") return null;
  const n = Number(g.play_count);
  return Number.isFinite(n) && n > 0 ? n : null;
}

/** Parse catalog `first_played` ISO to epoch ms, or null. */
export function firstPlayedAt(g) {
  if (!g?.first_played) return null;
  const t = Date.parse(String(g.first_played));
  return Number.isFinite(t) ? t : null;
}

/** Calendar year of first PSN session, when known. */
export function firstPlayedYear(g) {
  const t = firstPlayedAt(g);
  return t != null ? new Date(t).getUTCFullYear() : null;
}

/** Read-only PSN platform line for the notes column (not personal.notes). */
export function psnPlatformsLineHtml(g) {
  const ng = normalizeGame(g);
  if (ng.store !== "psn") return "";
  const platforms = (g.psn_platforms || []).map(String).map(s => s.trim()).filter(Boolean);
  if (!platforms.length) return "";
  const label = platforms.join(", ");
  return `<p class="psn-platforms-line" title="PlayStation platforms from PSN">Platforms: ${escapeHtml(label)}</p>`;
}

/** Title-attribute breakdown like "Steam: 12.3h · PSN: 4.7h" plus PSN sessions. */
export function combinedPlaytimeTooltip(g) {
  if (!g) return "";
  const parts = [];
  const entry = state.crossStorePlaytimeByKey?.get(gameKey(g));
  if (entry) {
    const storeParts = entry.perStore
      .filter(p => p.minutes > 0)
      .map(p => `${p.store.toUpperCase()}: ${(p.minutes / 60).toFixed(1)}h`);
    if (storeParts.length >= 2) {
      parts.push(`Combined across stores - ${storeParts.join(" · ")}`);
    }
  }
  const sessions = playSessionCount(g);
  if (sessions != null) {
    parts.push(`${sessions.toLocaleString()} session${sessions === 1 ? "" : "s"}`);
  }
  return parts.join(" · ");
}

export function isCleanupCandidate(g) {
  const p = getPersonal(g);
  const explicitBacklog = hasPersonalEntry(g) && p.status === "backlog";
  const norm = normalizeNameForDedup(g.name);
  const played = combinedPlaytime(g) > 0 || !!(norm && state.playedTitleNorms?.has(norm));
  // A low score from a handful of reviews is not enough to suggest dropping a game.
  const score = scoreInfoFor(g);
  const rating = score.credible ? score.value : 0;
  const releaseMs = parseReleaseForSort(g.release_date);
  return isCleanupCandidateFromParts({ explicitBacklog, played, rating, releaseMs });
}

export function wishlistEntryStore(g) {
  return g.wishlist_store || g.store_target || (g.manual ? "manual" : "steam");
}

const CROSS_STORE_PRICE_FIELDS = [
  "store", "id", "appid", "name", "wishlist_store", "store_target", "manual",
  "price", "price_initial", "price_amount", "price_amount_initial",
  "currency", "currency_native", "price_native", "price_initial_native",
  "fx_converted", "discount_percent", "price_unverified_since", "store_url",
];

export function recomputeWishlistCrossStore() {
  state.wishlistCrossStoreHiddenKeys = new Set();
  state.wishlistCrossStoreOwnedStores = new Map();
  const groups = new Map();
  for (const g of state.wishlistGames) {
    if (g._crossStoreOffers) delete g._crossStoreOffers;
    const norm = normalizeNameForDedup(g.name);
    if (!norm) continue;
    if (!groups.has(norm)) groups.set(norm, []);
    groups.get(norm).push(g);
  }
  for (const [, list] of groups) {
    if (list.length < 2) continue;
    list.sort((a, b) => {
      const pa = storePriority(wishlistEntryStore(a));
      const pb = storePriority(wishlistEntryStore(b));
      if (pa !== pb) return pa - pb;
      return scoreEntry(b) - scoreEntry(a);
    });
    const orderedStores = [];
    for (const g of list) {
      const s = wishlistEntryStore(g);
      if (!orderedStores.includes(s)) orderedStores.push(s);
    }
    const rep = list.find((g) => !getPersonal(g).hidden) || list[0];
    if (orderedStores.length > 1) {
      state.wishlistCrossStoreOwnedStores.set(gameKey(rep), orderedStores);
    }
    if (state.sessionPrefs.crossStoreDedup) {
      const offers = [];
      for (const g of list) {
        if (g === rep) continue;
        state.wishlistCrossStoreHiddenKeys.add(gameKey(g));
        if (getPersonal(g).hidden) continue;
        // Keep the representative row's identity while retaining other stores' offers.
        const offer = {};
        for (const field of CROSS_STORE_PRICE_FIELDS) {
          if (g[field] !== undefined) offer[field] = g[field];
        }
        offer.store = gameStore(g);
        offer.id = gameId(g);
        offers.push(offer);
      }
      rep._crossStoreOffers = offers;
    }
  }
}

export function normalizeGame(g) {
  if (g.store && g.id != null) return g;
  const store = g.store || "steam";
  const id = g.id ?? g.appid ?? g.gog_id ?? g.psn_id ?? g.epic_catalog_id ?? g.amazon_id ?? g.application_id ?? g.nintendo_id ?? g.itch_id ?? g.xbox_title_id ?? g.battlenet_id ?? g.ubisoft_id ?? g.humble_id ?? g.ea_id;
  return { ...g, store, id };
}

export function gameStore(g) {
  return g.store || "steam";
}

export function gameId(g) {
  return g.id ?? g.appid ?? g.gog_id ?? g.psn_id ?? g.epic_catalog_id ?? g.amazon_id ?? g.application_id ?? g.nintendo_id ?? g.itch_id ?? g.xbox_title_id ?? g.battlenet_id ?? g.ubisoft_id ?? g.humble_id ?? g.ea_id;
}

export function gameKey(g) {
  return `${gameStore(g)}:${gameId(g)}`;
}

export function gameNumericId(g) {
  return gameId(g);
}

const GOG_HASH_RE = /^(https?:\/\/images\.gog\.com\/)([0-9a-f]{64})/i;

/** Heal Galaxy padding / mangled vertical-namespace URLs to the landscape .jpg banner.
 *  Do not promote `_glx_vertical_cover.jpg` (often a face crop without the title plate). */
export function rewriteGogPaddingCoverUrl(url) {
  const u = String(url || "").trim();
  if (!u || !/images\.gog\.com/i.test(u)) return "";
  if (!/glx_bg_top_padding/i.test(u) && !/namespace=gamesdb_glx_vertical_cover/i.test(u)) {
    return "";
  }
  const m = u.match(GOG_HASH_RE);
  if (!m) return "";
  return `${m[1]}${m[2].toLowerCase()}.jpg`;
}

/** @deprecated Use rewriteGogPaddingCoverUrl - alias for older imports/tests. */
export function rewriteGogVerticalCoverUrl(url) {
  return rewriteGogPaddingCoverUrl(url);
}

export function sanitizeCoverUrl(url) {
  if (!url) return "";
  let u = String(url).trim();
  u = u.replace("://images-eds.xboxlive.com/", "://images-eds-ssl.xboxlive.com/");
  if (u.includes("${size}") && /cdn\.nintendo\.net/i.test(u)) {
    u = u.replace(/\$\{size\}/g, "256");
  }
  const gogBanner = rewriteGogPaddingCoverUrl(u);
  if (gogBanner) return gogBanner;
  return u;
}

export function coverFallbackFor(g) {
  const ng = normalizeGame(g);
  if (ng.header_image) return sanitizeCoverUrl(ng.header_image);
  if (ng.store === "steam") return `https://cdn.akamai.steamstatic.com/steam/apps/${ng.id}/header.jpg`;
  return "";
}

/** Primary library cover URL with CDN hostname fixes applied. */
export function libraryCoverFor(g) {
  return sanitizeCoverUrl(g?.library_image) || coverFallbackFor(g);
}

const STEAM_CDN = "https://cdn.akamai.steamstatic.com/steam/apps";

/** Steam app id from explicit field, Steam store id, or a steamstatic image URL. */
export function steamAppIdFromGame(g) {
  const ng = normalizeGame(g);
  const linked = ng.steam_appid ?? ng.steam_app_id;
  if (linked != null && linked !== "") {
    const n = Number(linked);
    if (Number.isFinite(n) && n > 0) return String(Math.trunc(n));
  }
  if (ng.store === "steam" && ng.id != null && ng.id !== "") return String(ng.id);
  for (const url of [ng.header_image, ng.library_image]) {
    const u = sanitizeCoverUrl(url);
    if (!u) continue;
    const m = u.match(/steamstatic\.com\/steam\/apps\/(\d+)\//);
    if (m) return m[1];
  }
  return null;
}

/** Galaxy vertical boxart - demote for spotlight (often face crop / soft). */
export function isGogVerticalCoverUrl(url) {
  return /_glx_vertical_cover/i.test(String(url || ""));
}

export function steamLibraryHeroUrl(appId) {
  if (appId == null || appId === "") return "";
  return `${STEAM_CDN}/${appId}/library_hero.jpg`;
}

function dedupeArtUrls(urls) {
  const seen = new Set();
  const out = [];
  for (const url of urls) {
    const u = sanitizeCoverUrl(url);
    if (!u || seen.has(u)) continue;
    seen.add(u);
    out.push(u);
  }
  return out;
}

/** Portrait cover URLs for the cover gallery, best-first. */
export function coverArtCandidates(g) {
  const ng = normalizeGame(g);
  const urls = [];
  const appId = steamAppIdFromGame(ng);
  if (appId) {
    urls.push(`${STEAM_CDN}/${appId}/library_600x900_2x.jpg`);
    urls.push(`${STEAM_CDN}/${appId}/library_600x900.jpg`);
  }
  urls.push(ng.library_image);
  const lib = libraryCoverFor(ng);
  if (lib) urls.push(lib);
  return dedupeArtUrls(urls);
}

/** Wide landscape URLs for the cover gallery, best-first. */
export function landscapeArtCandidates(g) {
  const ng = normalizeGame(g);
  const urls = [];
  const appId = steamAppIdFromGame(ng);
  if (appId) urls.push(steamLibraryHeroUrl(appId));
  urls.push(ng.header_image);
  const fb = coverFallbackFor(ng);
  if (fb) urls.push(fb);
  return dedupeArtUrls(urls);
}

/** Spotlight art URLs, best-first: Steam capsule → healed GOG landscape → hero.
 *  Galaxy `_glx_vertical_cover` is last-resort only (never ahead of Steam/landscape). */
export function spotlightArtCandidates(g) {
  const ng = normalizeGame(g);
  const urls = [];
  const appId = steamAppIdFromGame(ng);
  if (appId) {
    urls.push(`${STEAM_CDN}/${appId}/library_600x900_2x.jpg`);
    urls.push(`${STEAM_CDN}/${appId}/library_600x900.jpg`);
  }
  const libRaw = ng.library_image;
  const hdrRaw = ng.header_image;
  if (libRaw && !isGogVerticalCoverUrl(libRaw)) urls.push(libRaw);
  const lib = libraryCoverFor(ng);
  if (lib && !isGogVerticalCoverUrl(lib)) urls.push(lib);
  if (appId) urls.push(steamLibraryHeroUrl(appId));
  if (hdrRaw && !isGogVerticalCoverUrl(hdrRaw)) urls.push(hdrRaw);
  if (libRaw && isGogVerticalCoverUrl(libRaw)) urls.push(libRaw);
  if (hdrRaw && isGogVerticalCoverUrl(hdrRaw)) urls.push(hdrRaw);
  return dedupeArtUrls(urls);
}

export function spotlightArtUrl(g) {
  const c = spotlightArtCandidates(g);
  return c[0] || "";
}

/** object-fit / object-position for dashboard spotlight from loaded aspect ratio.
 *  Never cover: FG always contain + center. Tall/square use portrait card CSS;
 *  wide art uses the centered wide-card path (is-lowres-art). */
export function spotlightCropForAspect(ratio) {
  if (!Number.isFinite(ratio) || ratio <= 0) {
    return { fit: "contain", pos: "center", portrait: false, square: false };
  }
  if (ratio >= 1.25) {
    return { fit: "contain", pos: "center", portrait: false, square: false };
  }
  if (ratio >= 0.9) {
    return { fit: "contain", pos: "center", portrait: true, square: true };
  }
  return { fit: "contain", pos: "center", portrait: true, square: false };
}

const EPIC_PUBLIC_SLUG = /^[a-z0-9][a-z0-9-]*$/;
const GENERIC_STORE_URLS = new Set([
  "https://gaming.amazon.com/home",
  "https://gaming.amazon.com/home/",
]);

export function isEpicPublicSlug(slug) {
  return EPIC_PUBLIC_SLUG.test(String(slug || "").trim());
}

export function isGenericStoreUrl(url) {
  if (!url) return true;
  const u = String(url).trim().replace(/\/$/, "");
  return GENERIC_STORE_URLS.has(u) || u === "https://gaming.amazon.com/home";
}

function tagStoreUrl(url) {
  if (!url) return url;
  return affiliateUrl(url);
}

function rawStoreUrlForGame(g) {
  const ng = normalizeGame(g);
  let url = (ng.store_url || "").trim();
  if (ng.store === "gog" && url.startsWith("/")) {
    return "https://www.gog.com" + url;
  }
  // PSN: prefer the store concept page over the cached store_url. Historical
  // data on disk often has a psnprofiles trophy URL even when a concept_id is
  // present (cross-platform dedup inherited concept_id but kept the
  // trophy-fallback URL). Skip the generic store_url short-circuit for PSN so
  // the resolver below can pick the concept page first.
  if (ng.store === "psn") {
    if (ng.concept_id) {
      return `https://store.playstation.com/en-us/concept/${ng.concept_id}`;
    }
    // No concept_id — send users to PSN store search instead of the cached
    // trophy URL, which isn't a store link at all.
    if (ng.name) {
      return `https://store.playstation.com/en-us/search/${encodeURIComponent(ng.name)}`;
    }
    return "https://store.playstation.com/en-us/";
  }
  // Amazon: entitlement titles — ignore cached retail /dp/ or /s?k= store_url.
  if (ng.store === "amazon") {
    if (ng.name && ng.steam_review_percent != null) {
      return `https://store.steampowered.com/search/?term=${encodeURIComponent(ng.name)}`;
    }
    return "https://luna.amazon.com/";
  }
  if (url && url.startsWith("http") && !isGenericStoreUrl(url)) {
    if (ng.store === "epic" && url.includes("/p/")) {
      const slug = url.split("/p/").pop()?.split(/[?#]/)[0] || "";
      if (isEpicPublicSlug(slug)) return url;
    } else {
      return url;
    }
  }
  if (ng.store === "steam" && ng.id != null) {
    return `https://store.steampowered.com/app/${ng.id}/`;
  }
  if (ng.store === "gog" && ng.gog_id) {
    return `https://www.gog.com/en/game/${ng.gog_id}`;
  }
  if (ng.store === "epic") {
    return `https://store.epicgames.com/en-US/browse?q=${encodeURIComponent(ng.name || "")}`;
  }
  if (ng.store === "itch" && ng.itch_slug) {
    return `https://itch.io/${ng.itch_slug}`;
  }
  if (ng.store === "xbox") {
    if (url && url.startsWith("http")) return url;
    const tid = ng.xbox_title_id ?? ng.id;
    if (tid) return `https://www.xbox.com/en-us/games/store/_/${tid}`;
    return `https://www.xbox.com/en-us/search/results?q=${encodeURIComponent(ng.name || "")}`;
  }
  if (ng.store === "battlenet") {
    if (url && url.startsWith("http")) return url;
    return `https://shop.battle.net/?search=${encodeURIComponent(ng.name || "")}`;
  }
  if (ng.store === "ubisoft") {
    if (url && url.startsWith("http")) return url;
    return `https://store.ubisoft.com/us/search?q=${encodeURIComponent(ng.name || "")}`;
  }
  if (ng.store === "humble") {
    if (url && url.startsWith("http")) return url;
    const slug = ng.humble_id || (typeof ng.id === "string" && ng.id.startsWith("humble-") ? ng.id.slice(7) : null);
    if (slug) return `https://www.humblebundle.com/store/${encodeURIComponent(slug)}`;
    return `https://www.humblebundle.com/store/search?search=${encodeURIComponent(ng.name || "")}`;
  }
  if (ng.store === "ea") {
    if (url && url.startsWith("http")) return url;
    const slug = ng.ea_game_slug;
    if (slug) return `https://www.ea.com/games/${encodeURIComponent(slug)}`;
    return `https://www.ea.com/search?q=${encodeURIComponent(ng.name || "")}`;
  }
  return url && url.startsWith("http") && !isGenericStoreUrl(url) ? url : null;
}

export function storeUrlForGame(g) {
  return tagStoreUrl(rawStoreUrlForGame(g));
}

export function storeLinkHtml(g, className, labelHtml) {
  const url = storeUrlForGame(g);
  const store = normalizeGame(g).store || 'store';
  const tip = `Open on ${store}`;
  if (!url || !isSafeHttpUrl(url)) {
    return `<span class="${className}" title="${escapeAttr(tip)}">${labelHtml}</span>`;
  }
  return `<a href="${escapeAttr(url)}" target="_blank" rel="noopener" class="${className}" title="${escapeAttr(tip)}">${labelHtml}</a>`;
}

export function hltbMain(g) {
  const p = getPersonal(g);
  if (p.hltb_override != null && p.hltb_override !== "") return +p.hltb_override;
  return g.hltb_main_hours;
}

/** Shown when an HLTB-backed total reads 0h because estimates were never fetched. */
export const HLTB_FETCH_TOOLTIP = 'No playtime estimates yet. Run the HLTB fetcher from the fetcher log to look up HowLongToBeat hours.';

export function backlogMissingHltbCount(games) {
  let n = 0;
  for (const g of games || []) {
    if ((getPersonal(g).status || 'backlog') !== 'backlog') continue;
    if (hltbMain(g) == null) n++;
  }
  return n;
}

export function hltbBacklogHoursTitle(backlogHrs, games, defaultTitle = 'Sum of HowLongToBeat main-story hours across backlog games') {
  if (backlogHrs <= 0 && backlogMissingHltbCount(games) > 0) return HLTB_FETCH_TOOLTIP;
  return defaultTitle;
}

export function hltbClearByYearsTitle(years, backlogHrs, games) {
  const yrs = Number(years);
  if ((Number.isFinite(yrs) ? yrs : backlogHrs) <= 0 && backlogMissingHltbCount(games) > 0) {
    return HLTB_FETCH_TOOLTIP;
  }
  return 'Backlog HLTB main hours ÷ (2 hours × 365 days)';
}

/** Score options for the active library: Metacritic fallback pref + calibration offset. */
export function scoreOptions() {
  return {
    mcFallback: state.prefs?.mcScoreFallback !== false,
    mcOffset: mcOffsetFor(state.allGames, typeof window !== 'undefined' ? window._dataVersion || 0 : 0),
  };
}

/** Full score record (value, source, credibility) using the active options. */
export function scoreInfoFor(g) {
  return scoreInfo(g, scoreOptions());
}

/** Review score used for ranking and thresholds; 0 when unknown. Includes the Metacritic fallback. */
export function ratingValue(g) {
  return scoreValue(g, scoreOptions());
}

/** Number shown on the row: Steam %, or raw Metacritic when that is the prevailing score. */
export function shownRatingValue(g) {
  return scoreInfoFor(g).shown ?? 0;
}

/** Steam review % only (no fallback); 0 when unknown. For Steam-vs-critic comparisons. */
export function steamRatingValue(g) {
  return steamScore(g) ?? 0;
}

/** True when the score is trustworthy: Steam with enough reviews, or a Metacritic fallback. */
export function hasEnoughReviews(g) {
  return scoreInfoFor(g).credible;
}

/** Review score ÷ log2(HLTB hours + 2); null when the game has no score. */
export function priorityScore(g) {
  const review = scoreInfoFor(g).value;
  if (review == null) return null;
  const h = hltbMain(g) || 20;
  return review / Math.log2(h + 2);
}

/** Tooltip for the Steam/MC cell, naming the score source and review count. */
export function reviewScoreTitle(g) {
  const s = scoreInfoFor(g);
  if (s.source === 'steam') {
    const n = s.count ? ` (${s.count.toLocaleString()} reviews)` : '';
    const thin = s.credible ? '' : ` - fewer than ${MIN_REVIEW_COUNT} reviews, so deals and cleanup ignore it`;
    return `Steam review: ${s.raw}%${n}${thin}`;
  }
  if (s.source === 'mc') {
    const off = s.value - s.raw;
    const adj = off ? `. Ranked as ${s.value}% (this library's average Steam vs Metacritic gap is ${off > 0 ? '+' : ''}${off})` : '';
    const why = s.thinSteam
      ? `Steam has only ${s.thinSteam.count.toLocaleString()} reviews: ${s.thinSteam.percent}%`
      : 'no Steam score';
    return `Metacritic ${s.raw} (${why})${adj}`;
  }
  return 'No review score';
}

/** Plain-text score label for titles and chips. */
export function reviewScoreLabel(g) {
  const s = scoreInfoFor(g);
  if (s.source === 'steam') return `${s.raw}%`;
  if (s.source === 'mc') return `${s.raw} MC`;
  return ' - ';
}

/** Steam/MC cell body: Steam %, raw Metacritic with an MC marker, or " - ". */
export function reviewScoreCellHtml(g) {
  const s = scoreInfoFor(g);
  if (s.source === 'steam') return `${s.raw}%`;
  if (s.source === 'mc') return `${s.raw} <span class="score-src-mc">MC</span>`;
  return ' - ';
}

/** Review score with its source tooltip, for use outside the main table. */
export function reviewScoreHtml(g, tag = 'span') {
  return `<${tag} class="review-score" title="${escapeAttr(reviewScoreTitle(g))}">${reviewScoreCellHtml(g)}</${tag}>`;
}

/** Describe the sources behind combined review statistics and filters. */
export function reviewSourcesTitle() {
  return state.prefs?.mcScoreFallback !== false
    ? `Uses Steam reviews, with Metacritic standing in when a game has no Steam score or fewer than ${MIN_REVIEW_COUNT} Steam reviews.`
    : 'Uses Steam reviews only. Metacritic fallback is turned off.';
}

export function isHiddenGem(g) {
  const p = getPersonal(g);
  return steamRatingValue(g) >= 90 && combinedPlaytime(g) === 0 && p.status === "backlog";
}

export function earlyAccessRibbonHtml(g, { label = "EARLY ACCESS" } = {}) {
  return isEarlyAccess(g) ? `<span class="ea-ribbon" title="Early Access">${label}</span>` : "";
}

export function earlyAccessPillHtml(g) {
  return isEarlyAccess(g) ? '<span class="ea-pill" title="Early Access">EA</span>' : "";
}

export function coopPillsHtml(g) {
  if (!g) return "";
  const bits = [];
  if (g.coop_online) bits.push('<span class="coop-pill coop-pill-online" title="Online co-op">ONLINE CO-OP</span>');
  if (g.coop_local) bits.push('<span class="coop-pill coop-pill-local" title="Shared / split-screen co-op">COUCH CO-OP</span>');
  return bits.join("");
}

export function trophyProgressPillHtml(g) {
  if (!g || g.trophy_progress == null) return "";
  const pct = Math.round(g.trophy_progress);
  const store = (g.store || "").toLowerCase();
  const label = store === "psn"
    ? "PSN trophy completion"
    : store === "xbox"
      ? "Xbox achievement completion"
      : "Completion";
  const gsCur = g.xbox_gamerscore_current;
  const gsTotal = g.xbox_gamerscore_total;
  const gsCurAttr = gsCur != null ? ` data-gs-cur="${gsCur}"` : "";
  const gsTotalAttr = gsTotal != null ? ` data-gs-total="${gsTotal}"` : "";
  const troCur = g.psn_trophies_earned;
  const troTotal = g.psn_trophies_total;
  const troCurAttr = troCur != null ? ` data-tro-cur="${troCur}"` : "";
  const troTotalAttr = troTotal != null ? ` data-tro-total="${troTotal}"` : "";
  const tip = `${label}: ${pct}%`;
  const keyAttr = ` data-key="${escapeAttr(gameKey(g))}"`;
  const nameAttr = g.name ? ` data-name="${escapeAttr(g.name)}"` : "";
  return `<button type="button" class="trophy-pill" data-trophy-pop data-store="${escapeAttr(store)}"${keyAttr}${nameAttr} data-pct="${pct}" data-label="${escapeAttr(label)}"${gsCurAttr}${gsTotalAttr}${troCurAttr}${troTotalAttr} aria-label="${escapeAttr(tip)}" aria-haspopup="true" aria-expanded="false">&#127942; ${pct}%</button>`;
}

export function platinumBadgeHtml(g) {
  if (!g || !g.psn_platinum_earned) return "";
  return '<span class="plat-badge" title="Platinum trophy earned">PLAT</span>';
}

export function psnPlusPillHtml(g) {
  if (!g || g.psn_plus !== true) return "";
  return '<span class="psn-plus-pill" title="From PS Plus, not purchased">PS+</span>';
}

const PSN_LOCK_SVG =
  '<svg viewBox="0 0 16 16" width="12" height="12" aria-hidden="true" focusable="false">' +
  '<path fill="currentColor" d="M8 1.4A3.1 3.1 0 0 0 4.9 4.5V7H4a1.2 1.2 0 0 0-1.2 1.2v5.1A1.2 1.2 0 0 0 4 14.5h8a1.2 1.2 0 0 0 1.2-1.2V8.2A1.2 1.2 0 0 0 12 7h-.9V4.5A3.1 3.1 0 0 0 8 1.4zm-1.6 3.1A1.6 1.6 0 0 1 8 2.9a1.6 1.6 0 0 1 1.6 1.6V7H6.4V4.5z"/>' +
  "</svg>";

export function psnLockedIconHtml(g) {
  if (!g || g.psn_locked !== true) return "";
  return (
    '<span class="psn-lock-icon" title="PS Plus license is inactive" aria-label="Locked" role="img">' +
    PSN_LOCK_SVG +
    "</span>"
  );
}

/**
 * Shown when a catalog row was carried forward (missing from the latest store fetch).
 * On-disk marker stays `stale` / `stale_since`; user copy says "missing".
 */
export function staleBadgeHtml(g) {
  if (!g?.stale) return "";
  const since = g.stale_since ? ` since ${String(g.stale_since).slice(0, 10)}` : "";
  const tip = `Not returned by the latest store sync${since}. Remove it to drop it from your library, or it clears itself if the store lists it again.`;
  return `<span class="stale-badge" title="${escapeAttr(tip)}">Missing from last sync</span>`;
}

export function singleStoreBadgeHtml(s, title) {
  return storeLogoHtml(s, { size: 'sm', title: title || s.toUpperCase() });
}

export function storeBadgeHtml(g) {
  // When a manual row shares an id with a fetched row, each catalog entry keeps
  // its own badge: manual rows show the dashed custom outline; fetched rows show
  // cross-store ownership when applicable.
  const primary = normalizeGame(g).store;
  const owned = state.crossStoreOwnedStores.get(gameKey(g));
  if (!owned || owned.length < 2) {
    if (g.manual) {
      const tip = `${primary.toUpperCase()} (custom)`;
      return storeLogoHtml(primary, { size: 'sm', title: tip, manual: true });
    }
    return singleStoreBadgeHtml(primary);
  }
  const tip = `Owned on: ${owned.map(s => s.toUpperCase()).join(", ")}`;
  return `<span class="inline-flex items-center gap-0.5 align-middle" title="${tip}">${owned.map(s => singleStoreBadgeHtml(s, tip)).join("")}</span>`;
}

export function wishlistStatusSelectHtml(g, p) {
  const key = gameKey(g);
  return `<select data-game-key="${escapeAttr(key)}" data-field="status" class="row-ctl rounded text-xs py-1" title="Wishlist tracking">
    ${Object.entries(WISHLIST_STATUS_LABELS).map(([val, label]) => `<option value="${val}" ${p.status === val ? "selected" : ""}>${escapeHtml(label)}</option>`).join("")}
  </select>`;
}

export function bulkStatusOptsForView(view) {
  const labels = view === "wishlist" ? WISHLIST_STATUS_LABELS : STATUS_LABELS;
  return Object.entries(labels).map(([status, label]) => ({ status, label }));
}

export function renderBulkStatusButtons() {
  const wrap = document.getElementById("bulkStatusButtons");
  if (!wrap) return;
  if (state.activeView === "dashboard") {
    wrap.innerHTML = "";
    return;
  }
  wrap.innerHTML = bulkStatusOptsForView(state.activeView).map(
    ({ status, label }) => `<button type="button" class="bulk-status px-2 py-1 rounded bg-slate-700 hover:bg-slate-600 text-xs" data-status="${escapeAttr(status)}" title="Set selected games to ${escapeAttr(label)}">${escapeHtml(label)}</button>`,
  ).join("");
}

export function tableColSpan() {
  return 14;
}

export function wishlistBadgeHtml(g) {
  const target = wishlistEntryStore(g);
  const owned = state.wishlistCrossStoreOwnedStores.get(gameKey(g));
  if (owned && owned.length > 1) {
    const tip = `Wishlisted on: ${owned.map(s => s.toUpperCase()).join(", ")}`;
    return `<span class="inline-flex items-center gap-0.5 align-middle" title="${tip}">${owned.map(s => singleStoreBadgeHtml(s, tip)).join("")}</span>`;
  }
  const tip = `Wishlist · ${target.toUpperCase()}${g.manual ? " (manual)" : ""}`;
  return storeLogoHtml(target, { size: 'sm', title: tip, manual: !!g.manual });
}

export function formatHours(minutes) {
  return !minutes ? "0h" : `${(minutes / 60).toFixed(1)}h`;
}

export function formatDate(unixOrStr) {
  if (!unixOrStr) return " - ";
  if (typeof unixOrStr === "number") {
    if (unixOrStr === 0) return " - ";
    const dt = new Date(unixOrStr * 1000);
    return `${RELEASE_MONTHS[dt.getMonth()]} ${dt.getDate()}, ${dt.getFullYear()}`;
  }
  return formatReleaseDate(unixOrStr);
}

export function parseReleaseForSort(d) {
  const t = Date.parse(d || "");
  return isNaN(t) ? 0 : t;
}

/**
 * Parse a `last_played` value into epoch milliseconds. Stores disagree on the
 * format: Steam emits `rtime_last_played` as epoch SECONDS, some caches store
 * epoch milliseconds, and manual/other paths use ISO date strings. Returns 0
 * when missing or unparseable so callers can treat it as "never played".
 */
export function parseLastPlayedMs(g) {
  const lp = g?.last_played;
  if (lp == null || lp === "") return 0;
  const n = Number(lp);
  if (Number.isFinite(n)) {
    if (n <= 0) return 0;
    // Values below ~1e12 are epoch seconds (year ~33658 otherwise); scale up.
    return n < 1e12 ? n * 1000 : n;
  }
  const t = Date.parse(String(lp));
  return Number.isFinite(t) ? t : 0;
}

export function formatReleaseDate(d) {
  if (!d) return " - ";
  const s = String(d).trim();
  if (!s) return " - ";
  if (/^to\s+be\s+announced$/i.test(s) || /^to\s+be\s+determined$/i.test(s)) return "TBA";
  const iso = s.match(/^(\d{4})-(\d{1,2})(?:-(\d{1,2}))?/);
  if (iso) {
    const y = iso[1];
    const m = Number(iso[2]);
    const day = iso[3] ? Number(iso[3]) : null;
    if (m >= 1 && m <= 12) {
      return day ? `${RELEASE_MONTHS[m - 1]} ${day}, ${y}` : `${RELEASE_MONTHS[m - 1]} ${y}`;
    }
    return y;
  }
  const t = Date.parse(s);
  if (!isNaN(t)) {
    const dt = new Date(t);
    return `${RELEASE_MONTHS[dt.getUTCMonth()]} ${dt.getUTCDate()}, ${dt.getUTCFullYear()}`;
  }
  if (/^\d{4}$/.test(s)) return s;
  return s;
}

export function formatDollar(n) {
  return formatMoney(n, displayCurrency());
}

export function itchIsGame(g) {
  const c = g.classification;
  if (!c || c === "game") return true;
  return !ITCH_NON_GAME_CLASSIFICATIONS.has(c);
}

export function alphaBucket(name) {
  const ch = (name || "").trim().charAt(0);
  if (!ch || !/[A-Za-z]/.test(ch)) return "#";
  return ch.toUpperCase();
}

/** gameKey → game across library + wishlist + itch catalogs. */
let _gameKeyIndexVer = -1;
let _gameKeyIndex = null;

function buildGameKeyIndex() {
  const index = new Map();
  // Insertion order mirrors the previous lookup precedence (library, then itch,
  // then wishlist): the first writer for a key wins, so set() must not clobber.
  for (const g of state.allGames || []) {
    const k = gameKey(g);
    if (!index.has(k)) index.set(k, g);
  }
  for (const g of state.itchGames || []) {
    const k = gameKey(g);
    if (!index.has(k)) index.set(k, g);
  }
  for (const g of state.wishlistGames || []) {
    const k = gameKey(g);
    if (!index.has(k)) index.set(k, g);
  }
  return index;
}

/** Force-rebuild the gameKey index; call from library-load after a merge. */
export function rebuildGameKeyIndex() {
  _gameKeyIndex = buildGameKeyIndex();
  _gameKeyIndexVer = catalogGamesFingerprint();
  return _gameKeyIndex;
}

export function findGameByKey(key) {
  const ver = catalogGamesFingerprint();
  if (!_gameKeyIndex || _gameKeyIndexVer !== ver) {
    _gameKeyIndex = buildGameKeyIndex();
    _gameKeyIndexVer = ver;
  }
  return _gameKeyIndex.get(key) || null;
}

/** norm title → gameKey[] across library + wishlist + itch catalogs. */
let _titleKeyIndexVer = -1;
let _titleKeyIndex = null;

function catalogGamesFingerprint() {
  return (state.allGames?.length || 0)
    + (state.wishlistGames?.length || 0) * 1e6
    + (state.itchGames?.length || 0) * 1e9;
}

export function buildTitleKeyIndex() {
  const index = new Map();
  const all = [...(state.allGames || []), ...(state.wishlistGames || []), ...(state.itchGames || [])];
  for (const g of all) {
    const norm = normalizeNameForDedup(g.name);
    if (!norm) continue;
    const key = gameKey(g);
    if (!index.has(norm)) index.set(norm, []);
    const list = index.get(norm);
    if (!list.includes(key)) list.push(key);
  }
  return index;
}

export function getTitleKeyIndex() {
  const ver = catalogGamesFingerprint();
  if (!_titleKeyIndex || _titleKeyIndexVer !== ver) {
    _titleKeyIndex = buildTitleKeyIndex();
    _titleKeyIndexVer = ver;
  }
  return _titleKeyIndex;
}

/** Every store copy of the same normalized title (canonical tag group). */
export function getSameTitleKeys(g) {
  const norm = normalizeNameForDedup(g?.name);
  if (!norm) return [gameKey(g)];
  return getTitleKeyIndex().get(norm) || [gameKey(g)];
}

/** Wishlist catalog keys use the wishlist: prefix (store may also be "wishlist"). */
export function isWishlistGameKey(key) {
  return String(key || "").startsWith("wishlist:");
}

export function isWishlistGame(g) {
  if (!g) return false;
  if (g.store === "wishlist") return true;
  return isWishlistGameKey(gameKey(g));
}

/**
 * Same-title keys limited to the hide realm of `g` (library vs wishlist).
 * Hide-by-title must not cross wishlist ↔ owned library.
 */
export function getSameTitleKeysInRealm(g) {
  const keys = getSameTitleKeys(g);
  const wish = isWishlistGame(g);
  return keys.filter((k) => isWishlistGameKey(k) === wish);
}

export function invalidateTitleKeyIndex() {
  _titleKeyIndex = null;
  _titleKeyIndexVer = -1;
  _gameKeyIndex = null;
  _gameKeyIndexVer = -1;
}

export function chipStatusKey(g) {
  if (!hasPersonalEntry(g)) return "backlog";
  return getPersonal(g).status || "backlog";
}

export function renderStatusChipsHtml(games, defs = STATUS_CHIP_DEFS) {
  const counts = Object.fromEntries(defs.map(d => [d.key, 0]));
  for (const g of games) {
    const k = chipStatusKey(g);
    if (k in counts) counts[k] = (counts[k] || 0) + 1;
  }
  const active = state.sessionPrefs?.statusFilter || "";
  return defs.map(def => {
    const n = counts[def.key] || 0;
    if (def.key === "__none__" && n === 0) return "";
    if (n === 0) return "";
    const isActive = active === def.key;
    const title = isActive ? `Clear ${def.label} filter` : `Filter: ${def.label}`;
    return `<button type="button" class="status-chip${isActive ? " active" : ""}" data-status-filter="${escapeAttr(def.key)}" title="${escapeAttr(title)}">${escapeHtml(def.label)} <span class="text-slate-100 font-semibold ml-1">${n}</span></button>`;
  }).join("");
}

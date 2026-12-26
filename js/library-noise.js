/**
 * Global library noise rules — mirrors shared/library_noise.py.
 * Noise rows stay in catalog JSON; the UI auto-hides them (restorable).
 */

const TRADEMARK_RE = /[™®©]/g;

export const NOISE_EXACT_TITLES = new Set([
  "live",
  "fab listing live",
  "hbo max",
  "hbo go",
  "shadow costume for sonic",
  "sonic holiday costume",
  "lego sonic skin",
  "amazon prime video",
  "disney plus",
  "disney",
  "spotify",
  "youtube",
  "twitch",
  "netflix",
  "hulu",
  "watchesn",
  "watchespn",
  "pluto tv",
  "sharefactory",
  "share factory studio",
  "the playroom",
  "project catch",
  "directv nfl sunday ticket",
  "freedom to buy games",
  "peacocktv",
  "media player",
  "4 yorha",
]);

const PSN_EXACT_TITLES = new Set([
  "nfl",
  "nba",
]);

const EPIC_EXACT_TITLES = new Set([
  "map pack",
]);

const NOISE_TITLE_PATTERNS = [
  /\btech beta\b/i,
  /\b(pre[- ]game )?editor\b/i,
  /\bresource archiver\b/i,
  /\bcostume for\b/i,
  /\bpublic testing\b/i,
  /\btest branch\b/i,
  /\bpuzzle pack\b/i,
  /\bglove skin\b/i,
  /\bsoundtrack\b/i,
  /\bwallpaper$/i,
  /\bart book\b/i,
  /\bartbook\b/i,
  /\bdigital art book\b/i,
  /\bmini digital sound\b/i,
  /\bcharacter pack\b/i,
  /\bchallenge pack\b/i,
  /\bpicaro\b/i,
  /\bskin pack\b/i,
  /\bcostume pack\b/i,
  /\bexpansion pass\b/i,
  /\bseason pass\b/i,
  /\bfighter pass\b/i,
  /\badd-?on content\b/i,
  /\bbonus content\b/i,
  /\bupgrade pack\b/i,
  /\bcoin set\b/i,
  /\bnintendo switch online\b/i,
  /\be?shop card\b/i,
  /\badd-on content bundle\b/i,
  /\bcontent$/i,
  /\bpokémon home\b/i,
  /\bpokemon home\b/i,
  /\bpokémon tv\b/i,
  /\bpokemon tv\b/i,
  /\bcrunchyroll\b/i,
  /\binkypen\b/i,
  /\s+beta\s*$/i,
];

const PSN_ENTITLEMENT_ID_RE = /^(?:up\d+-)?(?:cusa|ppsa|npwr)\d+_\d+$/i;

const NINTENDO_EXTRA_TITLE_RE = /\b(dlc|skin|coins?|membership|expansion pack)\b/i;

const PSN_EXTRA_TITLE_PATTERNS = [
  /\bdemo\b/i,
  /\bopen beta\b/i,
  /\bbeta\b/i,
  /\bb e t a\b/i,
  /\btrial version\b/i,
  /\bdigital deluxe soundtrack\b/i,
  /^dlc\b/i,
  /\btrophy set$/i,
  /\btrophies$/i,
  /\btheme$/i,
  /\bdynamic theme$/i,
  /\bavatar pack\b/i,
  /\bskin$/i,
  /\bdeluxe upgrade$/i,
];

const GOG_DLC_RE = /\bDLC\b/i;

const EDITION_SUFFIXES = [
  " digital deluxe edition",
  " deluxe edition",
  " gold edition",
  " ultimate edition",
  " complete edition",
  " definitive edition",
  " special edition",
  " collectors edition",
  " collector's edition",
];

const EDITION_VARIANT_SUBTITLE_RE = /\b(edition|deluxe|upgrade|complete|musical|trilogy|collection|pack|bundle|goty|definitive|remastered|remaster|ultimate)\b/i;

/** @deprecated use NOISE_EXACT_TITLES — kept for tests importing JUNK_NAMES */
export const JUNK_NAMES = NOISE_EXACT_TITLES;

export function normalizeNoiseTitle(name) {
  return String(name || "")
    .replace(TRADEMARK_RE, "")
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, " ")
    .replace(/\s+/g, " ")
    .trim();
}

export function isEntitlementSlug(name) {
  const s = String(name || "").trim();
  return Boolean(s) && s.includes("_") && !/\s/.test(s);
}

export function isPsnEntitlementId(name) {
  return PSN_ENTITLEMENT_ID_RE.test(String(name || "").trim());
}

export function shouldAutoHideByTitle(name) {
  const raw = String(name || "").trim();
  if (!raw) return true;
  const norm = normalizeNoiseTitle(raw);
  if (!norm) return true;
  if (NOISE_EXACT_TITLES.has(norm)) return true;
  if (isEntitlementSlug(raw) || isPsnEntitlementId(raw)) return true;
  return NOISE_TITLE_PATTERNS.some((re) => re.test(raw) || re.test(norm));
}

export function shouldAutoHideNintendoTitle(name) {
  const raw = String(name || "").trim();
  if (shouldAutoHideByTitle(raw)) return true;
  return NINTENDO_EXTRA_TITLE_RE.test(raw);
}

export function shouldAutoHidePsnTitle(name) {
  const raw = String(name || "").trim();
  if (!raw) return true;
  if (shouldAutoHideByTitle(raw)) return true;
  const norm = normalizeNoiseTitle(raw);
  if (PSN_EXACT_TITLES.has(norm)) return true;
  return PSN_EXTRA_TITLE_PATTERNS.some((re) => re.test(raw) || re.test(norm));
}

export function shouldAutoHideEpicTitle(name) {
  const raw = String(name || "").trim();
  if (shouldAutoHideByTitle(raw)) return true;
  return EPIC_EXACT_TITLES.has(normalizeNoiseTitle(raw));
}

export function shouldAutoHideGogTitle(name) {
  const raw = String(name || "").trim();
  if (shouldAutoHideByTitle(raw)) return true;
  return GOG_DLC_RE.test(raw);
}

export function editionBaseKey(name) {
  let key = normalizeNoiseTitle(name);
  for (const suffix of EDITION_SUFFIXES) {
    if (key.endsWith(suffix)) key = key.slice(0, -suffix.length).trim();
  }
  const raw = String(name || "");
  if (raw.includes(":")) {
    const colonSub = raw.split(":").slice(1).join(":").trim();
    if (colonSub && EDITION_VARIANT_SUBTITLE_RE.test(colonSub)) {
      return normalizeNoiseTitle(raw.split(":")[0]);
    }
  }
  return key;
}

/** Strip trailing edition suffixes only — for receipt↔catalog title joins. */
export function editionTitleJoinKey(name) {
  let key = normalizeNoiseTitle(name);
  for (const suffix of EDITION_SUFFIXES) {
    if (key.endsWith(suffix)) key = key.slice(0, -suffix.length).trim();
  }
  return key;
}

export function isNintendoNoiseRow(g) {
  if (!g) return false;
  if (g.is_dlc || g.nintendo_is_dlc) return true;
  const tags = g.tags || [];
  if (tags.includes("dlc")) {
    const hasApp = Boolean(
      g.has_application
      || g.has_nx_application
      || g.has_ounce_application
      || g.application_id
      || g.nintendo_has_application
      || g.nintendo_has_nx_application
      || g.nintendo_has_ounce_application,
    );
    if (!hasApp) return true;
  }
  return shouldAutoHideNintendoTitle(g.name);
}

export function isCatalogNoiseRow(g) {
  return Boolean(g?.tags?.includes("noise"));
}

export function tagNoiseRow(row) {
  if (!row) return;
  const tags = Array.isArray(row.tags) ? [...row.tags] : [];
  if (!tags.includes("noise")) tags.push("noise");
  row.tags = tags;
}

export function untagNoiseRow(row) {
  if (!row || !Array.isArray(row.tags)) return;
  row.tags = row.tags.filter((tag) => tag !== "noise");
}

export function maybeTagLibraryNoiseRow(row, store) {
  if (!row) return false;
  const tags = Array.isArray(row.tags) ? row.tags.filter((tag) => tag !== "noise") : [];
  const probe = { ...row, tags };
  if (shouldAutoHideLibraryRow(probe, { store })) {
    tagNoiseRow(row);
    return true;
  }
  if (isCatalogNoiseRow(row)) untagNoiseRow(row);
  return false;
}

/** True when auto-hide comes from a store rule, not the global title list. */
export function isStoreSpecificLibraryNoise(g, { itchIsGameFn, store } = {}) {
  if (!g || shouldAutoHideByTitle(g.name)) return false;
  return shouldAutoHideLibraryRow(g, { itchIsGameFn, store });
}

/**
 * True when a library row should be auto-hidden (not hard-dropped).
 * itch: classification guardrail only (caller passes itchIsGameFn).
 */
export function shouldAutoHideLibraryRow(g, { itchIsGameFn, store } = {}) {
  if (!g) return false;
  if (isCatalogNoiseRow(g)) return true;
  const storeKey = String(store || g.store || "").toLowerCase();
  if ((storeKey === "epic" || storeKey === "gog") && g.store_noise === true) return true;
  if (storeKey === "itch" && typeof itchIsGameFn === "function" && !itchIsGameFn(g)) {
    return true;
  }
  if (storeKey === "nintendo" && isNintendoNoiseRow(g)) return true;
  if (storeKey === "psn") return shouldAutoHidePsnTitle(g.name);
  if (storeKey === "gog") return shouldAutoHideGogTitle(g.name);
  if (storeKey === "epic") return shouldAutoHideEpicTitle(g.name);
  return shouldAutoHideByTitle(g.name);
}

/** Back-compat alias for isJunkEntry callers during migration. */
export function isJunkEntry(g) {
  if (g && typeof g === "object") {
    if (isCatalogNoiseRow(g)) return true;
    return shouldAutoHideByTitle(g.name);
  }
  return shouldAutoHideByTitle(g);
}

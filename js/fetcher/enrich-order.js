/**
 * Fixed enricher run order. nintendoMeta runs first so Nintendo catalog data
 * wins on Nintendo rows (Steam enrichers only fill what is still empty).
 * steamReviews builds the appid map that steamTags / steamCovers consume -
 * do not reorder those three.
 */
export const ENRICH_ORDER = ['nintendoMeta', 'steamReviews', 'steamTags', 'steamCovers', 'protondb', 'hltb'];

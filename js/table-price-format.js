/**
 * Wishlist/library price cell HTML (extracted from table-ui.js).
 */
import { escapeAttr, escapeHtml, isSafeHttpUrl } from './dom-util.js';
import {
  cutBucketClass,
  dealDroppedBadgeHtml,
  dealShopShort,
  getDealInfo,
  getItadForGame,
  getNativeDealInfo,
  itadPriceDropped,
  priceLowStarHtml,
} from './deals.js';
import { formatMoney, currencyMismatchTagForGame, displayCurrency } from './currency.js';
import { affiliateUrl } from './affiliate.js';

const CONSOLE_WISHLIST_STORES = new Set(['psn', 'xbox', 'nintendo']);

function compactDropBadge(g) {
  return itadPriceDropped(g)
    ? '<span class="deal-badge-drop deal-badge-drop-compact" title="Price dropped since your last ITAD refresh">↓</span>'
    : '';
}

function nativePriceLineHtml(g) {
  const native = getNativeDealInfo(g);
  if (!native && !g.price && g.discount_percent == null) return '';
  const base = g.price || (native?.price != null ? String(native.price) : 'N/A');
  const cut = Number(g.discount_percent) || 0;
  const curTag = currencyMismatchTagForGame(g);
  const inner = g.price_unverified_since
    ? `<span class="text-slate-400" title="The store did not return a price on the last refresh. This is the previously saved price.">${escapeHtml(base)}${cut > 0 ? ` (-${escapeHtml(String(cut))}%)` : ''}${curTag} (unverified)</span>`
    : cut > 0
    ? `<span class="price-cut font-semibold ${cutBucketClass(cut)}">${escapeHtml(base)} (-${cut}%)${curTag}</span>`
    : `${escapeHtml(base)}${curTag}`;
  const rawUrl = g.store_url ? affiliateUrl(g.store_url) : null;
  const storeUrl = isSafeHttpUrl(rawUrl) ? rawUrl : null;
  const line = `<span class="deal-price-line whitespace-nowrap">${inner}</span>`;
  if (!storeUrl) return line;
  return `<a href="${escapeAttr(storeUrl)}" target="_blank" rel="noopener" class="deal-price-link deal-price-native-link" title="Open this store listing">${line}</a>`;
}

function itadPriceBlockHtml(g, itad, { compactDrop = false } = {}) {
  const onSale = (itad.cut || 0) > 0;
  const cutTxt = onSale ? ` (-${itad.cut}%)` : '';
  const bucket = onSale ? cutBucketClass(itad.cut) : '';
  const itadCur = itad.currency || displayCurrency();
  const priceLabel = itad.price != null
    ? formatMoney(itad.price, itadCur)
    : escapeHtml(itad.price_str);
  const priceInner = onSale
    ? `<span class="price-cut font-semibold ${bucket}">${priceLabel}${escapeHtml(cutTxt)}</span>`
    : priceLabel;
  const d = getDealInfo(g);
  const dropBadge = compactDrop
    ? compactDropBadge(g)
    : dealDroppedBadgeHtml(g).replace(/^/, '&nbsp;');
  const shopFull = itad.shop || '';
  const shopShort = dealShopShort(shopFull) || shopFull;
  const store = String(g.wishlist_store || '').toLowerCase();
  const pcMatch = itad.match === 'title' && CONSOLE_WISHLIST_STORES.has(store);
  const shopLabel = shopShort
    ? (pcMatch ? `PC @ ${shopShort}` : `@ ${shopShort}`)
    : (pcMatch ? 'PC shop' : '');
  const shopTitle = pcMatch ? `PC shop match: ${shopFull}` : shopFull;
  const shopHtml = shopLabel
    ? `<span class="deal-price-shop text-[10px] text-slate-400 truncate" title="${escapeAttr(shopTitle)}">${escapeHtml(shopLabel)}</span>`
    : '';
  const rawDealUrl = itad.url || (d && d.url) || null;
  const dealUrl = isSafeHttpUrl(rawDealUrl) ? rawDealUrl : null;
  const linkOpen = dealUrl
    ? `<a href="${escapeAttr(dealUrl)}" target="_blank" rel="noopener" class="deal-price-link ${compactDrop ? 'deal-price-itad-compact' : 'flex flex-col items-end leading-tight'}" title="Open this deal on ${escapeAttr(shopFull || 'store')}">`
    : `<div class="${compactDrop ? 'deal-price-itad-compact' : 'flex flex-col items-end leading-tight'}">`;
  const linkClose = dealUrl ? '</a>' : '</div>';
  if (compactDrop) {
    const shopBit = shopLabel
      ? `&nbsp;<span class="deal-price-shop text-[10px] text-slate-400" title="${escapeAttr(shopTitle)}">${escapeHtml(shopLabel)}</span>`
      : '';
    return `${linkOpen}<span class="deal-price-line whitespace-nowrap">${priceInner}${shopBit}${dropBadge ? `&nbsp;${dropBadge}` : ''}</span>${linkClose}`;
  }
  return `${linkOpen}
      <span class="deal-price-line whitespace-nowrap">${priceInner}${dropBadge ? `&nbsp;${dropBadge}` : ''}</span>
      ${shopHtml}
    ${linkClose}`;
}

function formatLibraryPrice(g) {
  const itad = getItadForGame(g);
  if (itad?.price != null || itad?.price_str) {
    const d = getDealInfo(g);
    const lowStar = d ? priceLowStarHtml(d) : '';
    return `<div class="deal-price-row flex items-start justify-end gap-1">${lowStar}${itadPriceBlockHtml(g, itad)}</div>`;
  }
  if (!g.price && g.discount_percent == null) return ' - ';
  const base = g.price || 'N/A';
  const cut = g.discount_percent || 0;
  const curTag = currencyMismatchTagForGame(g);
  if (cut > 0) {
    const bucket = cutBucketClass(cut);
    return `<span class="price-cut font-semibold ${bucket}">${escapeHtml(base)} (-${cut}%)${curTag}</span>`;
  }
  return `${escapeHtml(base)}${curTag}`;
}

function formatWishlistPrice(g) {
  const itad = getItadForGame(g);
  const hasItad = itad?.price != null || itad?.price_str;
  const nativeLine = nativePriceLineHtml(g);
  const d = getDealInfo(g);
  let crossLine = '';
  if (d?.crossStoreOffer) {
    const other = d.crossStoreOffer;
    const shop = d.shop || '';
    const base = other.price || (d.price != null ? formatMoney(d.price) : 'N/A');
    const cut = Number(d.cut) || 0;
    const inner = `<span class="price-cut font-semibold ${cutBucketClass(cut)}">${escapeHtml(base)} (-${cut}%)${currencyMismatchTagForGame(other)}</span>&nbsp;<span class="deal-price-shop text-[10px] text-slate-400" title="${escapeAttr(shop)}">@ ${escapeHtml(dealShopShort(shop) || shop)}</span>`;
    const line = `<span class="deal-price-line whitespace-nowrap">${inner}</span>`;
    const rawUrl = other.store_url ? affiliateUrl(other.store_url) : null;
    crossLine = isSafeHttpUrl(rawUrl)
      ? `<a href="${escapeAttr(rawUrl)}" target="_blank" rel="noopener" class="deal-price-link deal-price-native-link" title="Open this store listing">${line}</a>`
      : line;
  } else if (d?.crossStoreItad) {
    crossLine = itadPriceBlockHtml(g, d.crossStoreItad, { compactDrop: true });
  }
  if (!nativeLine && !hasItad && !crossLine) return ' - ';
  const lowStar = (hasItad || crossLine) && d ? priceLowStarHtml(d) : '';
  const itadBlock = hasItad ? itadPriceBlockHtml(g, itad, { compactDrop: true }) : '';
  return `<div class="deal-price-native deal-price-row flex items-start justify-end gap-1">${lowStar}<div class="deal-price-stack flex flex-col items-end leading-tight">${nativeLine}${crossLine}${itadBlock}</div></div>`;
}

export function formatPrice(g, opts = {}) {
  if (opts.wishlist) return formatWishlistPrice(g);
  return formatLibraryPrice(g);
}

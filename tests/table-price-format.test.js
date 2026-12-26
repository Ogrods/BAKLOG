import { beforeEach, describe, expect, it, vi } from 'vitest';

describe('formatPrice deal href gate', () => {
  beforeEach(() => {
    vi.resetModules();
  });

  it('renders https deal links and skips javascript: urls', async () => {
    vi.doMock('../js/deals.js', () => ({
      cutBucketClass: () => 'cut-hi',
      dealDroppedBadgeHtml: () => '',
      dealShopShort: (s) => s,
      getDealInfo: () => null,
      getItadForGame: () => ({
        price: 9.99,
        cut: 50,
        currency: 'USD',
        shop: 'Steam',
        url: 'javascript:alert(1)',
      }),
      getNativeDealInfo: () => null,
      itadPriceDropped: () => false,
      priceLowStarHtml: () => '',
    }));
    vi.doMock('../js/currency.js', () => ({
      formatMoney: (n) => `$${n}`,
      currencyMismatchTagForGame: () => '',
      displayCurrency: () => 'USD',
    }));
    const { formatPrice } = await import('../js/table-price-format.js');
    const bad = formatPrice({ id: 1 });
    expect(bad).not.toContain('<a ');
    expect(bad).toContain('$9.99');

    vi.resetModules();
    vi.doMock('../js/deals.js', () => ({
      cutBucketClass: () => 'cut-hi',
      dealDroppedBadgeHtml: () => '',
      dealShopShort: (s) => s,
      getDealInfo: () => null,
      getItadForGame: () => ({
        price: 4.99,
        cut: 10,
        currency: 'USD',
        shop: 'Steam',
        url: 'https://isthereanydeal.com/game/x/info/',
      }),
      getNativeDealInfo: () => null,
      itadPriceDropped: () => false,
      priceLowStarHtml: () => '',
    }));
    vi.doMock('../js/currency.js', () => ({
      formatMoney: (n) => `$${n}`,
      currencyMismatchTagForGame: () => '',
      displayCurrency: () => 'USD',
    }));
    const { formatPrice: formatPriceOk } = await import('../js/table-price-format.js');
    const good = formatPriceOk({ id: 2 });
    expect(good).toContain('<a href="https://isthereanydeal.com/game/x/info/"');
  });
});

describe('formatPrice wishlist native sale', () => {
  beforeEach(() => {
    vi.resetModules();
  });

  it('shows native discount beside a short ITAD shop and compact drop', async () => {
    vi.doMock('../js/deals.js', () => ({
      cutBucketClass: () => 'cut-hi',
      dealDroppedBadgeHtml: () => '↓ dropped',
      dealShopShort: () => 'GMG',
      getDealInfo: () => ({ price: 8, cut: 10, shop: 'GreenManGaming' }),
      getItadForGame: () => ({
        price: 8,
        cut: 10,
        currency: 'USD',
        shop: 'GreenManGaming',
        match: 'title',
        url: 'https://isthereanydeal.com/game/x/info/',
      }),
      getNativeDealInfo: () => ({ price: 12, cut: 50, shop: 'PlayStation' }),
      itadPriceDropped: () => true,
      priceLowStarHtml: () => '',
    }));
    vi.doMock('../js/currency.js', () => ({
      formatMoney: (n) => `$${n}`,
      currencyMismatchTagForGame: () => '',
      displayCurrency: () => 'USD',
    }));
    vi.doMock('../js/affiliate.js', () => ({
      affiliateUrl: (u) => u,
    }));
    const { formatPrice } = await import('../js/table-price-format.js');
    const html = formatPrice({
      store: 'wishlist',
      id: 'psn-1',
      wishlist_store: 'psn',
      price: '$12.00',
      discount_percent: 50,
      store_url: 'https://store.playstation.com/en-us/product/x',
    }, { wishlist: true });
    expect(html).toContain('deal-price-native');
    expect(html).toContain('$12.00 (-50%)');
    expect(html).toContain('PC @ GMG');
    expect(html).toContain('deal-badge-drop-compact');
    expect(html).not.toContain('↓ dropped');
    expect(html).toContain('https://store.playstation.com/en-us/product/x');
  });

  it('keeps the library cell ITAD-first without a native lead line', async () => {
    vi.doMock('../js/deals.js', () => ({
      cutBucketClass: () => 'cut-hi',
      dealDroppedBadgeHtml: () => '',
      dealShopShort: (s) => s,
      getDealInfo: () => null,
      getItadForGame: () => ({
        price: 9.99,
        cut: 50,
        currency: 'USD',
        shop: 'Steam',
        url: 'https://isthereanydeal.com/game/x/info/',
      }),
      getNativeDealInfo: () => ({ price: 19.99, cut: 20, shop: 'Steam' }),
      itadPriceDropped: () => false,
      priceLowStarHtml: () => '',
    }));
    vi.doMock('../js/currency.js', () => ({
      formatMoney: (n) => `$${n}`,
      currencyMismatchTagForGame: () => '',
      displayCurrency: () => 'USD',
    }));
    const { formatPrice } = await import('../js/table-price-format.js');
    const html = formatPrice({
      store: 'steam',
      id: 1,
      price: '$19.99',
      discount_percent: 20,
    });
    expect(html).not.toContain('deal-price-native');
    expect(html).toContain('$9.99');
    expect(html).not.toContain('$19.99 (-20%)');
  });
});

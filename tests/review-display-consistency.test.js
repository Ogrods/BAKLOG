import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import { state } from '../js/state.js';
import { reviewScoreHtml, reviewSourcesTitle } from '../js/game-core.js';
import { pickCardHtml, dealCardHtml } from '../js/picks-ui.js';
import { spotlightInnerHtml } from '../js/dashboard-spotlight.js';
import { renderDashboardPicksVersus } from '../js/dashboard-cards.js';
import { computeDashboardAggregates } from '../js/dashboard-charts.js';
import { buildMegaLibraryContext, buildInsightPool, buildMarqueeItems, renderMarqueeTrackInner } from '../js/dashboard-insights.js';
import { sponsoredTableRowHtml, sponsoredCoopPickRowHtml } from '../js/sponsored-deals.js';
import { TABLE_COLUMNS } from '../js/table-columns.js';

let saved;

function parse(html) {
  const el = document.createElement('div');
  el.innerHTML = html;
  return el;
}

function game(extra = {}) {
  return {
    store: 'gog',
    id: 'review-1',
    name: 'Review Game',
    library_image: 'https://example.com/cover.jpg',
    hltb_main_hours: 10,
    hltb_main: 10,
    ...extra,
  };
}

beforeEach(() => {
  saved = {
    prefs: state.prefs,
    allGames: state.allGames,
    personal: state.personal,
  };
  state.prefs = { ...state.prefs, mcScoreFallback: true };
  state.allGames = Array.from({ length: 20 }, (_, i) => ({
    store: 'steam', id: 100 + i, name: `Pair ${i}`,
    steam_review_percent: 90, steam_review_count: 200, metacritic_score: 82,
  }));
  state.personal = {};
  window._dataVersion = (window._dataVersion || 0) + 1;
});

afterEach(() => {
  Object.assign(state, saved);
  document.body.innerHTML = '';
  window._dataVersion = (window._dataVersion || 0) + 1;
});

const cases = [
  ['Steam', { steam_review_percent: 92, steam_review_count: 1200 }, true, '92%', 'Steam review: 92%'],
  ['Metacritic only', { metacritic_score: 85 }, true, '85 MC', 'Metacritic 85 (no Steam score)'],
  ['thin Steam', { steam_review_percent: 100, steam_review_count: 12, metacritic_score: 85 }, true, '85 MC', 'Metacritic 85 (Steam has only 12 reviews: 100%)'],
  ['disabled fallback', { metacritic_score: 85 }, false, '-', 'No review score'],
  ['thin Steam with fallback off', { steam_review_percent: 100, steam_review_count: 12, metacritic_score: 85 }, false, '100%', 'Steam review: 100%'],
  ['zero', { steam_review_percent: 0, steam_review_count: 120 }, true, '0%', 'Steam review: 0%'],
  ['missing', {}, true, '-', 'No review score'],
];

describe('consistent review displays', () => {
  it('names the combined column Steam/MC and keeps the separate MC column', () => {
    expect(TABLE_COLUMNS.find(c => c.id === 'steam').label).toBe('Steam/MC');
    expect(TABLE_COLUMNS.find(c => c.id === 'mc').label).toBe('MC');
  });

  it.each(cases)('%s shows the same score and source across views', (_name, extra, fallback, text, title) => {
    state.prefs.mcScoreFallback = fallback;
    const g = game(extra);
    for (const html of [reviewScoreHtml(g), pickCardHtml(g), spotlightInnerHtml(g)]) {
      const el = parse(html).querySelector('.review-score');
      expect(el).not.toBeNull();
      expect(el.textContent.replace(/\s+/g, '')).toBe(text.replace(/\s+/g, ''));
      expect(el.getAttribute('title')).toContain(title);
    }
    const deal = parse(dealCardHtml(g)).querySelector('.review-score');
    if (text === '-') {
      expect(deal).toBeNull();
    } else {
      expect(deal.textContent.replace(/\s+/g, '')).toBe(text.replace(/\s+/g, ''));
      expect(deal.getAttribute('title')).toContain(title);
    }
  });

  it('shows Metacritic and includes it in dashboard aggregates', () => {
    const steam = game({ id: 's', name: 'Steam Game', steam_review_percent: 81, steam_review_count: 500 });
    const mc = game({ id: 'm', name: 'Critic Game', metacritic_score: 85 });
    const games = [steam, mc];

    document.body.innerHTML = '<div id="dashVersusRated"></div><div id="dashVersusFast"></div>';
    renderDashboardPicksVersus(games);
    const versus = [...document.querySelectorAll('#dashVersusRated .review-score')];
    const mcVersus = versus.find(el => el.textContent.includes('MC'));
    expect(mcVersus.textContent).toContain('85');
    expect(mcVersus.title).toContain('Metacritic 85');

    const ctx = buildMegaLibraryContext(games);
    expect(ctx.rated).toHaveLength(2);
    const insights = buildInsightPool(games, undefined, ctx).map(e => typeof e === 'string' ? e : e.html).join('\n');
    expect(insights).toContain('Average review');
    expect(insights).toContain('87%');

    const marquee = parse(renderMarqueeTrackInner(buildMarqueeItems(games, undefined, ctx)));
    const top = [...marquee.querySelectorAll('.dash-marquee-item')]
      .find(el => el.querySelector('.dash-marquee-label')?.textContent === 'top-rated unplayed');
    expect(top.querySelector('.review-score').textContent).toContain('85');
    expect(top.title).toContain('Metacritic 85');
    const avg = [...marquee.querySelectorAll('.dash-marquee-item')]
      .find(el => el.querySelector('.dash-marquee-label')?.textContent === 'avg review score');
    expect(avg.title).toContain('Metacritic standing in');

    const agg = computeDashboardAggregates(games);
    expect(agg.ratedCount).toBe(2);
    expect(agg.avgRating).toBe(87);
    expect(agg.scatterPts.find(p => p.label === 'Critic Game')).toMatchObject({
      reviewLabel: '85 MC',
      reviewTitle: expect.stringContaining('Metacritic 85'),
    });

    state.prefs.mcScoreFallback = false;
    expect(computeDashboardAggregates(games).ratedCount).toBe(1);
    expect(buildMegaLibraryContext(games).rated).toHaveLength(1);
    expect(reviewSourcesTitle()).toContain('Steam reviews only');
    const off = parse(renderMarqueeTrackInner(buildMarqueeItems(games)));
    const offAvg = [...off.querySelectorAll('.dash-marquee-item')]
      .find(el => el.querySelector('.dash-marquee-label')?.textContent === 'avg review score');
    expect(offAvg.title).toContain('Steam reviews only');
  });

  it('uses authored sponsored scores and respects the fallback preference', () => {
    const mc = { id: 'ad-mc', title: 'Ad', metacritic_score: 85 };
    const steam = { id: 'ad-steam', title: 'Ad', steam_review_percent: 90, metacritic_score: 80 };
    const row = parse(`<table><tbody>${sponsoredTableRowHtml(mc)}</tbody></table>`);
    expect(row.querySelector('.col-steam').textContent).toContain('85');
    expect(row.querySelector('.col-steam .review-score').title).toBe('Metacritic 85 (no Steam score)');
    expect(parse(sponsoredCoopPickRowHtml(steam)).querySelector('.review-score').title).toBe('Steam review: 90%');

    state.prefs.mcScoreFallback = false;
    expect(parse(`<table><tbody>${sponsoredTableRowHtml(mc)}</tbody></table>`).querySelector('.col-steam .review-score')).toBeNull();
  });
});

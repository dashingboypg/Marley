// Pure helpers for the Meryl app. No React in here, so they can be tested with plain node.
// The money formulas here are the same ones as in formulas.py on the server (read its header for the maths).

export const FEE_RATE = 0.0002 * 1.18;      // 0.02% maker + 18% GST, per side, the same for every instrument (same as the bot)

export const num = (v, d = null) => {
  const x = typeof v === 'number' ? v : parseFloat(String(v ?? '').replace(/,/g, ''));
  return Number.isFinite(x) ? x : d;
};

const group = (txt) => txt.replace(/\B(?=(\d{3})+(?!\d))/g, ',');          // 1234567.5 -> 1,234,567.5 (digits before the dot only)
const fixed = (v, d) => { const [a, b] = Math.abs(v).toFixed(d).split('.'); return group(a) + (b ? '.' + b : ''); };

export const money = (x, d = 2) => {
  const v = num(x);
  if (v === null) return '-';
  return (v < 0 ? '-$' : '$') + fixed(v, d);
};

export const signed = (x, d = 2) => {
  const v = num(x);
  if (v === null) return '-';
  return (v >= 0 ? '+' : '-') + '$' + fixed(v, d);
};

// "2026-12-28" -> "Mon 28 Dec" (no time zones involved: the server already works in India time)
export const dayLabel = (iso) => {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(String(iso || ''));
  if (!m) return String(iso || '');
  const d = new Date(Date.UTC(+m[1], +m[2] - 1, +m[3]));
  return ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'][d.getUTCDay()] + ' ' + (+m[3]) + ' ' + ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'][+m[2] - 1];
};

export const px = (x) => {
  const v = num(x);
  if (v === null) return '-';
  return v >= 100 ? v.toFixed(2) : v.toFixed(v >= 1 ? 3 : 4).replace(/0+$/, '').replace(/\.$/, '.0');
};

// cost of one lot in USD at a price
export const lotValue = (price, contract, size = 1) => price * contract * size;

// margin needed for `lots` lots
export const marginFor = (lots, price, contract, leverage) =>
  leverage > 0 ? (lots * price * contract) / leverage : null;

// money one finished cycle (1 buy + 1 sell, one lot) earns after fees
export function cycleNet(counterStep, price, contract) {
  const gross = counterStep * contract;
  const fees = 2 * price * contract * FEE_RATE;
  return gross - fees;
}

// "free lots": lots whose cost has been paid back by profit
export function freeLots({ target, netProfit, price, contract, cycleProfit }) {
  const one = lotValue(price, contract);
  const need = Math.max(0, target * one);
  const have = Math.max(0, netProfit);
  const left = Math.max(0, need - have);
  const cyclesLeft = cycleProfit > 0 ? Math.ceil(left / cycleProfit) : null;
  return {
    oneLot: one,
    freeNow: one > 0 ? Math.floor(have / one) : 0,
    profitNeeded: need,
    profitLeft: left,
    cyclesLeft,
    percent: need > 0 ? Math.min(100, Math.round((100 * have) / need)) : 100,
  };
}

// What the ladder would show if the price moved straight to each level (no rebuying in between):
// lots whose sell price is reached are sold (profit/loss vs their cost); the rest are marked at that price.
export function ladderTable(lots, price, step, contract, up = 8, down = 8) {
  const rows = [];
  for (let k = up; k >= -down; k--) {
    const P = price + k * step;
    if (P <= 0) continue;
    let sold = 0, realised = 0, open = 0, unreal = 0;
    for (const [sell, cost] of lots) {
      if (sell <= P + 1e-9) { sold++; realised += (sell - cost) * contract; }
      else { open++; unreal += (P - cost) * contract; }
    }
    rows.push({ k, price: P, sold, open, realised, unreal, total: realised + unreal });
  }
  return rows;
}

// buy levels below the price on the bot's own lattice
export function buyLevels(price, anchor, step, count) {
  if (!(step > 0) || !(count > 0)) return [];
  const a = anchor ?? price;
  let p = a + Math.floor((price - a) / step + 1e-9) * step;
  if (p >= price - 1e-9) p -= step;
  const out = [];
  while (out.length < count && p > 0) { out.push(Math.round(p * 1e6) / 1e6); p -= step; }
  return out;
}

// risk for a bot: `held` and `avgCost` come from Delta when known, otherwise from the bot's record
export function risk({ held, avgCost, price, anchor, contract, leverage, maxPosition, step }) {
  const h = Math.max(0, held || 0);
  const wanted = Math.max(0, (maxPosition ?? 0) - h);
  const levels = step > 0 && wanted > 0 ? buyLevels(price, anchor, step, wanted) : [];
  const levelsValue = levels.reduce((sum, p) => sum + p * contract, 0);
  const marginNow = marginFor(h, price, contract, leverage);
  return {
    held: h, avgCost: h && avgCost ? avgCost : null,
    unreal: h && avgCost ? (price - avgCost) * h * contract : 0,
    levels, room: levels.length, wanted, capped: levels.length < wanted,
    lowestBuy: levels.length ? levels[levels.length - 1] : null,
    marginNow,
    marginFull: leverage > 0 ? (marginNow ?? 0) + levelsValue / leverage : null,
  };
}

// cost of the lots held at the moment they cost most (peakCost = their level prices added up, per lot of size 1)
export const capitalOf = ({ peakCost, contract, lotsPerLevel = 1 }) => peakCost * contract * lotsPerLevel;

// capital calculator (the money to keep: loss at the bottom + margin on the lots at their bottom value, plus a cushion): buy one lot at the top price and at every step down to the bottom price
export function calcCapital({ top, bottom, step, lotsPerLevel, contract, leverage, cushion = 0.1 }) {
  if (!(top >= bottom) || !(bottom > 0) || !(step > 0) || !(contract > 0)) return null;
  const levels = Math.floor((top - bottom) / step + 1e-9) + 1;
  const lots = levels * lotsPerLevel;
  const value = contract * lotsPerLevel * (levels * top - step * levels * (levels - 1) / 2);
  const paperLoss = contract * lotsPerLevel * (levels * (top - bottom) - step * levels * (levels - 1) / 2);
  const margin = leverage > 0 ? value / leverage : null;                       // locked when the lots are bought
  const atBottom = value - paperLoss;                                           // what those lots are worth if the price sits at the bottom
  // to ride down to the bottom the account must cover the loss taken, plus the margin on what is still held
  const keep = margin === null ? null : (paperLoss + atBottom / leverage) * (1 + cushion);
  return { levels, lots, value, paperLoss, margin, atBottom, keep, lowest: top - (levels - 1) * step };
}

// loss on today's price if the price had come down from Top: the lots at levels above it are held, each at a loss
export function paperLossAt({ top, step, levels, price, contract, lotsPerLevel = 1 }) {
  if (!(price > 0) || !(step > 0) || !(top > price) || !(levels > 0)) return { loss: 0, levels: 0, lots: 0 };
  const m = Math.min(levels, Math.ceil((top - price) / step - 1e-9));
  return { loss: contract * lotsPerLevel * (m * (top - price) - step * m * (m - 1) / 2), levels: m, lots: m * lotsPerLevel };
}

// days to finish `cyclesLeft` lot-cycles at the pace the grid showed over `days` (cycles counted for one lot per level)
export const daysAtPace = (cyclesLeft, gridCycles, days, lotsPerLevel = 1) =>
  gridCycles > 0 && days > 0 ? Math.ceil(cyclesLeft / (gridCycles / days * lotsPerLevel)) : null;

export function span(days) {
  if (days === null || days === undefined) return '';
  if (days < 2) return 'about a day';
  if (days < 60) return `about ${days} days`;
  if (days < 730) return `about ${Math.round(days / 30)} months`;
  return `about ${(days / 365).toFixed(1)} years`;
}

// held lots whose sell level is already at or below the price (they sell as soon as the bot runs)
export const dueNow = (lots, price) => (price ? lots.filter(([sell]) => sell <= price + 1e-9).length : 0);

// moves report -> cycles and gross earning per lot (a cycle is one move down and one move up)
export const ago = (sec) => {
  if (sec < 90) return 'just now';
  if (sec < 5400) return Math.round(sec / 60) + ' min';
  if (sec < 172800) return Math.round(sec / 3600) + ' h';
  return Math.round(sec / 86400) + ' d';
};

// the plan for a buy range: the whole range, or fewer levels if a max capital is set (blank = whole range).
// Buying goes down from the top, so the money decides where the bottom ends up.
export function planRange({ top, bottom, step, lotsPerLevel, contract, leverage, maxCapital, cushion = 0.1 }) {
  const full = calcCapital({ top, bottom, step, lotsPerLevel, contract, leverage, cushion });
  if (!full) return null;
  const at = (n) => calcCapital({ top, bottom: top - (n - 1) * step, step, lotsPerLevel, contract, leverage, cushion });
  if (!(maxCapital > 0) || full.keep === null || full.keep <= maxCapital) {
    return { ...full, bottomUsed: full.lowest, fullLevels: full.levels, limited: false, fits: true };
  }
  let lo = 0, hi = full.levels;                        // largest n with keep(n) <= maxCapital; keep grows with n
  while (lo < hi) {
    const mid = Math.ceil((lo + hi) / 2);
    const c = at(mid);
    if (c && c.keep <= maxCapital) lo = mid; else hi = mid - 1;
  }
  if (lo === 0) return { levels: 0, lots: 0, value: 0, paperLoss: 0, margin: 0, keep: 0, lowest: top, bottomUsed: top, fullLevels: full.levels, limited: true, fits: false, needForOne: at(1)?.keep ?? null };
  return { ...at(lo), bottomUsed: top - (lo - 1) * step, fullLevels: full.levels, limited: true, fits: true };
}

// money left after the other bots' possible needs and this plan
export const moneyLeft = ({ balance, reserve, keep }) => (balance === null || balance === undefined ? null : balance - (reserve || 0) - keep);

// profit if every level of the range is bought once and sold one step higher, after fees at the prices really traded:
// (counter = the distance up to the sell; blank or 0 = the step). The buy and sell prices of all levels add up to
// 2*N*Top - s*N*(N-1) + N*counter, which is 2*N*Top - s*N*(N-2) when the counter is the step
export function onePassNet({ top, step, levels, contract, lotsPerLevel = 1, counter }) {
  if (!(levels > 0) || !(step > 0)) return 0;
  const k = counter > 0 ? counter : step;
  const vol = 2 * levels * top - step * levels * (levels - 1) + levels * k;
  return lotsPerLevel * (levels * k * contract - vol * contract * FEE_RATE);
}

// estimated return in %: profit over the capital it needed (null when there is no capital)
export const returnPct = (profit, capital) => (capital > 0 ? Math.round((10000 * profit) / capital) / 100 : null);

// profit per day over the days of history really available
export const perDay = (profit, days) => (days > 0 ? profit / days : null);

// "30" -> "30 days", "365" -> "12 months"
export const periodName = (days) => ({ 1: '1 day', 7: '7 days', 14: '14 days', 30: '30 days', 90: '3 months', 180: '6 months', 365: '12 months' }[Number(days)] || `${days} days`);

// what the bot will have made when every lot it holds sells at its own sell price (after fees):
// banked profit now + for each held lot (sell - buy) x lot size, less the fees of its buy and its sell.
// lots = [[sellPrice, buyPrice], ...]
export function sellOutTotal({ net, lots, contract }) {
  if (net === null || net === undefined || !contract) return null;
  let gap = 0, vol = 0;
  for (const [sell, cost] of lots || []) { gap += sell - cost; vol += sell + cost; }
  return net + gap * contract - vol * contract * FEE_RATE;
}

// profit of `cycles` finished cycles whose buy and sell prices added up to `vol` (fees paid at the prices actually traded)
// each cycle earns the counter step (the step when there is none)
export const cyclesNet = ({ cycles, vol, lotsPerLevel, step, contract, counter }) =>
  lotsPerLevel * (cycles * (counter > 0 ? counter : step) * contract - vol * contract * FEE_RATE);

// ---- app update: the newest build is a GitHub release called "latest" whose notes say "build=<number>"
export const parseBuild = (text) => { const m = /build=(\d+)/.exec(String(text || '')); return m ? Number(m[1]) : null; };
// 'new' = a newer build exists, 'same' = this is it, 'unknown' = this copy does not know its build (or the release has no number)
export function updateState(current, notes) {
  const cur = parseBuild('build=' + current), latest = parseBuild(notes);
  if (cur === null || latest === null) return 'unknown';
  return latest > cur ? 'new' : 'same';
}

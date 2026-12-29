// Pure helpers for the Marley and Me app. No React in here, so they can be tested with plain node.

export const FEE_RATE = 0.0002 * 1.18;      // 0.02% maker + 18% GST, per side (same as the bot)

export const num = (v, d = null) => {
  const x = typeof v === 'number' ? v : parseFloat(String(v ?? '').replace(/,/g, ''));
  return Number.isFinite(x) ? x : d;
};

export const money = (x, d = 2) => {
  const v = num(x);
  if (v === null) return '-';
  const s = Math.abs(v).toFixed(d);
  return (v < 0 ? '-$' : '$') + s;
};

export const signed = (x, d = 2) => {
  const v = num(x);
  if (v === null) return '-';
  return (v >= 0 ? '+' : '-') + '$' + Math.abs(v).toFixed(d);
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

// the deepest a grid would have been bought: one lot per level from the high down to the low of the worst fall
export function maxExposure({ peak, trough, step, contract, lotsPerLevel = 1 }) {
  if (!(step > 0) || !(peak > trough)) return { lots: 0, capital: 0 };
  const n = Math.floor((peak - trough) / step + 1e-9);
  let lots = 0, capital = 0;
  for (let i = 1; i <= n; i++) {
    const p = peak - i * step;
    if (p <= 0) break;
    lots += lotsPerLevel; capital += p * contract * lotsPerLevel;
  }
  return { lots, capital };
}

// held lots whose sell level is already at or below the price (they sell as soon as the bot runs)
export const dueNow = (lots, price) => (price ? lots.filter(([sell]) => sell <= price + 1e-9).length : 0);

// moves report -> cycles and gross earning per lot (a cycle is one move down and one move up)
export function movesEarning(report, size, contract) {
  const cycles = Math.floor((report?.moves ?? 0) / 2);
  return { cycles, perLot: cycles * size * contract };
}

export const ago = (sec) => {
  if (sec < 90) return 'just now';
  if (sec < 5400) return Math.round(sec / 60) + ' min';
  if (sec < 172800) return Math.round(sec / 3600) + ' h';
  return Math.round(sec / 86400) + ' d';
};

export const bucketLabel = (t, per) => {
  const d = new Date((t + 19800) * 1000);          // India time
  const p = (n) => String(n).padStart(2, '0');
  if (per === 'day') return `${p(d.getUTCDate())}/${p(d.getUTCMonth() + 1)}`;
  return `${p(d.getUTCHours())}:${p(d.getUTCMinutes())}`;
};

import assert from 'node:assert/strict';
import { num, dayLabel, money, signed, px, cycleNet, freeLots, ladderTable, buyLevels, risk, capitalOf, calcCapital, planRange, moneyLeft, paperLossAt, onePassNet, returnPct, perDay, periodName, daysAtPace, span, dueNow, ago, marginFor, sellOutTotal, cyclesNet, FEE_RATE, parseBuild, updateState } from './app_logic.js';

assert.equal(num('1,234.5'), 1234.5); assert.equal(num('abc', 7), 7); assert.equal(num(null), null);
assert.equal(money(-3.456), '-$3.46'); assert.equal(signed(2), '+$2.00'); assert.equal(signed(-0.1), '-$0.10');
assert.equal(money(1234567.891), '$1,234,567.89'); assert.equal(money(999.5, 0), '$1,000'); assert.equal(signed(-12345.6), '-$12,345.60'); assert.equal(money(0), '$0.00');
assert.equal(dayLabel('2026-12-28'), 'Mon 28 Dec'); assert.equal(dayLabel('2027-01-01'), 'Fri 1 Jan'); assert.equal(dayLabel('x'), 'x');
assert.equal(px(39.375), '39.375'); assert.equal(px(120.5), '120.50'); assert.equal(px(2.26), '2.26');

// 1 lot SOXL: 0.1 contract, counter step 1, price 40: gross 0.10, fees 2*40*0.1*0.000236 = 0.001888
assert.ok(Math.abs(cycleNet(1, 40, 0.1) - (0.1 - 0.001888)) < 1e-9);
assert.equal(marginFor(100, 40, 0.1, 4), 100);
assert.equal(marginFor(10, 40, 0.1, 0), null);

// free lots: lot costs 4 USD at price 40; target 10 lots = 40 USD; profit so far 10 -> 2 free, 30 left, 30/0.098 -> 307 cycles
const f = freeLots({ target: 10, netProfit: 10, price: 40, contract: 0.1, cycleProfit: 0.098 });
assert.equal(f.freeNow, 2); assert.equal(f.profitNeeded, 40); assert.equal(f.profitLeft, 30);
assert.equal(f.cyclesLeft, Math.ceil(30 / 0.098)); assert.equal(f.percent, 25);
assert.equal(freeLots({ target: 1, netProfit: 99, price: 40, contract: 0.1, cycleProfit: 0.1 }).cyclesLeft, 0);
assert.equal(freeLots({ target: 1, netProfit: 0, price: 40, contract: 0.1, cycleProfit: 0 }).cyclesLeft, null);

// ladder: 3 lots bought at 38, sells at 37, 38, 39 with price 36; contract 0.1
const lots = [[37, 38], [38, 38], [39, 38]];
const t = ladderTable(lots, 36, 1, 0.1, 3, 1);
const at = (p) => t.find((r) => r.price === p);
assert.equal(at(36).sold, 0); assert.ok(Math.abs(at(36).unreal - (-2 * 3 * 0.1)) < 1e-9);
assert.equal(at(37).sold, 1); assert.ok(Math.abs(at(37).realised - (-0.1)) < 1e-9);   // sold at 37, cost 38: real loss
assert.equal(at(39).sold, 3); assert.ok(Math.abs(at(39).total - (-0.1 + 0 + 0.1)) < 1e-9);
assert.equal(t[0].k, 3); assert.equal(t[t.length - 1].k, -1);

// buy levels on a lattice: anchor 39.4, step 1, price 39.9 -> 39.4 first; price exactly on a level -> one below
assert.deepEqual(buyLevels(39.9, 39.4, 1, 3), [39.4, 38.4, 37.4]);
assert.deepEqual(buyLevels(39.4, 39.4, 1, 2), [38.4, 37.4]);
assert.deepEqual(buyLevels(36, 39.4, 1, 2), [35.4, 34.4]);
assert.deepEqual(buyLevels(5, 5, 2, 5), [3, 1]);                 // stops above zero
assert.deepEqual(buyLevels(40, null, 1, 2), [39, 38]);

const r = risk({ held: 3, avgCost: 38, price: 36, anchor: 39.4, contract: 0.1, leverage: 4.5, maxPosition: 10, step: 1 });
assert.equal(r.held, 3); assert.equal(r.room, 7); assert.equal(r.capped, false); assert.ok(Math.abs(r.lowestBuy - 29.4) < 1e-9);
assert.ok(Math.abs(r.avgCost - 38) < 1e-9); assert.ok(Math.abs(r.unreal - (-0.6)) < 1e-9);
// margin if full = margin on 3 held at 36 + each of the 7 levels at its own price
const lv = r.levels.reduce((x, p) => x + p * 0.1, 0);
assert.ok(Math.abs(r.marginFull - (3 * 36 * 0.1 / 4.5 + lv / 4.5)) < 1e-9);
// no negative prices: 100 lots at step 1 from 40 only fits 39 levels above zero
const big = risk({ held: 0, avgCost: null, price: 40.167, anchor: null, contract: 0.1, leverage: 4.5, maxPosition: 100, step: 1 });
assert.equal(big.room, 40); assert.equal(big.capped, true); assert.ok(big.lowestBuy > 0 && big.lowestBuy < 1.2);
assert.equal(risk({ held: 0, price: 36, contract: 0.1, leverage: 2, maxPosition: 0, step: 1 }).lowestBuy, null);
assert.equal(risk({ held: 5, avgCost: null, price: 36, contract: 0.1, leverage: 2, maxPosition: 5, step: 1 }).avgCost, null);

// capital held when 8 levels below 20 are bought (19..12), 0.1 per lot, 2 lots per level
assert.ok(Math.abs(capitalOf({ peakCost: 19 + 18 + 17 + 16 + 15 + 14 + 13 + 12, contract: 0.1, lotsPerLevel: 2 }) - (19 + 18 + 17 + 16 + 15 + 14 + 13 + 12) * 0.1 * 2) < 1e-9);
assert.equal(capitalOf({ peakCost: 0, contract: 0.1 }), 0);

// calculator: SOXLBUSD 100 down to 28.5 by 0.5, 1 lot, 0.1 contract, 4.5x -> 144 levels
const cc = calcCapital({ top: 100, bottom: 28.5, step: 0.5, lotsPerLevel: 1, contract: 0.1, leverage: 4.5 });
assert.equal(cc.levels, 144); assert.equal(cc.lots, 144);
assert.ok(Math.abs(cc.value - 925.2) < 1e-6); assert.ok(Math.abs(cc.paperLoss - 514.8) < 1e-6);
assert.ok(Math.abs(cc.margin - 925.2 / 4.5) < 1e-6); assert.ok(Math.abs(cc.atBottom - 410.4) < 1e-6); assert.ok(Math.abs(cc.keep - (514.8 + 410.4 / 4.5) * 1.1) < 1e-6);
// SNXXBUSD screenshot: 15 down to 2 by 0.3, contract 1, 1x -> 44 levels, lots worth 376.2 + keep (loss + value at the bottom) x 1.1
{ const s = calcCapital({ top: 15, bottom: 2, step: 0.3, lotsPerLevel: 1, contract: 1, leverage: 1 }); assert.equal(s.levels, 44); assert.ok(Math.abs(s.value - 376.2) < 1e-6); assert.ok(Math.abs(s.keep - (s.value) * 1.1) < 1e-6); }
assert.equal(cc.lowest, 28.5);
assert.equal(calcCapital({ top: 20, bottom: 30, step: 1, lotsPerLevel: 1, contract: 1, leverage: 1 }), null);
assert.equal(calcCapital({ top: 10, bottom: 5, step: 1, lotsPerLevel: 3, contract: 1, leverage: 0 }).keep, null);
assert.equal(calcCapital({ top: 10, bottom: 8.4, step: 1, lotsPerLevel: 1, contract: 1, leverage: 1 }).levels, 2);   // 10, 9 (8 is below 8.4... 8.4 > 8)

// plan range: whole range when no cap, a smaller range when the money runs out first
const pr = planRange({ top: 100, bottom: 28.5, step: 0.5, lotsPerLevel: 1, contract: 0.1, leverage: 4.5, maxCapital: 0 });
assert.equal(pr.levels, 144); assert.equal(pr.limited, false); assert.equal(pr.bottomUsed, 28.5);
const pr2 = planRange({ top: 100, bottom: 28.5, step: 0.5, lotsPerLevel: 1, contract: 0.1, leverage: 4.5, maxCapital: 300 });
assert.equal(pr2.limited, true); assert.ok(pr2.keep <= 300 && pr2.levels < 144 && pr2.levels > 0);
const more = calcCapital({ top: 100, bottom: 100 - pr2.levels * 0.5, step: 0.5, lotsPerLevel: 1, contract: 0.1, leverage: 4.5 });   // one more level
assert.ok(more.keep > 300);                                   // and one level more would not have fitted
assert.equal(pr2.bottomUsed, 100 - (pr2.levels - 1) * 0.5);
assert.equal(planRange({ top: 100, bottom: 28.5, step: 0.5, lotsPerLevel: 1, contract: 0.1, leverage: 4.5, maxCapital: 1 }).fits, false);
assert.equal(planRange({ top: 100, bottom: 28.5, step: 0.5, lotsPerLevel: 1, contract: 0.1, leverage: 4.5, maxCapital: 5000 }).limited, false);
assert.equal(calcCapital({ top: 10, bottom: 10, step: 1, lotsPerLevel: 2, contract: 1, leverage: 1 }).levels, 1);
assert.equal(moneyLeft({ balance: 500, reserve: 100, keep: 300 }), 100); assert.equal(moneyLeft({ balance: null, reserve: 0, keep: 5 }), null);
// one pass: every level bought once and sold one step higher, fees at the prices really traded (checked level by level)
{
  const brute = (top, step, n, c, L) => { let t = 0; for (let i = 0; i < n; i++) { const buy = top - i * step; t += L * (step * c - (buy + buy + step) * c * FEE_RATE); } return t; };
  for (const [top, step, n, c, L] of [[100, 1, 77, 0.1, 1], [18, 0.3, 31, 1, 1], [100, 0.5, 144, 0.1, 2], [10, 1, 1, 1, 1]]) {
    assert.ok(Math.abs(onePassNet({ top, step, levels: n, contract: c, lotsPerLevel: L }) - brute(top, step, n, c, L)) < 1e-9, `one pass ${top} ${step} ${n}`);
  }
  assert.ok(Math.abs(onePassNet({ top: 100, step: 1, levels: 77, contract: 0.1 }) - (7.7 - 9625 * 0.1 * FEE_RATE)) < 1e-9);   // 7.47 on your SOXL screen
  assert.equal(onePassNet({ top: 100, step: 1, levels: 0, contract: 0.1 }), 0);
}
// SOXL plan worked by hand: 100 down to 24, step 1, lot 0.1, 4.5x -> 77 levels, worth 477.4, loss 292.6, keep (292.6 + 184.8/4.5) * 1.1
{
  const c = calcCapital({ top: 100, bottom: 24, step: 1, lotsPerLevel: 1, contract: 0.1, leverage: 4.5 });
  assert.equal(c.levels, 77); assert.equal(c.lots, 77);
  assert.ok(Math.abs(c.value - 477.4) < 1e-9 && Math.abs(c.paperLoss - 292.6) < 1e-9 && Math.abs(c.atBottom - 184.8) < 1e-9);
  assert.ok(Math.abs(c.keep - (292.6 + 184.8 / 4.5) * 1.1) < 1e-9);
}
// paper loss at today's price: SOXL 100 down to 24, step 1, price 35.527 -> 65 lots above it, loss 211.07
{
  const r = paperLossAt({ top: 100, step: 1, levels: 77, price: 35.527, contract: 0.1, lotsPerLevel: 1 });
  assert.equal(r.levels, 65); assert.equal(r.lots, 65);
  let want = 0; for (let k = 0; k < 65; k++) want += (100 - k - 35.527) * 0.1;
  assert.ok(Math.abs(r.loss - want) < 1e-9 && Math.abs(r.loss - 211.0745) < 1e-3);
  assert.equal(paperLossAt({ top: 100, step: 1, levels: 77, price: 120, contract: 0.1 }).loss, 0);          // price above Top: nothing held
  assert.equal(paperLossAt({ top: 100, step: 1, levels: 10, price: 30, contract: 0.1 }).levels, 10);        // never more than the plan's levels
}
// return %, per day and the period names
assert.equal(returnPct(66.06, 183), 36.1); assert.equal(returnPct(88.54, 246), 35.99); assert.equal(returnPct(10, 0), null);
assert.equal(perDay(57.47, 30), 57.47 / 30); assert.equal(perDay(5, 0), null);
assert.equal(periodName('30'), '30 days'); assert.equal(periodName(365), '12 months'); assert.equal(periodName('1'), '1 day'); assert.equal(periodName('90'), '3 months');

assert.equal(daysAtPace(3600, 600, 30), 180); assert.equal(daysAtPace(3600, 600, 30, 2), 90); assert.equal(daysAtPace(10, 0, 30), null);
assert.equal(span(1), 'about a day'); assert.equal(span(45), 'about 45 days'); assert.equal(span(180), 'about 6 months'); assert.equal(span(900), 'about 2.5 years');
assert.equal(dueNow([[10, 9], [12, 9], [11, 9]], 11), 2);
assert.equal(dueNow([[10, 9]], null), 0);

assert.equal(ago(30), 'just now'); assert.equal(ago(600), '10 min'); assert.equal(ago(7200), '2 h'); assert.equal(ago(400000), '5 d');
// sells-out total: banked 10 + two held lots (buy 9 sell 10, buy 8 sell 9) at lot size 0.1, fees on both legs
{
  const want = 10 + 2 * 1 * 0.1 - (10 + 9 + 9 + 8) * 0.1 * FEE_RATE;
  assert.ok(Math.abs(sellOutTotal({ net: 10, lots: [[10, 9], [9, 8]], contract: 0.1 }) - want) < 1e-9);
  assert.equal(sellOutTotal({ net: 10, lots: [], contract: 0.1 }), 10);
  assert.equal(sellOutTotal({ net: null, lots: [], contract: 0.1 }), null);
  // fees at the prices really traded: 3 cycles of step 1, buy+sell prices adding to 591, lot size 0.1
  assert.ok(Math.abs(cyclesNet({ cycles: 3, vol: 591, lotsPerLevel: 1, step: 1, contract: 0.1 }) - (3 * 0.1 - 591 * 0.1 * FEE_RATE)) < 1e-9);
}
console.log('logic ok');

assert.equal(parseBuild('build=42'), 42);
assert.equal(parseBuild('x'), null);
assert.equal(updateState('41', 'build=42'), 'new');
assert.equal(updateState('42', 'build=42'), 'same');
assert.equal(updateState('43', 'build=42'), 'same');
assert.equal(updateState('__BUILD__', 'build=42'), 'unknown');
assert.equal(updateState('41', 'nothing'), 'unknown');
console.log('update ok');

// ---- counter step (sell distance different from the buy step)
{
  const top = 20, s = 0.1, n = 40, k = 1.0, c = 0.5;
  let vol = 0; for (let i = 0; i < n; i++) vol += 2 * (top - i * s) + k;
  assert.ok(Math.abs(onePassNet({ top, step: s, levels: n, contract: c, lotsPerLevel: 2, counter: k }) - 2 * (n * k * c - vol * c * FEE_RATE)) < 1e-9);
  assert.equal(onePassNet({ top, step: s, levels: n, contract: c }), onePassNet({ top, step: s, levels: n, contract: c, counter: s }));
  assert.equal(onePassNet({ top, step: s, levels: n, contract: c }), onePassNet({ top, step: s, levels: n, contract: c, counter: 0 }));
  assert.ok(Math.abs(cyclesNet({ cycles: 7, vol: 300, lotsPerLevel: 3, step: s, counter: k, contract: 2 }) - 3 * (7 * k * 2 - 300 * 2 * FEE_RATE)) < 1e-9);
  assert.equal(cyclesNet({ cycles: 7, vol: 300, lotsPerLevel: 3, step: s, contract: 2 }), cyclesNet({ cycles: 7, vol: 300, lotsPerLevel: 3, step: s, counter: s, contract: 2 }));
}

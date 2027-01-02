import React, { useState, useEffect } from 'react';
import { View, ScrollView } from 'react-native';
import { C, PAD } from './theme';
import { h, Card, Row, Label, T, Btn, Chip, Field, Msg, Gap } from './ui';
import { api, memo } from './api';
import InstrumentPicker, { loadInstruments } from './picker';
import { num, px } from './logic';

// Everything here is a count over past candles, never a forecast.
const pc = (x) => (x === null || x === undefined ? '-' : `${Math.round(100 * x)}%`);
const pc1 = (x) => (x === null || x === undefined ? '-' : `${(100 * x).toFixed(1)}%`);
const HZ = [['7', '7 days'], ['30', '30 days'], ['90', '90 days']];
const OLD = 'The server is out of date: update it (Account, Server, Update the server), then try again.';

function Lines({ rows }) {
  return h(View, null, rows.filter(Boolean).map((t, i) => h(T, { key: i, size: 14, style: { marginTop: 6 } }, t)));
}

function touchLine(name, side, s) {
  if (!s || !s.touch || !s.normal) return null;
  const t = s.touch, n = s.normal;
  return `${name} ${side}, ${t.cases} past touches: ${pc(t.bounce)} ${side === 'lower' ? 'were higher' : 'were lower'} after, against ${pc(n.bounce)} on a normal day; back to the middle within the window ${pc(t.reach_mid)} against ${pc(n.reach_mid)}.`;
}

export function Report({ d, hz, setHz, log }) {
  const an = d.analogues && d.analogues.ok ? d.analogues.horizons[hz] : null;
  const sim = an && an.similar, all = an && an.all;
  const reg = d.regime;
  const rec = d.record && d.record.ok ? d.record : null;
  return h(View, null,
    d.summary ? h(Card, { style: { borderWidth: 1, borderColor: d.summary.grid.label === 'Risky' ? C.red : d.summary.grid.label === 'Caution' ? C.amber : C.green } },
      h(Label, null, 'Summary'),
      d.summary.grid.label ? h(View, null,
        h(T, { bold: true, size: 20, color: d.summary.grid.label === 'Risky' ? C.red : d.summary.grid.label === 'Caution' ? C.amber : C.green, style: { marginTop: 4 } }, `Grid: ${d.summary.grid.label}`),
        h(Lines, { rows: d.summary.grid.reasons })) : null,
      d.summary.grid.needs.length ? h(T, { color: C.dim, size: 13, style: { marginTop: 6 } }, d.summary.grid.needs.join(' ')) : null,
      h(T, { bold: true, size: 17, style: { marginTop: 12 } }, `Direction: ${d.summary.lean.label}${d.summary.lean.confidence ? ` (${d.summary.lean.confidence} confidence)` : ''}`),
      h(Lines, { rows: d.summary.lean.for.length ? [...d.summary.lean.for.map((x) => '+ ' + x), d.summary.lean.reason] : [d.summary.lean.reason] }),
      d.summary.actions.length ? h(View, { style: { marginTop: 10 } }, h(Label, null, 'What you could do'), h(Lines, { rows: d.summary.actions })) : null,
      h(T, { color: C.dim, size: 12, style: { marginTop: 10 } }, 'A summary of the history below, not advice. You decide; nothing changes on its own.')) : null,

    d ? h(Card, null,
      h(Label, null, `${d.symbol} today`),
      h(Lines, { rows: [
        `Price ${px(d.price)}. History used: ${d.days} daily candles.`,
        reg && reg.label ? `Volatility is ${reg.label} (higher than ${reg.percentile}% of past days). A usual day moves about ${reg.daily_move_pct}%.` : null,
        d.ranges && d.ranges.ok ? `The last 30 days ranged ${px(d.ranges.now.low)} to ${px(d.ranges.now.high)} (${d.ranges.now.width_pct}% wide); price sits ${pc(d.ranges.now.position)} of the way up it. A usual 30-day range is ${d.ranges.width_pct.p50}%, a wide one ${d.ranges.width_pct.p90}%.` : null,
        d.ranges && d.ranges.ok ? `After a 30-day range, the next 30 days closed above it ${pc(d.ranges.after_30d.up)}, below it ${pc(d.ranges.after_30d.down)}, inside ${pc(d.ranges.after_30d.inside)} of the time (${d.ranges.cases} cases).` : null] })) : null,

    d && d.analogues && !d.analogues.ok ? h(Msg, null, d.analogues.reason || 'Not enough history.') : null,
    sim ? h(Card, null,
      h(Label, null, 'After days like today'),
      h(Row, { style: { flexWrap: 'wrap', marginTop: 6 } }, HZ.map(([k, t]) => h(Chip, { key: k, title: t, on: k === hz, onPress: () => setHz(k) }))),
      an.few ? h(T, { color: C.amber || C.dim, size: 12, style: { marginTop: 6 } }, `Only ${sim.cases} similar days: treat these as rough.`) : null,
      h(Lines, { rows: [
        `${sim.cases} similar past days (volatility, last week's move and distance below the recent high), against ${all.cases} days in all.`,
        `Price ${hz} days later: middle case ${pc1(sim.ret.p50)}, a bad case (1 in 10) ${pc1(sim.ret.p10)}, a good case ${pc1(sim.ret.p90)}. Higher in ${pc(sim.up_share)} of cases (${pc(all.up_share)} on any day).`,
        `Deepest dip on the way: usually ${pc1(sim.dip.p50)}, 1 in 10 worse than ${pc1(sim.dip.p10)}, worst ever ${pc1(sim.dip.worst)}.`,
        `Chance of dipping at least 5% / 10% / 20% / 30% within ${hz} days: ${pc(sim.drop['5'])} / ${pc(sim.drop['10'])} / ${pc(sim.drop['20'])} / ${pc(sim.drop['30'])} (any day: ${pc(all.drop['5'])} / ${pc(all.drop['10'])} / ${pc(all.drop['20'])} / ${pc(all.drop['30'])}).`,
        sim.reach_bottom !== undefined ? `Chance price touches your Bottom within ${hz} days: ${pc(sim.reach_bottom)} (${pc(all.reach_bottom)} on any day).` : null] })) : null,

    d && d.zones && d.zones.ok && d.zones.zones.length ? h(Card, null,
      h(Label, null, 'Support and resistance'),
      h(T, { color: C.dim, size: 12, style: { marginTop: 4 } }, 'Zones where swing highs and lows piled up. Held = price turned back, broke = it closed through within 3 days.'),
      h(Lines, { rows: d.zones.zones.map((z) => `${z.side === 'support' ? 'Support' : 'Resistance'} ${px(z.low)} to ${px(z.high)}: touched ${z.touches} times, held ${z.held}, broke ${z.broke}.`) })) : null,

    d && d.bollinger && d.bollinger.ok ? h(Card, null,
      h(Label, null, 'Bollinger bands (20 days, 2 deviations)'),
      h(Lines, { rows: [
        `Now ${d.bollinger.now.pos}; bands ${px(d.bollinger.now.lower)} / ${px(d.bollinger.now.middle)} / ${px(d.bollinger.now.upper)}.${d.bollinger.now.squeeze ? ' The bands are very narrow (a squeeze).' : ''}`,
        touchLine('Next 7 days after a touch of the', 'lower', d.bollinger.lower['7d']),
        touchLine('Next 7 days after a touch of the', 'upper', d.bollinger.upper['7d']),
        d.bollinger.squeeze ? `After a squeeze (${d.bollinger.squeeze.cases} cases) price moved ${pc1(d.bollinger.squeeze.median_move7)} in 7 days, against ${pc1(d.bollinger.squeeze.normal_move7)} normally.` : null] })) : null,

    d && d.nw && d.nw.ok ? h(Card, null,
      h(Label, null, 'Nadaraya-Watson envelope (no repainting)'),
      h(T, { color: C.dim, size: 12, style: { marginTop: 4 } }, 'Uses only candles up to each day, so it is slower and less flattering than the TradingView chart, which redraws the past.'),
      h(Lines, { rows: [
        `Now ${d.nw.now.pos}; envelope ${px(d.nw.now.lower)} / ${px(d.nw.now.middle)} / ${px(d.nw.now.upper)}.`,
        touchLine('Next 7 days after a touch of the', 'lower', d.nw.lower['7d']),
        touchLine('Next 7 days after a touch of the', 'upper', d.nw.upper['7d'])] })) : null,

    d && d.fit ? h(Card, null, h(Label, null, 'Your grid against the history'), h(Lines, { rows: d.fit })) : null,

    d && d.stress && d.stress.ok ? h(Card, null,
      h(Label, null, `Stress test: the worst ${d.stress.horizon}-day falls on record`),
      h(T, { color: C.dim, size: 12, style: { marginTop: 4 } }, `Each fall applied to today's price and your ${d.stress.levels}-level grid.`),
      h(Lines, { rows: d.stress.rows.map((r) => `A fall of ${r.fall_pct}% to ${px(r.price)}${r.below_bottom ? ' (below your Bottom)' : ''}: ${r.lots} lots held, paper loss ${r.loss}, keep at least ${r.keep}.${r.left !== undefined ? ` Money left ${r.left}${r.margin_ok ? '' : ': NOT enough margin for the lots held'}.` : ''}`) })) : null,

    d.events && d.events.ok ? h(Card, null,
      h(Label, null, 'Data releases and Fed decisions'),
      h(T, { color: C.dim, size: 12, style: { marginTop: 4 } }, `How much price moved on those days against a normal day (a normal day's range is ${d.events.normal_range_pct}%). It shows size, not direction: nobody knows the surprise in advance. Dates before 2026 may be a day off for the jobs report; CPI is exact only from 2026.`),
      h(Lines, { rows: [
        ...(d.events.upcoming || []).length ? ['Coming up: ' + d.events.upcoming.slice(0, 5).map((u) => `${u.name.split(' (')[0]} ${u.date.slice(5)} (${u.in_days === 0 ? 'today' : `in ${u.in_days} day${u.in_days === 1 ? '' : 's'}`})`).join(', ') + '.'] : [],
        ...Object.values(d.events.kinds).map((k) => k.range_x
          ? `${k.name}, ${k.cases} past days${k.few ? ' (few: rough)' : ''}: the day's range was usually ${k.range_x.p50}x a normal day, 1 in 10 over ${k.range_x.p90}x; wider than 1.5x in ${pc(k.wider_than_1_5x)} of them. The next day ${k.next_day_x}x. Median range ${k.median_range_pct}%${k.range_steps !== undefined ? ` (about ${k.range_steps} of your steps, a normal day ${k.normal_range_steps})` : ''}. Closed higher ${pc(k.up_share)}.`
          : `${k.name}: only ${k.cases} past days with dates, too few to say.`)] })) : null,

    d && d.gaps && d.gaps.ok ? h(Card, null,
      h(Label, null, 'Gaps (open against the previous close)'),
      h(Lines, { rows: [
        `A usual gap is ${d.gaps.median_pct}%, 1 in 20 is over ${d.gaps.p95_pct}%. Worst down ${d.gaps.worst_down_pct}%, worst up ${d.gaps.worst_up_pct}% (${d.gaps.days} days).`,
        d.gaps.step ? `In your steps: ${pc1(d.gaps.over_one_step)} of days gapped more than one step; 1 in 20 jumps over ${d.gaps.p95_steps} steps; the worst fall skipped ${d.gaps.worst_down_steps} steps at once.` : null] })) : null,

    d && d.best_step && d.best_step.ok ? h(Card, null,
      h(Label, null, `Step by the daily move (last ${d.best_step.days} days, hourly candles)`),
      h(T, { color: C.dim, size: 12, style: { marginTop: 4 } }, d.best_step.note),
      h(Lines, { rows: d.best_step.rows.map((r) => `Step ${r.step} (${r.times_daily_move} of a day's move): ${r.cycles} cycles, profit ${r.profit}, return ${r.return_pct === null ? '-' : r.return_pct + '%'}${r.step === d.best_step.best ? '  <- best' : ''}`) })) : null,

    rec ? h(Card, null,
      h(Label, null, 'Track record: how its odds fared (looking back)'),
      h(T, { color: C.dim, size: 12, style: { marginTop: 4 } }, `At each past point the engine used only the candles up to then and gave its ${rec.horizon}-day odds; this compares them with what happened.`),
      h(Lines, { rows: Object.values(rec.events).map((e) => `"${e.name}": ${e.cases} past calls, on the right side of 50% ${e.right} times (${pc(e.right_share)}). Miss score ${e.brier} against ${e.brier_normal_odds} for just quoting normal odds: ${e.better_than_normal ? 'better than normal odds' : 'NOT better than normal odds'}.`) }),
      Object.values(rec.events).map((e) => h(View, { key: e.name, style: { marginTop: 8 } },
        h(T, { color: C.dim, size: 12 }, `"${e.name}": when it said... it happened`),
        e.bins.map((b) => h(T, { key: b.from, size: 13 }, `said ${pc(b.said)} (${b.cases} times) -> happened ${pc(b.happened)}`))))) : null,
    d && d.record && !d.record.ok ? h(Msg, null, 'Track record: ' + (d.record.reason || 'not enough history')) : null,

    log ? h(Card, null,
      h(Label, null, 'Live record: odds this app really showed'),
      h(Lines, { rows: [
        log.scored ? `${log.scored} past outlooks have finished their 30 days${log.since ? ` (since ${log.since})` : ''}.` : `No outlook has finished its 30 days yet (${log.waiting || 0} waiting${log.since ? `, since ${log.since}` : ''}). One is saved per instrument per day when you open this screen.`,
        log.drop10 ? `"Falls 10% or more": on the right side of 50% ${log.drop10.right} of ${log.drop10.cases}; it said ${pc(log.drop10.said_avg)} on average, it happened ${pc(log.drop10.happened)}.` : null,
        log.lean ? `"Up lean" / "Down lean" calls: ${log.lean.right} of ${log.lean.cases} went the way it leaned.` : null,
        log.up ? `"Ends higher": right ${log.up.right} of ${log.up.cases}; said ${pc(log.up.said_avg)}, happened ${pc(log.up.happened)}.` : null] })) : null);
}

export function Outlook({ symbols, names }) {
  const [mine, setMine] = useState(symbols || []);
  const [symbol, setSymbol] = useState((symbols || [])[0] || 'SOXLBUSD');
  const [f, setF] = useState({ top: '', bottom: '', step: '', counter: '', lots: '1', lev: '', balance: '' });
  const [hz, setHz] = useState('30');
  const [data, setData] = useState(null);
  const [log, setLog] = useState(null);
  const [real, setReal] = useState(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState('');
  const set = (k, v) => setF((x) => ({ ...x, [k]: v }));

  useEffect(() => {
    (async () => {
      const own = [...(symbols || [])];
      for (const n of names || []) {
        try { const j = await api.info(n); if (j.symbol && !own.includes(j.symbol)) own.push(j.symbol); } catch (e) {}
      }
      try { await loadInstruments(); } catch (e) {}
      setMine(own);
    })();
  }, [(names || []).join(','), (symbols || []).join(',')]);

  async function run() {
    const sym = symbol.trim().toUpperCase();
    if (!sym) { setErr('Choose an instrument.'); return; }
    setBusy(true); setErr(''); setData(null); setReal(null);
    try {
      const j = await api.outlook({ symbol: sym, top: num(f.top), bottom: num(f.bottom), step: num(f.step), counter: num(f.counter), lots: Math.max(1, Math.round(num(f.lots, 1))), leverage: num(f.lev), balance: num(f.balance) });
      if (!j.analogues) throw new Error(OLD);
      setData(j);
      try { setLog(await api.outlookLog()); } catch (e) { setLog(null); }
    } catch (e) { setErr(e.message); } finally { setBusy(false); }
  }

  async function checkBot(n) {
    setBusy(true); setErr(''); setReal(null);
    try { setReal({ name: n, ...(await api.reality(n)) }); } catch (e) { setErr(e.message); } finally { setBusy(false); }
  }

  const d = data;

  return h(ScrollView, { style: { flex: 1 }, contentContainerStyle: { padding: PAD }, keyboardShouldPersistTaps: 'handled' },
    h(Card, null,
      h(Label, null, 'Outlook: what happened before'),
      h(T, { color: C.dim, size: 12, style: { marginTop: 4 } }, 'Counts over past candles, with the number of cases behind each. It is history, not a forecast.'),
      h(Gap, { n: 8 }),
      h(InstrumentPicker, { label: 'Instrument', value: symbol, mine, onChange: (v) => { setSymbol(v); setData(null); } }),
      h(T, { color: C.dim, size: 12, style: { marginBottom: 6 } }, 'Your grid (optional: fill it to get the Bottom odds, stress test and step notes)'),
      h(Row, null,
        h(View, { style: { flex: 1, marginRight: 8 } }, h(Field, { label: 'Top', value: f.top, onChangeText: (v) => set('top', v), keyboard: 'decimal-pad' })),
        h(View, { style: { flex: 1 } }, h(Field, { label: 'Bottom', value: f.bottom, onChangeText: (v) => set('bottom', v), keyboard: 'decimal-pad' }))),
      h(Row, null,
        h(View, { style: { flex: 1, marginRight: 8 } }, h(Field, { label: 'Step', value: f.step, onChangeText: (v) => set('step', v), keyboard: 'decimal-pad' })),
        h(View, { style: { flex: 1 } }, h(Field, { label: 'Counter step', value: f.counter, onChangeText: (v) => set('counter', v), keyboard: 'decimal-pad' }))),
      h(Row, null,
        h(View, { style: { flex: 1, marginRight: 8 } }, h(Field, { label: 'Lots per level', value: f.lots, onChangeText: (v) => set('lots', v), keyboard: 'numeric' })),
        h(View, { style: { flex: 1 } }, h(Field, { label: 'Leverage', value: f.lev, onChangeText: (v) => set('lev', v), keyboard: 'decimal-pad' }))),
      h(Field, { label: 'Money in the account (for the stress test)', value: f.balance, onChangeText: (v) => set('balance', v), keyboard: 'decimal-pad' }),
      h(Btn, { title: busy ? 'Looking back...' : 'Show the outlook', onPress: run, disabled: busy }),
      names && names.length ? h(View, null,
        h(Gap, { n: 10 }),
        h(T, { color: C.dim, size: 12, style: { marginBottom: 6 } }, 'Is a bot earning what its grid should? Replays its settings on past candles.'),
        h(Row, { style: { flexWrap: 'wrap' } }, names.map((n) => h(Chip, { key: n, title: n, on: real && real.name === n, onPress: () => checkBot(n) })))) : null),
    h(Msg, { kind: 'error' }, err),

    real && real.ok === false ? h(Msg, null, real.reason || 'No result.') : null,
    real && real.ok ? h(Card, null,
      h(Label, null, `${real.name}: real against replay, ${real.days} days from ${real.from}`),
      h(Lines, { rows: [
        `Real: ${real.real.cycles} cycles, profit ${real.real.profit}.`,
        `Replay of the same step on past candles: ${real.replay.cycles} cycles, profit ${real.replay.profit}.`,
        real.replay.cycles > 0 ? `The bot did ${pc(real.real.cycles / real.replay.cycles)} of the cycles the replay finds.` : null,
        real.note] })) : null,

    d ? h(Report, { d, hz, setHz, log }) : null,

    d ? h(T, { color: C.dim, size: 12, style: { marginTop: 4, marginBottom: 24 } }, 'All of this is what happened in the past. Markets change, so none of it is a promise.') : null);
}

export default Outlook;

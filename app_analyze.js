import React, { useState, useEffect } from 'react';
import { View, ScrollView } from 'react-native';
import { C, PAD } from './theme';
import { h, Card, Row, Label, Big, T, Btn, Chip, Field, Msg, Gap, Spin } from './ui';
import { api, memo } from './api';
import InstrumentPicker, { loadInstruments } from './picker';
import { num, money, px, cyclesNet, gridCapital, returnPct, periodName } from './logic';

const DAYS = [['1', '1'], ['7', '7'], ['14', '14'], ['30', '30'], ['90', '3 months'], ['180', '6 months'], ['365', '12 months']];
const CANDLES = [['3m', '3 min'], ['5m', '5 min'], ['15m', '15 min'], ['1h', 'Hour'], ['1d', 'Day']];

export default function Analyze({ symbols, names }) {
  const [mine, setMine] = useState(symbols || []);
  const [symbol, setSymbol] = useState(symbols[0] || 'SOXLBUSD');
  const [size, setSize] = useState('1');
  const [days, setDays] = useState('7');
  const [candle, setCandle] = useState('3m');
  const [bottom, setBottom] = useState('');
  const [mostLots, setMostLots] = useState('');
  const [lotSize, setLotSize] = useState('');
  const [orderSize, setOrderSize] = useState('1');
  const [rep, setRep] = useState(null);
  const [cmp, setCmp] = useState(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState('');

  // learn each bot's lot size from the server so the lot-size box is rarely needed
  useEffect(() => {
    (async () => {
      const own = [...(symbols || [])];
      for (const n of names || []) {
        try {
          const j = await api.info(n);
          if (j.symbol) { if (!own.includes(j.symbol)) own.push(j.symbol); if (j.contract_value) memo.contract[j.symbol] = j.contract_value; }
        } catch (e) {}
      }
      try { await loadInstruments(); } catch (e) {}
      setMine(own);
    })();
  }, [(names || []).join(','), (symbols || []).join(',')]);

  async function run() {
    const sym = symbol.trim().toUpperCase();
    const sz = num(size);
    if (!sym || !(sz > 0)) { setErr('Give a symbol and a move size above 0.'); return; }
    setBusy(true); setErr(''); setRep(null); setCmp(null);
    try { setRep(await api.moves(sym, sz, days, candle, num(bottom) > 0 ? num(bottom) : '', num(mostLots) > 0 ? Math.round(num(mostLots) / lots) || 1 : '')); } catch (e) { setErr(e.message); } finally { setBusy(false); }
  }

  // the same days and candles tried with a few other steps, so you can see which step returns most
  async function compare() {
    const sym2 = symbol.trim().toUpperCase();
    const base = num(size);
    if (!sym2 || !(base > 0)) { setErr('Give a symbol and a move size above 0.'); return; }
    if (!contract) { setErr('Fill in the lot size first.'); return; }
    setBusy(true); setErr(''); setCmp([]);
    try {
      const steps = [0.5, 0.75, 1, 1.5, 2].map((m) => Math.round(base * m * 1e6) / 1e6).filter((v, i, a2) => v > 0 && a2.indexOf(v) === i);
      const rows = [];
      for (const st of steps) {
        const r = await api.moves(sym2, st, days, candle, num(bottom) > 0 ? num(bottom) : '', num(mostLots) > 0 ? Math.round(num(mostLots) / lots) || 1 : '');
        const p = cyclesNet({ cycles: r.cycles, vol: r.cycle_vol, lotsPerLevel: lots, step: st, contract });
        const cap = gridCapital({ anchor: r.anchor, step: st, lots: r.max_lots, contract, lotsPerLevel: lots });
        rows.push({ step: st, cycles: r.cycles, profit: p, cap, ret: returnPct(p, cap) });
        setCmp([...rows]);
      }
    } catch (e2) { setErr(e2.message); } finally { setBusy(false); }
  }

  const sym = symbol.trim().toUpperCase();
  const known = memo.contract[sym] || null;
  const contract = known || num(lotSize) || null;
  const lots = Math.max(1, Math.round(num(orderSize, 1)));
  const e = rep && contract ? { cycles: rep.cycles } : null;
  const net = e ? cyclesNet({ cycles: e.cycles, vol: rep.cycle_vol, lotsPerLevel: lots, step: num(size), contract }) : null;
  const maxLots = rep ? rep.max_lots * lots : 0;
  const maxCap = rep && contract ? gridCapital({ anchor: rep.anchor, step: num(size), lots: rep.max_lots, contract, lotsPerLevel: lots }) : 0;
  const ret = e ? returnPct(net, maxCap) : null;
  const shortHist = rep && rep.history_days && rep.history_days < num(days) - 1 ? Math.max(1, Math.round(rep.history_days)) : 0;

  return h(ScrollView, { style: { flex: 1 }, contentContainerStyle: { padding: PAD }, keyboardShouldPersistTaps: 'handled' },
    h(Card, null,
      h(Label, null, 'Moves'),
      h(Gap, { n: 8 }),
      h(InstrumentPicker, { label: 'Instrument', value: symbol, mine, onChange: (v) => { setSymbol(v); setRep(null); } }),
      h(Field, { label: 'Move size (price units)', value: size, onChangeText: setSize, keyboard: 'decimal-pad' }),
      h(Field, { label: 'Lots per level (order size)', value: orderSize, onChangeText: setOrderSize, keyboard: 'numeric' }),
      h(Label, { style: { marginBottom: 6 } }, 'Days back'),
      h(Row, { style: { flexWrap: 'wrap' } }, DAYS.map(([d, t]) => h(Chip, { key: d, title: t, on: d === days, onPress: () => setDays(d) }))),
      h(Label, { style: { marginBottom: 6 } }, 'Candle size'),
      h(Row, { style: { flexWrap: 'wrap' } }, CANDLES.map(([k, t]) => h(Chip, { key: k, title: t, on: k === candle, onPress: () => setCandle(k) }))),
      h(Row, null,
        h(View, { style: { flex: 1, marginRight: 8 } }, h(Field, { label: 'Bottom price (optional)', value: bottom, onChangeText: setBottom, keyboard: 'decimal-pad' })),
        h(View, { style: { flex: 1 } }, h(Field, { label: 'Most lots (optional)', value: mostLots, onChangeText: setMostLots, keyboard: 'numeric' }))),
      known ? null : h(Field, { label: 'One lot = how much of the underlying? (SOXLBUSD: 0.1)', value: lotSize, onChangeText: setLotSize, keyboard: 'decimal-pad' }),
      h(Btn, { title: busy ? 'Counting...' : 'Count the moves', onPress: run, disabled: busy }),
      h(Gap, { n: 8 }),
      h(Btn, { title: 'Compare steps', kind: 'ghost', onPress: compare, disabled: busy })),
    h(Msg, { kind: 'error' }, err),
    cmp && cmp.length ? h(Card, null,
      h(Label, null, `Return by step, ${periodName(days)}`),
      h(Gap, { n: 6 }),
      h(Row, null, ['Step', 'Cycles', 'Profit', 'Return'].map((t) => h(View, { key: t, style: { flex: 1 } }, h(Label, null, t)))),
      cmp.map((r) => {
        const best = cmp.length > 1 && r.ret !== null && r.ret === Math.max(...cmp.map((x) => (x.ret === null ? -Infinity : x.ret)));
        return h(Row, { key: String(r.step), style: { marginTop: 6 } },
          h(View, { style: { flex: 1 } }, h(T, { bold: true }, String(r.step))),
          h(View, { style: { flex: 1 } }, h(T, null, String(r.cycles))),
          h(View, { style: { flex: 1 } }, h(T, { color: C.green }, money(r.profit, 2))),
          h(View, { style: { flex: 1 } }, h(T, { bold: true, color: best ? C.sky : undefined }, r.ret === null ? '-' : r.ret + '%')));
      }),
      h(T, { color: C.dim, size: 12, style: { marginTop: 8 } }, 'Same days, candles and limits for each step. The highest return is in blue. Past prices are a guide, not a promise.')) : null,
    busy ? h(Spin) : null,
    rep ? h(View, null,
      h(Card, null,
        h(Row, null,
          h(View, { style: { flex: 1 } }, h(Label, null, 'Moves'), h(Big, { color: C.sky }, String(rep.moves))),
          h(View, { style: { flex: 1 } }, h(Label, null, 'Range'), h(Big, { style: { fontSize: 22 } }, rep.range_pct === null ? '-' : rep.range_pct + '%'))),
        h(Gap, { n: 10 }),
        h(Row, null,
          h(View, { style: { flex: 1 } }, h(Label, null, 'Highest'), h(T, { bold: true, color: C.green }, px(rep.high))),
          h(View, { style: { flex: 1 } }, h(Label, null, 'Lowest'), h(T, { bold: true, color: C.red }, px(rep.low))),
          h(View, { style: { flex: 1 } }, h(Label, null, 'Start to end'), h(T, { bold: true }, `${px(rep.first)} to ${px(rep.last)}`)))),
      e ? h(Card, null,
        h(Row, null,
          h(View, { style: { flex: 1 } }, h(Label, null, 'Cycles'), h(Big, { style: { fontSize: 24 } }, String(e.cycles))),
          h(View, { style: { flex: 1 } }, h(Label, null, 'Est. profit'), h(Big, { color: C.green, style: { fontSize: 24 } }, money(net, 2)))),
        h(Gap, { n: 12 }),
        h(Row, null,
          h(View, { style: { flex: 1 } }, h(Label, null, 'Max lots'), h(T, { bold: true, size: 18 }, String(maxLots))),
          h(View, { style: { flex: 1 } }, h(Label, null, 'Max capital'), h(T, { bold: true, size: 18 }, money(maxCap, 0))),
          h(View, { style: { flex: 1 } }, h(Label, null, 'Held at end'), h(T, { bold: true, size: 18 }, String(rep.held_end * lots)))),
        ret === null ? null : h(T, { color: C.sky, bold: true, style: { marginTop: 10 } }, `Estimated return ${ret}% on max capital, ${periodName(days)}${shortHist ? `, only ${shortHist} day${shortHist === 1 ? '' : 's'} of history` : ''}`),
        rep.res === '1h' || rep.res === '1d' ? h(T, { color: C.dim, size: 12, style: { marginTop: 6 } }, 'Big candles hide the moves inside them, so this counts fewer cycles than really happen.') : null) :
        h(Card, null, h(Field, { label: 'One lot = how much of the underlying?', value: lotSize, onChangeText: setLotSize, keyboard: 'decimal-pad' })),
      null) : null);
}

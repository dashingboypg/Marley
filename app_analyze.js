import React, { useState, useEffect } from 'react';
import { View, ScrollView } from 'react-native';
import { C, PAD } from './theme';
import { h, Card, Row, Label, Big, T, Btn, Chip, Field, Msg, Gap, Spin } from './ui';
import { api, memo } from './api';
import InstrumentPicker, { loadInstruments } from './picker';
import { num, money, px, bucketLabel, cycleNet, cyclesNet, gridCapital } from './logic';

const DAYS = [['1', '1'], ['7', '7'], ['14', '14'], ['30', '30'], ['90', '3 months'], ['180', '6 months'], ['365', '12 months']];
const PERS = [['5m', '5 min'], ['15m', '15 min'], ['hour', 'Hour'], ['day', 'Day']];
const RES_NAME = { '1m': '1 min', '5m': '5 min', '15m': '15 min' };

export default function Analyze({ symbols, names }) {
  const [mine, setMine] = useState(symbols || []);
  const [symbol, setSymbol] = useState(symbols[0] || 'SOXLBUSD');
  const [size, setSize] = useState('1');
  const [days, setDays] = useState('7');
  const [per, setPer] = useState('day');
  const [lotSize, setLotSize] = useState('');
  const [orderSize, setOrderSize] = useState('1');
  const [rep, setRep] = useState(null);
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
    setBusy(true); setErr(''); setRep(null);
    try { setRep(await api.moves(sym, sz, days, per)); } catch (e) { setErr(e.message); } finally { setBusy(false); }
  }

  const sym = symbol.trim().toUpperCase();
  const known = memo.contract[sym] || null;
  const contract = known || num(lotSize) || null;
  const lots = Math.max(1, Math.round(num(orderSize, 1)));
  const e = rep && contract ? { cycles: rep.cycles } : null;
  const net = e ? (rep.cycle_vol !== undefined ? cyclesNet({ cycles: e.cycles, vol: rep.cycle_vol, lotsPerLevel: lots, step: num(size), contract }) : e.cycles * lots * cycleNet(num(size), rep.last, contract)) : null;
  const maxLots = rep ? rep.max_lots * lots : 0;
  const maxCap = rep && contract ? gridCapital({ anchor: rep.anchor, step: num(size), lots: rep.max_lots, contract, lotsPerLevel: lots }) : 0;
  const rows = rep ? rep.buckets.slice(-40) : [];
  const maxN = rows.reduce((m, r) => Math.max(m, r[1]), 1);

  return h(ScrollView, { style: { flex: 1 }, contentContainerStyle: { padding: PAD }, keyboardShouldPersistTaps: 'handled' },
    h(Card, null,
      h(Label, null, 'Moves'),
      h(Gap, { n: 8 }),
      h(InstrumentPicker, { label: 'Instrument', value: symbol, mine, onChange: (v) => { setSymbol(v); setRep(null); } }),
      h(Field, { label: 'Move size (price units)', value: size, onChangeText: setSize, keyboard: 'decimal-pad' }),
      h(Field, { label: 'Lots per level (order size)', value: orderSize, onChangeText: setOrderSize, keyboard: 'numeric' }),
      h(Label, { style: { marginBottom: 6 } }, 'Days back'),
      h(Row, { style: { flexWrap: 'wrap' } }, DAYS.map(([d, t]) => h(Chip, { key: d, title: t, on: d === days, onPress: () => setDays(d) }))),
      h(Label, { style: { marginBottom: 6 } }, 'Count per'),
      h(Row, { style: { flexWrap: 'wrap' } }, PERS.map(([k, t]) => h(Chip, { key: k, title: t, on: k === per, onPress: () => setPer(k) }))),
      known ? null : h(Field, { label: 'One lot = how much of the underlying? (SOXLBUSD: 0.1)', value: lotSize, onChangeText: setLotSize, keyboard: 'decimal-pad' }),
      h(Btn, { title: busy ? 'Counting...' : 'Count the moves', onPress: run, disabled: busy })),
    h(Msg, { kind: 'error' }, err),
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
          h(View, { style: { flex: 1 } }, h(Label, null, 'Lots worth at the peak'), h(T, { bold: true, size: 18 }, money(maxCap, 0))),
          h(View, { style: { flex: 1 } }, h(Label, null, 'Held at end'), h(T, { bold: true, size: 18 }, String(rep.held_end * lots)))),
        rep.res && rep.res !== '1m' ? h(T, { color: C.dim, size: 12, style: { marginTop: 10 } }, `Counted with ${RES_NAME[rep.res]} candles.`) : null) :
        h(Card, null, h(Field, { label: 'One lot = how much of the underlying?', value: lotSize, onChangeText: setLotSize, keyboard: 'decimal-pad' })),
      h(Card, null,
        h(Label, null, `Moves per ${PERS.find((p) => p[0] === per)[1].toLowerCase()}`),
        h(Gap, { n: 8 }),
        h(View, { style: { flexDirection: 'row', alignItems: 'flex-end', height: 110 } },
          rows.map((r, i) => h(View, { key: 'b' + i, style: { flex: 1, marginHorizontal: 1, height: Math.max(2, (r[1] / maxN) * 100), backgroundColor: C.blue, borderRadius: 2 } }))),
        rows.length ? h(Row, { style: { justifyContent: 'space-between', marginTop: 6 } },
          h(T, { color: C.dim, size: 11 }, bucketLabel(rows[0][0], per)), h(T, { color: C.dim, size: 11 }, bucketLabel(rows[rows.length - 1][0], per))) : null,
        )) : null);
}

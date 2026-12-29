import React, { useState, useEffect } from 'react';
import { View, ScrollView } from 'react-native';
import { C, PAD } from './theme';
import { h, Card, Row, Label, Big, T, Btn, Chip, Field, Msg, Gap, Spin } from './ui';
import { api, memo } from './api';
import InstrumentPicker, { loadInstruments } from './picker';
import { num, money, px, movesEarning, bucketLabel, cycleNet } from './logic';

const DAYS = ['1', '7', '14', '30'];
const PERS = [['1m', '1 min'], ['15m', '15 min'], ['hour', 'Hour'], ['day', 'Day']];

export default function Analyze({ symbols, names }) {
  const [, bump] = useState(0);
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
      for (const n of names || []) {
        try { const j = await api.info(n); if (j.symbol && j.contract_value) memo.contract[j.symbol] = j.contract_value; } catch (e) {}
      }
      try { await loadInstruments(); } catch (e) {}
      bump((x) => x + 1);
    })();
  }, [(names || []).join(',')]);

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
  const e = rep && contract ? movesEarning(rep, num(size), contract) : null;
  const lots = Math.max(1, Math.round(num(orderSize, 1)));
  const net = e ? e.cycles * lots * cycleNet(num(size), rep.last, contract) : null;
  const rows = rep ? rep.buckets.slice(-40) : [];
  const maxN = rows.reduce((m, r) => Math.max(m, r[1]), 1);

  return h(ScrollView, { style: { flex: 1 }, contentContainerStyle: { padding: PAD }, keyboardShouldPersistTaps: 'handled' },
    h(Card, null,
      h(Label, null, 'How much does it move?'),
      h(Gap, { n: 8 }),
      symbols.length ? h(Row, { style: { flexWrap: 'wrap' } }, symbols.map((s) => h(Chip, { key: s, title: s, on: s === sym, onPress: () => { setSymbol(s); setRep(null); } }))) : null,
      h(InstrumentPicker, { label: 'Instrument', value: symbol, onChange: (v) => { setSymbol(v); setRep(null); } }),
      h(Field, { label: 'Move size (price units)', value: size, onChangeText: setSize, keyboard: 'decimal-pad' }),
      h(Field, { label: 'Lots per level (order size)', value: orderSize, onChangeText: setOrderSize, keyboard: 'numeric' }),
      h(Label, { style: { marginBottom: 6 } }, 'Days back'),
      h(Row, null, DAYS.map((d) => h(Chip, { key: d, title: d, on: d === days, onPress: () => setDays(d) }))),
      h(Label, { style: { marginBottom: 6 } }, 'Count per'),
      h(Row, { style: { flexWrap: 'wrap' } }, PERS.map(([k, t]) => h(Chip, { key: k, title: t, on: k === per, onPress: () => setPer(k) }))),
      known
        ? h(T, { color: C.dim, size: 13, style: { marginBottom: 10 } }, `One lot of ${sym} = ${known} of the underlying (from Delta).`)
        : h(Field, { label: 'One lot = how much of the underlying? (SOXLBUSD: 0.1)', value: lotSize, onChangeText: setLotSize, keyboard: 'decimal-pad' }),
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
          h(View, { style: { flex: 1 } }, h(Label, null, 'Start to end'), h(T, { bold: true }, `${px(rep.first)} to ${px(rep.last)}`))),
        h(Gap, { n: 10 }),
        e ? h(View, null,
          h(T, null, `A grid with this step would have finished about ${e.cycles} cycles in these ${rep.days} days (a cycle is one move down plus one move up, one buy and one sell).`),
          h(T, { color: C.green, bold: true, style: { marginTop: 4 } }, `Whole grid at ${lots} lot${lots === 1 ? '' : 's'} per level: about ${money(net, 2)} after fees (${money(e.perLot * lots, 2)} before fees).`),
          h(T, { color: C.dim, size: 12, style: { marginTop: 4 } }, 'A rough guide for the whole grid, not per lot. It assumes a lot was ready at every level, so a Max Position cap would earn less. Funding and lots still held are not counted.'))
          : h(T, { color: C.dim, size: 13 }, 'Add the lot size to see the estimated earning.')),
      h(Card, null,
        h(Label, null, `Moves per ${PERS.find((p) => p[0] === per)[1].toLowerCase()}`),
        h(Gap, { n: 8 }),
        h(View, { style: { flexDirection: 'row', alignItems: 'flex-end', height: 110 } },
          rows.map((r, i) => h(View, { key: 'b' + i, style: { flex: 1, marginHorizontal: 1, height: Math.max(2, (r[1] / maxN) * 100), backgroundColor: C.blue, borderRadius: 2 } }))),
        rows.length ? h(Row, { style: { justifyContent: 'space-between', marginTop: 6 } },
          h(T, { color: C.dim, size: 11 }, bucketLabel(rows[0][0], per)), h(T, { color: C.dim, size: 11 }, bucketLabel(rows[rows.length - 1][0], per))) : null,
        h(T, { color: C.dim, size: 12, style: { marginTop: 6 } }, `Showing the last ${rows.length} of ${rep.buckets.length}.`))) : null);
}

import React, { useState } from 'react';
import { View, ScrollView } from 'react-native';
import { C, PAD } from './theme';
import { h, Card, Row, Label, Big, T, Btn, Chip, Field, Msg, Gap, Spin } from './ui';
import { api, memo } from './api';
import { num, money, px, movesEarning, bucketLabel } from './logic';

const DAYS = ['1', '7', '14', '30'];
const PERS = [['1m', '1 min'], ['15m', '15 min'], ['hour', 'Hour'], ['day', 'Day']];

export default function Analyze({ symbols }) {
  const [symbol, setSymbol] = useState(symbols[0] || 'SOXLBUSD');
  const [size, setSize] = useState('1');
  const [days, setDays] = useState('7');
  const [per, setPer] = useState('day');
  const [lotSize, setLotSize] = useState('');
  const [rep, setRep] = useState(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState('');

  async function run() {
    const sym = symbol.trim().toUpperCase();
    const sz = num(size);
    if (!sym || !(sz > 0)) { setErr('Give a symbol and a move size above 0.'); return; }
    setBusy(true); setErr(''); setRep(null);
    try { setRep(await api.moves(sym, sz, days, per)); } catch (e) { setErr(e.message); } finally { setBusy(false); }
  }

  const sym = symbol.trim().toUpperCase();
  const contract = num(lotSize) || memo.contract[sym] || null;
  const e = rep && contract ? movesEarning(rep, num(size), contract) : null;
  const rows = rep ? rep.buckets.slice(-40) : [];
  const maxN = rows.reduce((m, r) => Math.max(m, r[1]), 1);

  return h(ScrollView, { style: { flex: 1 }, contentContainerStyle: { padding: PAD }, keyboardShouldPersistTaps: 'handled' },
    h(Card, null,
      h(Label, null, 'How much does it move?'),
      h(Gap, { n: 8 }),
      symbols.length ? h(Row, { style: { flexWrap: 'wrap' } }, symbols.map((s) => h(Chip, { key: s, title: s, on: s === sym, onPress: () => setSymbol(s) }))) : null,
      h(Field, { label: 'Instrument', value: symbol, onChangeText: setSymbol, autoCap: 'characters' }),
      h(Field, { label: 'Move size (price units)', value: size, onChangeText: setSize, keyboard: 'decimal-pad' }),
      h(Label, { style: { marginBottom: 6 } }, 'Days back'),
      h(Row, null, DAYS.map((d) => h(Chip, { key: d, title: d, on: d === days, onPress: () => setDays(d) }))),
      h(Label, { style: { marginBottom: 6 } }, 'Count per'),
      h(Row, { style: { flexWrap: 'wrap' } }, PERS.map(([k, t]) => h(Chip, { key: k, title: t, on: k === per, onPress: () => setPer(k) }))),
      h(Field, { label: 'Lot size in the underlying (optional, e.g. 0.1)', value: lotSize, onChangeText: setLotSize, keyboard: 'decimal-pad', placeholder: memo.contract[sym] ? String(memo.contract[sym]) : '' }),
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
          h(T, null, `A grid with this step would have finished about ${e.cycles} cycles (one move down plus one up).`),
          h(T, { color: C.green, bold: true, style: { marginTop: 4 } }, `About ${money(e.perLot, 2)} per lot before fees.`),
          h(T, { color: C.dim, size: 12, style: { marginTop: 4 } }, 'A rough guide: it counts every move, assumes a lot was ready at each level, and ignores fees and funding.'))
          : h(T, { color: C.dim, size: 13 }, 'Add the lot size (or open that bot once on the Bot screen) to see the earning per lot.')),
      h(Card, null,
        h(Label, null, `Moves per ${PERS.find((p) => p[0] === per)[1].toLowerCase()}`),
        h(Gap, { n: 8 }),
        h(View, { style: { flexDirection: 'row', alignItems: 'flex-end', height: 110 } },
          rows.map((r, i) => h(View, { key: 'b' + i, style: { flex: 1, marginHorizontal: 1, height: Math.max(2, (r[1] / maxN) * 100), backgroundColor: C.blue, borderRadius: 2 } }))),
        rows.length ? h(Row, { style: { justifyContent: 'space-between', marginTop: 6 } },
          h(T, { color: C.dim, size: 11 }, bucketLabel(rows[0][0], per)), h(T, { color: C.dim, size: 11 }, bucketLabel(rows[rows.length - 1][0], per))) : null,
        h(T, { color: C.dim, size: 12, style: { marginTop: 6 } }, `Showing the last ${rows.length} of ${rep.buckets.length}.`))) : null);
}

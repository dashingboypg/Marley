import React, { useState, useEffect, useCallback } from 'react';
import { ScrollView, Alert, View } from 'react-native';
import { C, PAD } from './theme';
import { h, Card, Row, Label, T, Btn, Chip, Field, Msg, Gap, Spin } from './ui';
import { api } from './api';
import InstrumentPicker from './picker';
import { money, px } from './logic';

const BLANK = { a: '', b: '', step: '', lots: '1' };
const side = (kind, f) => (f.a === '' && f.b === '' && f.step === '') ? {} :
  kind === 'buy' ? { top: f.a, bottom: f.b, step: f.step, lots: f.lots } : { from: f.a, to: f.b, step: f.step, lots: f.lots };

export default function Once({ names }) {
  const [name, setName] = useState(names[0] || '');
  const [st, setSt] = useState(null);
  const [buy, setBuy] = useState(BLANK);
  const [sell, setSell] = useState(BLANK);
  const [round, setRound] = useState('0.2');
  const [sym, setSym] = useState('');                       // blank = the bot's own instrument
  const [lev, setLev] = useState('');
  const [pv, setPv] = useState(null);                         // preview of the orders, nothing sent yet
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState('');
  const [ok, setOk] = useState('');

  const load = useCallback(async () => {
    if (!name) return;
    try { const j = await api.onceState(name, sym, lev); setSt(j); setErr(''); } catch (e) { setSt(null); setErr(e.message); }
  }, [name, sym, lev]);
  useEffect(() => { setPv(null); setOk(''); load(); }, [load]);
  useEffect(() => { setSym(''); setLev(''); }, [name]);

  const body = () => ({ buy: side('buy', buy), sell: side('sell', sell), round, symbol: sym, leverage: lev });
  const edit = (set, k) => (v) => { set((o) => ({ ...o, [k]: v })); setPv(null); setOk(''); };

  const preview = async () => {
    setBusy(true); setErr(''); setOk('');
    try { setPv(await api.oncePreview(name, body())); } catch (e) { setErr(e.message); setPv(null); } finally { setBusy(false); }
  };
  const place = () => {
    Alert.alert('Place these orders?', `${pv.orders} orders on ${pv.symbol}, placed once on Delta. Nothing will re-place them when they fill.`, [
      { text: 'No' },
      { text: 'Place', onPress: async () => {
        setBusy(true); setErr('');
        try {
          const r = await api.oncePlace(name, body());
          const bad = (r.failed || []).length;
          setOk(`${r.placed} of ${r.wanted} orders placed.` + (bad ? ` ${bad} refused (${r.failed[0].why}).` : '') + (r.stopped_early ? ' Stopped early after repeated refusals.' : ''));
          setPv(null); await load();
        } catch (e) { setErr(e.message); } finally { setBusy(false); }
      } }]);
  };
  const cancelAll = () => {
    Alert.alert('Cancel one-time orders?', 'Only the orders placed from this screen are cancelled. The bots\' orders are not touched.', [
      { text: 'No' },
      { text: 'Cancel them', style: 'destructive', onPress: async () => {
        setBusy(true); setErr('');
        try { const r = await api.onceCancel(name, { symbol: sym }); setOk(`${r.cancelled} cancelled` + (r.failed ? `, ${r.failed} could not be.` : '.')); await load(); }
        catch (e) { setErr(e.message); } finally { setBusy(false); }
      } }]);
  };

  const ladder = (title, kind, f, set) => h(Card, { style: { marginBottom: 12 } },
    h(T, { bold: true }, title),
    h(T, { color: C.dim, size: 12, style: { marginBottom: 8 } }, kind === 'buy' ? 'Limit buys, from Top down to Bottom.' : 'Reduce-only sells of lots you already hold, from From up to To.'),
    h(Row, null,
      h(View, { style: { flex: 1, marginRight: 8 } }, h(Field, { label: kind === 'buy' ? 'Top' : 'From', value: f.a, onChangeText: edit(set, 'a'), keyboard: 'decimal-pad' })),
      h(View, { style: { flex: 1 } }, h(Field, { label: kind === 'buy' ? 'Bottom' : 'To', value: f.b, onChangeText: edit(set, 'b'), keyboard: 'decimal-pad' }))),
    h(Row, null,
      h(View, { style: { flex: 1, marginRight: 8 } }, h(Field, { label: 'Step', value: f.step, onChangeText: edit(set, 'step'), keyboard: 'decimal-pad' })),
      h(View, { style: { flex: 1 } }, h(Field, { label: 'Lots per level', value: f.lots, onChangeText: edit(set, 'lots'), keyboard: 'number-pad' }))));

  const mine = (st && st.mine) || [];
  return h(ScrollView, { style: { flex: 1 }, contentContainerStyle: { padding: PAD }, keyboardShouldPersistTaps: 'handled' },
    h(T, { color: C.dim, size: 13, style: { marginBottom: 10 } }, 'Puts orders on Delta once and leaves them. No bot, nothing is bought or sold again afterwards.'),
    names.length > 1 ? h(Row, { style: { flexWrap: 'wrap', marginBottom: 10 } }, names.map((n) => h(Chip, { key: n, title: n, on: n === name, onPress: () => setName(n) }))) : null,
    h(Msg, { kind: 'error' }, err),
    h(Msg, { kind: 'ok' }, ok),
    !st && !err ? h(Spin) : null,
    st ? h(Card, { style: { marginBottom: 12 } },
      h(T, { bold: true }, st.symbol + '  ' + px(st.price)),
      h(T, { color: C.dim, size: 13 }, `Holding ${st.position == null ? '?' : st.position} lots, ${st.open_sell_lots} already on sale. Free margin ${st.free_margin == null ? '?' : money(st.free_margin)}.`),
      st.blocked ? h(Msg, null, 'A bot is running on this instrument. Stop it first, then come back.') : null) : null,
    st ? h(View, { style: { marginBottom: 12 } },
      h(InstrumentPicker, { label: 'Instrument', value: sym || st.symbol, onChange: (v) => { setSym(v); setPv(null); setOk(''); }, mine: [st.symbol] }),
      sym && sym !== st.symbol ? h(Field, { label: 'Leverage (for the margin numbers)', value: lev, onChangeText: (v) => { setLev(v); setPv(null); }, keyboard: 'decimal-pad' }) : null) : null,
    ladder('Buy ladder', 'buy', buy, setBuy),
    ladder('Sell ladder', 'sell', sell, setSell),
    h(Field, { label: 'Round prices to', value: round, onChangeText: (v) => { setRound(v); setPv(null); }, keyboard: 'decimal-pad' }),
    h(Btn, { title: 'Preview', onPress: preview, disabled: busy || !st }),
    pv ? h(Card, { style: { marginTop: 12 } },
      h(T, { bold: true }, `${pv.symbol}  current price ${px(pv.price)}`),
      h(T, { bold: true, style: { marginTop: 4 } }, `${pv.orders} orders (${pv.buy_lots} lots buy, ${pv.sell_lots} lots sell)`),
      h(T, { color: C.dim, size: 13 }, `Prices rounded to ${pv.unit}. Buys need about ${money(pv.margin)} margin.`),
      pv.risk === undefined ? h(Msg, null, 'The paper loss and Keep at least need the newest server. Update the server (Account > Server) and look again.') : null,
      pv.risk && pv.risk.bottom !== null ? h(View, { style: { marginTop: 8 } },
        h(Label, null, 'If the price falls to ' + px(pv.risk.bottom) + ' with every buy filled'),
        h(Row, { style: { justifyContent: 'space-between' } }, h(T, { size: 13 }, 'Paper loss at Bottom' + (pv.risk.lots > pv.buy_lots ? ' (with your lots)' : '')), h(T, { size: 13, bold: true }, money(pv.risk.loss))),
        h(Row, { style: { justifyContent: 'space-between' } }, h(T, { size: 13 }, 'Keep at least (loss + margin + 10%)'), h(T, { size: 13, bold: true }, money(pv.risk.keep))),
        h(Row, { style: { justifyContent: 'space-between' } }, h(T, { size: 13 }, 'Free margin now'),
          h(T, { size: 13, bold: true, color: pv.risk.free == null ? C.dim : pv.risk.short ? C.red : C.green }, pv.risk.free == null ? '?' : money(pv.risk.free))),
        pv.risk.short ? h(T, { size: 12, color: C.red }, 'Short by ' + money(pv.risk.shortfall) + ' to ride down to the bottom.') : null) : null,
      (pv.notes || []).map((n, i) => h(T, { key: 'n' + i, color: C.dim, size: 12, style: { marginTop: 4 } }, n)),
      (pv.errors || []).map((n, i) => h(Msg, { key: 'e' + i, kind: 'error' }, n)),
      pv.buys.length ? h(View, { style: { marginTop: 8 } }, h(Label, null, 'Buys'), h(T, { size: 13 }, pv.buys.map(([p, q]) => px(p) + (q > 1 ? ' x' + q : '')).join('   '))) : null,
      pv.sells.length ? h(View, { style: { marginTop: 8 } }, h(Label, null, 'Sells (reduce-only)'), h(T, { size: 13 }, pv.sells.map(([p, q]) => px(p) + (q > 1 ? ' x' + q : '')).join('   '))) : null,
      pv.ok ? h(Btn, { title: 'Place ' + pv.orders + ' orders', kind: 'good', onPress: place, disabled: busy, style: { marginTop: 12 } }) : null) : null,
    h(Card, { style: { marginTop: 16 } },
      h(T, { bold: true }, 'Your one-time orders on Delta'),
      mine.length === 0 ? h(T, { color: C.dim, size: 13 }, 'None open.') : h(T, { size: 13 }, mine.map((o) => (o.side === 'buy' ? 'B ' : 'S ') + px(o.price) + (o.lots > 1 ? ' x' + o.lots : '')).join('   ')),
      mine.length ? h(Btn, { title: 'Cancel these ' + mine.length + ' orders', kind: 'danger', onPress: cancelAll, disabled: busy, style: { marginTop: 10 } }) : null),
    h(Gap, { n: 24 }));
}

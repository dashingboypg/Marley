import React, { useState, useEffect, useCallback, useRef } from 'react';
import { View, ScrollView, RefreshControl, Alert } from 'react-native';
import { C, PAD } from './theme';
import { h, Card, Row, Label, Big, T, Btn, Chip, Field, Msg, Gap, Dot, Progress, Spin, usePoll } from './ui';
import { api, memo } from './api';
import InstrumentPicker from './picker';
import DailyCard from './daily';
import { num, money, signed, px, cycleNet, sellOutTotal, freeLots, buyLevels, risk, dueNow, calcCapital, daysAtPace, span } from './logic';

const FIELDS = [
  ['Step', 'Buy step (price gap between lots)', 'Each lot is bought this far below the last one.'],
  ['Counter_Step', 'Sell step (blank = same as buy step)', 'Each lot sells this far above where it was bought.'],
  ['Order_Size', 'Order size (lots per level)', 'How many lots are bought at each level.'],
  ['Max_Position', 'Max position (lots)', 'The most lots the bot may hold. This is the only size limit.'],
  ['Leverage', 'Leverage', 'Used here to show margin needs. Set the same leverage on Delta.'],
  ['Max_Open_Orders', 'Max open orders', 'Delta allows only so many open orders at once.'],
  ['Order_Range_Pct', 'Buy range % (0 = all)', 'Buys are placed only within this % below the price. Sells are never cut: every lot you hold keeps its sell on Delta. Empty means 10.'],
  ['Floor_Price', 'Floor price (blank = none)', 'The bot never buys below this price.'],
  ['Stop_After_Lots', 'Stop when sold out, after holding >= ___ lots', 'Blank = never stops by itself. After it has held this many lots at once, it cancels all orders and stops once it holds none and the price is back at the top of the grid. Applies when the bot restarts.'],
];
const SETUP_KEYS = ['Symbol', 'Step', 'Max_Position', 'Leverage'];

function Stat({ label, value, color }) {
  return h(View, { style: { flex: 1 } }, h(Label, null, label), h(T, { bold: true, color }, value));
}

export default function Bot({ names, selected, setSelected, row, act, busy, refreshBots }) {
  const name = selected && names.includes(selected) ? selected : names[0];
  const [info, setInfo] = useState(null);
  const [checkMsg, setCheckMsg] = useState(null);
  const [checking, setChecking] = useState(false);
  const [err, setErr] = useState('');
  const [loading, setLoading] = useState(false);
  const [target, setTarget] = useState(10);
  const [form, setForm] = useState({});
  const [saving, setSaving] = useState(false);
  const [saveMsg, setSaveMsg] = useState(null);
  const dirty = useRef(false);
  const [pace, setPace] = useState(null);                  // grid cycles per day from past candles
  const [cap, setCap] = useState({ top: '', bottom: '', step: '', lots: '', fresh: true });

  const load = useCallback(async () => {
    if (!name) return;
    setLoading(true);
    try {
      const j = await api.info(name);
      setInfo(j); setErr('');
      if (j.symbol && j.contract_value) memo.contract[j.symbol] = j.contract_value;
      if (!dirty.current) setForm({ ...j.settings });
    } catch (e) { setErr(e.message); } finally { setLoading(false); }
  }, [name]);

  useEffect(() => { setInfo(null); setSaveMsg(null); dirty.current = false; load(); }, [name]);
  usePoll(load, 60000, false);

  // how fast has this grid finished cycles lately? one look over 30 days and one over 12 months, from public candles
  const paceKey = info ? `${info.symbol}|${info.settings.Step}` : '';
  useEffect(() => {
    setPace(null);
    if (!info || !info.symbol || !num(info.settings.Step)) return;
    let live = true;
    (async () => {
      try {
        const a = await api.moves(info.symbol, num(info.settings.Step), 30, '3m');
        if (live) setPace({ d30: a.cycles / 30 });
        const y = await api.moves(info.symbol, num(info.settings.Step), 365, '3m');
        if (live) setPace({ d30: a.cycles / 30, d365: y.cycles / 365 });
      } catch (e) {}
    })();
    return () => { live = false; };
  }, [paceKey]);

  if (!name) return h(View, { style: { padding: PAD } }, h(T, { color: C.dim }, 'No accounts yet. Add one in the Account tab.'));

  const set = (k, v) => { dirty.current = true; setForm({ ...form, [k]: v }); };

  async function save(setup) {
    const changed = {};
    if (setup) {
      for (const k of SETUP_KEYS) changed[k] = String(form[k] ?? '').trim();
    } else {
      for (const k of Object.keys(info.settings)) {
        if (String(form[k] ?? '') !== String(info.settings[k] ?? '')) changed[k] = form[k] ?? '';
      }
      if (!Object.keys(changed).length) { setSaveMsg({ kind: 'info', text: 'Nothing changed.' }); return; }
    }
    setSaving(true); setSaveMsg(null);
    try {
      const r = await api.saveSettings(name, changed);
      dirty.current = false;
      setSaveMsg(setup
        ? { kind: 'ok', text: 'Setup saved. Press Start when you are ready.' }
        : { kind: 'ok', text: r.changed.length ? 'Saved: ' + r.changed.join(', ') + '. ' + (running ? 'It takes effect when you Restart the bot. Restart cancels its orders and lays the grid again at the new settings.' : 'It takes effect when you Start the bot.') : 'Nothing changed.' });
      refreshBots();
      load();
    } catch (e) {
      const f = e.fields ? ' ' + Object.entries(e.fields).map(([k, v]) => `${k}: ${v}`).join('; ') : '';
      setSaveMsg({ kind: 'error', text: e.message + f });
    } finally { setSaving(false); }
  }

  const st = info && info.state;
  const price = info && info.price;
  const contract = info && info.contract_value;
  const s = info ? info.settings : {};
  const step = num(s.Step), cstep = num(s.Counter_Step) || step;
  const lev = num(s.Leverage, 1), maxPos = num(s.Max_Position, 0);
  const ready = info && price && contract;
  const cyc = ready && cstep ? cycleNet(cstep, price, contract) : 0;
  const fl = ready && st ? freeLots({ target, netProfit: st.net, price, contract, cycleProfit: cyc }) : null;
  const orderSz = Math.max(1, num(s.Order_Size, 1));
  const capVal = (k, dflt) => (cap[k] !== '' ? cap[k] : dflt);
  const capTop = num(capVal('top', price ? String(Math.round(price * 100) / 100) : '')), capBottom = num(capVal('bottom', ''));
  const calc = ready ? calcCapital({
    top: capTop, bottom: capBottom,
    step: num(capVal('step', s.Step)), lotsPerLevel: Math.max(1, num(capVal('lots', String(orderSz)), 1)), contract, leverage: lev,
  }) : null;
  const dl = info && info.delta && !info.delta.error ? info.delta : null;       // what Delta really holds
  const recLots = info ? info.lots : [];
  const recAvg = recLots.length ? recLots.reduce((a, l) => a + l[1], 0) / recLots.length : null;
  const held = dl ? dl.lots : st ? st.held_lots : 0;
  const avgCost = dl ? (dl.entry || null) : recAvg;
  const rk = ready ? risk({ held, avgCost, price, anchor: info.anchor || (dl && dl.buys[0]) || price, contract, leverage: lev, maxPosition: maxPos, step }) : null;
  const due = dueNow(recLots, price);
  const sells = dl ? dl.sells.slice(0, 5) : recLots.filter(([sell]) => !price || sell > price).slice(0, 5).map(([sell]) => sell);
  const buys = dl ? dl.buys.slice(0, 5) : ready && step ? buyLevels(price, info.anchor, step, 5) : [];
  const status = info ? info.status : row && row.status;
  const running = info ? info.running : row && row.running;
  const setupNeeded = (info && info.setup_needed) || [];
  const hasRecord = !!(info && info.state);
  const nowTotal = st && dl && dl.upl !== null && dl.upl !== undefined ? st.net + dl.upl : null;          // banked + open P&L, as Delta shows it
  const outTotal = st && contract ? sellOutTotal({ net: st.net, lots: recLots, contract }) : null;     // when every held lot sells at its sell price

  return h(ScrollView, {
    style: { flex: 1 }, contentContainerStyle: { padding: PAD }, keyboardShouldPersistTaps: 'handled',
    refreshControl: h(RefreshControl, { refreshing: loading, onRefresh: load, tintColor: C.sky }),
  },
    names.length > 1 ? h(Row, { style: { flexWrap: 'wrap' } }, names.map((n) => h(Chip, { key: n, title: n, on: n === name, onPress: () => setSelected(n) }))) : null,
    h(Msg, { kind: 'error' }, err),
    !info && !err ? h(Spin) : null,
    info ? h(View, null,
      h(Card, null,
        h(Row, { style: { justifyContent: 'space-between' } },
          h(Row, null, h(Dot, { on: running && status !== 'restarting', color: status === 'restarting' ? C.amber : undefined }), h(T, { bold: true, size: 18 }, name)),
          h(T, { color: C.dim }, (status === 'restarting' ? 'Restarting  ' : running ? 'Running  ' : 'Stopped  ') + info.symbol)),
        h(Gap, { n: 8 }),
        h(Row, null,
          h(Stat, { label: 'Price', value: price ? px(price) : '-' }),
          h(Stat, { label: 'Held', value: dl || st ? `${held} lots` : '-' }),
          h(Stat, { label: 'Cycles', value: st ? String(st.cycles_done) : '-' })),
        h(Gap, { n: 10 }),
        h(Row, null,
          h(Stat, { label: 'Net profit', value: st ? signed(st.net) : '-', color: st && st.net < 0 ? C.red : C.green }),
          h(Stat, { label: 'Fees', value: st ? money(st.fees) : '-' }),
          h(Stat, { label: 'Today', value: row && row.state ? signed(row.state.today_net) : '-' })),
        status === 'restarting' ? h(T, { color: C.amber, size: 13, style: { marginTop: 10 } }, 'Restarting: the bot keeps stopping and starting again. Look at the notice below or run: bot logs ' + name) : null,
        !st ? h(T, { color: C.dim, size: 13, style: { marginTop: 10 } }, 'No record yet: profit and cycles appear after the bot has run once.') : null,
        info.delta && info.delta.error ? h(T, { color: C.amber, size: 13, style: { marginTop: 10 } }, info.delta.error + ' Showing the bot\'s own record instead.') : null,
        h(Gap, { n: 12 }),
        h(Row, null,
          running
            ? h(Btn, { title: 'Stop', kind: 'ghost', onPress: () => act(name, 'stop').then(load), disabled: !!busy[name], style: { flex: 1 } })
            : h(Btn, { title: setupNeeded.length ? 'Finish setup first' : 'Start', kind: 'good', onPress: () => act(name, 'start').then(load), disabled: !!busy[name] || setupNeeded.length > 0, style: { flex: 1 } }),
          h(Gap, { n: 8 }),
          h(Btn, { title: 'Restart', kind: 'ghost', onPress: () => act(name, 'restart').then(load), disabled: !!busy[name] || setupNeeded.length > 0, style: { flex: 1 } })),
        running || st ? h(View, null,
          h(Gap, { n: 8 }),
          h(Btn, { title: 'Start fresh grid (at today\'s price)', kind: 'ghost', onPress: () => act(name, 'fresh').then(load), disabled: !!busy[name] || setupNeeded.length > 0 }),
          h(T, { color: C.dim, size: 12, style: { marginTop: 6 } }, 'Restart keeps your grid: it only re-places the bot\'s own orders at the prices it already saved. Only \'Start fresh grid\' moves the grid to today\'s price.')) : null),

      st && (nowTotal !== null || outTotal !== null) ? h(Card, null,
        h(Label, null, 'Where you stand'),
        h(Gap, { n: 8 }),
        h(Row, null,
          h(Stat, { label: 'Now (banked + open P&L)', value: nowTotal === null ? '-' : signed(nowTotal), color: nowTotal !== null && nowTotal < 0 ? C.red : C.green }),
          h(Stat, { label: 'When the grid sells out', value: outTotal === null ? '-' : signed(outTotal), color: outTotal !== null && outTotal < 0 ? C.red : C.green })),
        h(T, { color: C.dim, size: 12, style: { marginTop: 8 } }, 'The second number is what you have when every held lot sells at its own sell price, after fees.')) : null,

      setupNeeded.length ? h(Card, { style: { borderColor: C.amber } },
        h(Label, { style: { color: C.amber } }, 'Finish setup'),
        h(T, { color: C.dim, size: 13, style: { marginVertical: 6 } }, 'Your keys are saved. Choose the instrument and the main settings, then press Start. You can change any of them later.'),
        h(InstrumentPicker, { label: 'Instrument', value: form.Symbol, onChange: (v) => set('Symbol', v) }),
        h(Field, { label: 'Step (price gap between lots)', value: form.Step, onChangeText: (v) => set('Step', v), keyboard: 'decimal-pad' }),
        h(Field, { label: 'Max position (lots)', value: form.Max_Position, onChangeText: (v) => set('Max_Position', v), keyboard: 'numeric' }),
        h(Field, { label: 'Leverage', value: form.Leverage, onChangeText: (v) => set('Leverage', v), keyboard: 'numeric' }),
        saveMsg ? h(Msg, { kind: saveMsg.kind }, saveMsg.text) : null,
        h(Btn, { title: saving ? 'Saving...' : 'Save setup', onPress: () => save(true), disabled: saving })) : null,

      due > 0 && !running ? h(Card, null,
        h(T, null, `${due} held lot${due === 1 ? ' is' : 's are'} already above its sell price. ${due === 1 ? 'It sells' : 'They sell'} as soon as the bot starts.`)) : null,

      hasRecord ? h(DailyCard, { name, reload: st ? st.cycles_done : 0, net: st ? st.net : undefined, cycles: st ? st.cycles_done : undefined }) : null,
      hasRecord ? h(Card, null,
        h(Label, null, 'Cycle count'),
        h(T, { color: C.dim, size: 13, style: { marginVertical: 6 } }, 'Compares the cycles the bot counted with the lots Delta says were sold, from the time this server started counting.'),
        checkMsg ? h(Msg, { kind: checkMsg.ok === false ? 'error' : checkMsg.ok ? 'ok' : 'info' }, checkMsg.text) : null,
        h(Btn, { title: checking ? 'Checking...' : 'Check the count', kind: 'ghost', disabled: checking, onPress: async () => {
          setChecking(true);
          try { setCheckMsg(await api.check(name)); } catch (e) { setCheckMsg({ ok: false, text: e.message }); }
          setChecking(false);
        } })) : null,

      // ---- free lots
      fl ? h(Card, null,
        h(Label, null, 'Free lots'),
        h(Gap, { n: 6 }),
        h(Row, { style: { justifyContent: 'space-between' } },
          h(T, { color: C.dim }, 'I want'),
          h(Row, null,
            h(Btn, { title: '-10', kind: 'ghost', onPress: () => setTarget(Math.max(1, target - 10)), style: { paddingHorizontal: 10 } }), h(Gap, { n: 4 }),
            h(Btn, { title: '-1', kind: 'ghost', onPress: () => setTarget(Math.max(1, target - 1)), style: { paddingHorizontal: 12 } }),
            h(Big, { style: { fontSize: 22, marginHorizontal: 12 } }, String(target)),
            h(Btn, { title: '+1', kind: 'ghost', onPress: () => setTarget(target + 1), style: { paddingHorizontal: 12 } }), h(Gap, { n: 4 }),
            h(Btn, { title: '+10', kind: 'ghost', onPress: () => setTarget(target + 10), style: { paddingHorizontal: 10 } }))),
        h(Gap, { n: 10 }),
        h(Progress, { percent: fl.percent }),
        h(Gap, { n: 8 }),
        h(T, null, `${fl.freeNow} lot${fl.freeNow === 1 ? '' : 's'} paid for so far (one lot = ${money(fl.oneLot)}).`),
        h(T, { color: C.dim, size: 13 }, `To get ${target} free: ${money(fl.profitNeeded)} of profit. Still needed: ${money(fl.profitLeft)}.`),
        h(T, { color: C.sky, style: { marginTop: 6 } },
          fl.cyclesLeft === null ? '' : fl.cyclesLeft === 0 ? 'Done: your profit already covers them.' : `About ${fl.cyclesLeft} more cycles (each earns about ${money(cyc, 3)} after fees).`),
        fl.cyclesLeft > 0 ? (() => {
          if (!pace) return h(T, { color: C.dim, size: 13, style: { marginTop: 6 } }, 'Working out how long that takes from past prices...');
          const d30 = daysAtPace(fl.cyclesLeft, pace.d30 * 30, 30, orderSz);
          const d365 = pace.d365 !== undefined ? daysAtPace(fl.cyclesLeft, pace.d365 * 365, 365, orderSz) : null;
          return h(View, { style: { marginTop: 6 } },
            h(T, { color: C.dim, size: 13 }, d30 === null ? 'The last 30 days gave no finished cycles at this step.' : `At the pace of the last 30 days: ${span(d30)}.`),
            pace.d365 === undefined ? h(T, { color: C.dim, size: 13 }, 'Checking the last 12 months...')
              : h(T, { color: C.dim, size: 13 }, d365 === null ? 'The last 12 months gave no finished cycles at this step.' : `At the pace of the last 12 months: ${span(d365)}.`));
        })() : null) : null,

      // ---- capital calculator
      ready ? h(Card, null,
        h(Label, null, 'Capital for a grid range'),
        h(T, { color: C.dim, size: 12, style: { marginVertical: 6 } }, 'One buy at the top price and at every step down to the bottom price. Shows what to load so all those lots can be held.'),
        h(Row, null,
          h(View, { style: { flex: 1, marginRight: 8 } }, h(Field, { label: 'Top price', value: cap.top, placeholder: price ? `now ${Math.round(price * 100) / 100}` : '', onChangeText: (v) => setCap({ ...cap, top: v }), keyboard: 'decimal-pad' })),
          h(View, { style: { flex: 1 } }, h(Field, { label: 'Bottom price', value: cap.bottom, onChangeText: (v) => setCap({ ...cap, bottom: v }), keyboard: 'decimal-pad' }))),
        h(Row, null,
          h(View, { style: { flex: 1, marginRight: 8 } }, h(Field, { label: 'Step', value: cap.step, placeholder: s.Step ? String(s.Step) : '', onChangeText: (v) => setCap({ ...cap, step: v }), keyboard: 'decimal-pad' })),
          h(View, { style: { flex: 1 } }, h(Field, { label: 'Lots per level', value: cap.lots, placeholder: String(orderSz), onChangeText: (v) => setCap({ ...cap, lots: v }), keyboard: 'numeric' }))),
        calc ? h(View, null,
          h(Row, null,
            h(Stat, { label: 'Levels', value: String(calc.levels) }),
            h(Stat, { label: 'Lots', value: String(calc.lots) }),
            h(Stat, { label: 'Lots worth', value: money(calc.value, 0) })),
          h(Gap, { n: 10 }),
          h(Row, null,
            h(Stat, { label: 'Margin', value: calc.margin === null ? '-' : money(calc.margin, 0) }),
            h(Stat, { label: 'Paper loss at bottom', value: money(calc.paperLoss, 0), color: C.red })),
          h(Gap, { n: 12 }),
          calc.keep === null ? null : h(View, null,
            h(Label, null, 'Keep at least'),
            h(Big, { color: C.sky }, money(calc.keep, 0)),
            h(T, { color: C.dim, size: 12, style: { marginTop: 4 } }, `To trade the whole range ${px(capTop)} to ${px(capBottom)}: loss at the bottom plus margin on the lots at their bottom value, plus 10%, at ${lev}x leverage.`)))
          : h(T, { color: C.dim, size: 13 }, 'Fill the bottom price (below the top) to see the result.')) : null,

      // ---- next orders
      ready ? h(Card, null,
        h(Label, null, dl ? 'Open orders (live from Delta)' : 'Next orders'),
        h(Gap, { n: 6 }),
        h(Row, { style: { alignItems: 'flex-start' } },
          h(View, { style: { flex: 1 } }, h(T, { color: C.green, bold: true }, dl ? 'Sells on Delta' : 'Sells above'), sells.length ? sells.map((sp) => h(T, { key: 's' + sp }, px(sp))) : h(T, { color: C.dim }, 'none')),
          h(View, { style: { flex: 1 } }, h(T, { color: C.sky, bold: true }, dl ? 'Buys on Delta' : 'Buys below'), buys.length ? buys.map((b) => h(T, { key: 'b' + b }, px(b))) : h(T, { color: C.dim }, 'none')))) : null,

      // ---- risk
      rk ? h(Card, null,
        h(Label, null, 'Risk'),
        h(Gap, { n: 6 }),
        h(Row, null,
          h(Stat, { label: 'Held / max', value: `${rk.held} / ${maxPos}` }),
          h(Stat, { label: 'Room to buy', value: `${rk.room} lots` }),
          h(Stat, { label: 'Avg cost', value: rk.avgCost ? px(rk.avgCost) : '-' })),
        h(Gap, { n: 10 }),
        h(Row, null,
          h(Stat, { label: 'Margin used', value: rk.marginNow === null ? '-' : money(rk.marginNow) }),
          h(Stat, { label: 'Margin if full', value: rk.marginFull === null ? '-' : money(rk.marginFull) }),
          h(Stat, { label: 'Open P&L (Delta)', value: dl && dl.upl !== null && dl.upl !== undefined ? signed(dl.upl) : '-', color: dl && dl.upl < 0 ? C.red : dl && dl.upl > 0 ? C.green : C.text })),
        rk.lowestBuy ? h(T, { color: C.dim, size: 13, style: { marginTop: 10 } },
          rk.capped ? `Only ${rk.room} of the ${rk.wanted} lots left fit above zero at this step. If every buy fills, the lowest is about ${px(rk.lowestBuy)}.`
            : `If every buy fills, the lowest one is about ${px(rk.lowestBuy)}.`) : null) : null,

      // ---- settings
      !setupNeeded.length ? h(Card, null,
        h(Label, null, 'Settings'),
        h(T, { color: C.dim, size: 12, style: { marginVertical: 6 } }, 'Your API keys are never shown or changed here.'),
        h(InstrumentPicker, {
          label: 'Instrument', value: form.Symbol, onChange: (v) => set('Symbol', v),
          disabled: running || hasRecord,
          note: running ? 'Stop the bot to change this.' : hasRecord ? 'This account has a trading record for this instrument. To trade another one, add it as a new account.' : null,
        }),
        FIELDS.map(([k, lab, help]) => {
          const locked = running && k === 'Leverage';
          return h(View, { key: k, style: locked ? { opacity: 0.5 } : null },
            h(Field, { label: lab, value: form[k], onChangeText: (v) => { if (!locked) set(k, v); }, keyboard: 'decimal-pad' }),
            h(T, { color: C.dim, size: 12, style: { marginTop: -6, marginBottom: 10 } }, locked ? 'Stop the bot to change this.' : help));
        }),
        h(Label, { style: { marginBottom: 6 } }, 'Compound (profit buys extra lots)'),
        h(Row, null,
          h(Chip, { title: 'On', on: String(form.Compound).toLowerCase() === 'true', onPress: () => set('Compound', 'true') }),
          h(Chip, { title: 'Off', on: String(form.Compound).toLowerCase() !== 'true', onPress: () => set('Compound', 'false') })),
        saveMsg ? h(Msg, { kind: saveMsg.kind }, saveMsg.text) : null,
        h(Btn, { title: saving ? 'Saving...' : 'Save settings', onPress: () => save(false), disabled: saving }),
        saveMsg && saveMsg.kind === 'ok' && running ? h(View, null, h(Gap, { n: 8 }), h(Btn, { title: 'Restart now with the new settings', kind: 'good', onPress: () => act(name, 'restart').then(load), disabled: !!busy[name] })) : null) : null,

      // ---- more
      h(Card, null,
        h(Label, null, 'More'),
        h(Gap, { n: 8 }),
        h(Btn, { title: 'Stop but keep the orders on Delta', kind: 'ghost', onPress: () => act(name, 'stop-keep-orders').then(load), disabled: !!busy[name] }))) : null);
}

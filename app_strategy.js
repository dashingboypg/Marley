import React, { useState, useEffect } from 'react';
import { View, ScrollView, Alert, Modal } from 'react-native';
import { C, PAD } from './theme';
import { h, Card, Row, Label, Big, T, Btn, Chip, Field, Msg, Gap, Spin } from './ui';
import { api, memo } from './api';
import InstrumentPicker from './picker';
import { num, money, px, planRange, moneyLeft, paperLossAt, onePassNet, cyclesNet, gridCapital, returnPct, periodName, perDay, span } from './logic';

const NEW = '__new__';
const fix = (x) => String(Math.round(x * 1e8) / 1e8);

function Stat({ label, value, color }) {
  return h(View, { style: { flex: 1 } }, h(Label, null, label), h(T, { bold: true, color }, value));
}

export default function Strategy({ names, bots, refreshBots, onOpenBot }) {
  const [target, setTarget] = useState(names[0] || NEW);
  const [from, setFrom] = useState(names[0] || '');            // new bot: reuse this account's keys
  const [label, setLabel] = useState('');                    // name of a new bot, asked only when starting it
  const [naming, setNaming] = useState(false);
  const [chosen, setChosen] = useState('');                      // instrument picked here (new bot, or a bot with none yet)
  const [ctx, setCtx] = useState(null);
  const [ctxErr, setCtxErr] = useState('');
  const [f, setF] = useState({ top: '', bottom: '', step: '', lots: '1', lev: '', cap: '', stop: '', reserve: '', balance: '' });
  const [rep, setRep] = useState({});                            // past-candle replays, by days
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState(null);

  const isNew = target === NEW;
  const planBot = isNew ? from : target;
  const row = bots.find((b) => b.name === target);
  const ownSymbol = !isNew && ctx && ctx.symbol && !chosen ? ctx.symbol : '';
  const symbol = (chosen || (ctx && !isNew ? ctx.symbol : '') || '').toUpperCase();
  const set = (k, v) => setF((x) => ({ ...x, [k]: v }));

  // money, price and lot size for the chosen bot and instrument
  useEffect(() => {
    setCtx(null); setCtxErr('');
    if (!planBot) return;
    let live = true;
    api.plan(planBot, isNew || chosen ? (chosen || '') : '', isNew)
      .then((j) => { if (live) setCtx(j); })
      .catch((e) => { if (live) setCtxErr(e.message); });
    return () => { live = false; };
  }, [planBot, isNew, chosen]);

  useEffect(() => { setChosen(''); setF((x) => ({ ...x, top: '', bottom: '', lev: '' })); setMsg(null); }, [target, from]);
  useEffect(() => { setF((x) => ({ ...x, top: '' })); }, [chosen]);

  const price = ctx && ctx.price ? ctx.price : null;
  const contract = (ctx && ctx.contract_value) || (symbol && memo.contract[symbol]) || null;
  const val = (k, d) => (f[k] !== '' ? f[k] : d);
  const priceHint = price ? fix(Math.round(price * 100) / 100) : '';             // shown faintly in the Top field; a cleared field stays blank
  const levHint = ctx && ctx.leverage ? String(ctx.leverage) : '';
  const top = num(val('top', priceHint));
  const bottom = num(f.bottom);
  const step = num(f.step);
  const lotsPer = Math.max(1, Math.round(num(f.lots, 1)));
  const lev = num(val('lev', levHint));
  const maxCap = num(f.cap, 0);
  const plan = contract && top && bottom && step && lev ? planRange({ top, bottom, step, lotsPerLevel: lotsPer, contract, leverage: lev, maxCapital: maxCap }) : null;

  const acct = ctx && ctx.account && !ctx.account.error ? ctx.account : null;
  const balance = acct ? acct.balance : f.balance !== '' ? num(f.balance) : null;
  const auto = ctx ? ctx.others_total : 0;
  const reserve = f.reserve !== '' ? num(f.reserve, 0) : auto;
  const left = plan && plan.fits ? moneyLeft({ balance, reserve, keep: plan.keep }) : null;

  // the same plan, replayed on past prices: your exact step, the floor and the number of levels, on 3 minute candles
  const levels = plan && plan.fits ? plan.levels : 0;
  const floorUsed = plan && plan.fits ? plan.bottomUsed : 0;
  useEffect(() => {
    setRep({});
    if (!symbol || !levels || !top || !step) return;
    let live = true;
    const t = setTimeout(async () => {
      try {
        const a = await api.replay(symbol, step, levels, floorUsed, 30);
        if (live) setRep((r) => ({ ...r, 30: a }));
        const y = await api.replay(symbol, step, levels, floorUsed, 365);
        if (live) setRep((r) => ({ ...r, 30: a, 365: y }));
        const g = await api.rangeCycles(symbol, top, floorUsed, step, 365);
        if (live) setRep((r) => ({ ...r, 30: a, 365: y, range: g }));
      } catch (e) { if (live) setRep((r) => ({ ...r, err: e.message })); }
    }, 900);
    return () => { live = false; clearTimeout(t); };
  }, [symbol, levels, step, top, floorUsed]);

  const running = !isNew && ((row && row.running) || (ctx && ctx.running));
  const ready = plan && plan.fits && plan.levels >= 1 && (!isNew || (symbol && from)) && symbol;
  const bottomUsed = plan ? plan.bottomUsed : null;
  const maxPos = plan ? plan.levels * lotsPer : 0;

  function confirm(nameArg) {
    const nm = typeof nameArg === 'string' ? nameArg.trim() : '';
    if (isNew && !nm) { setNaming(true); return; }                         // a new bot gets its name only now
    const lines = [
      `Instrument: ${symbol}`,
      `Buy from ${px(top)} down to ${px(bottomUsed)} (${plan.levels} levels)`,
      `Step ${px(step)}, ${lotsPer} lot${lotsPer === 1 ? '' : 's'} per level, up to ${maxPos} lots`,
      `Leverage ${lev}x (set the same on Delta)`,
      ...(running ? [`${target} is running: it will be stopped (its orders cancelled), changed and started again.`] : []),
      `Keep at least ${money(plan.keep, 0)} on the account`,
    ];
    if (left !== null && left < 0) lines.push(`WARNING: the account is short by about ${money(-left, 0)}.`);
    if (price && Math.abs(top - price) > step) lines.push(`The bot starts from the current price ${px(price)}, not from ${px(top)}.`);
    Alert.alert(isNew ? `Create ${nm} and start?` : running ? `Stop, apply and restart ${target}?` : `Save and start ${target}?`, lines.join('\n'),
      [{ text: 'Cancel', style: 'cancel' }, { text: running ? 'Stop, apply and restart' : isNew ? 'Create and start' : 'Save and start', onPress: () => go(nm) }]);
  }

  async function go(nm) {
    setBusy(true); setMsg(null);
    let name = target, didStop = false;
    try {
      if (isNew) {
        const r = await api.cloneAccount(from, nm, symbol);
        name = r.name;
        await refreshBots();
      }
      if (running) { setMsg({ kind: 'info', text: 'Stopping the bot...' }); await api.stop(name); didStop = true; }
      const settings = { Step: fix(step), Counter_Step: fix(step), Order_Size: String(lotsPer), Max_Position: String(maxPos), Leverage: String(lev), Floor_Price: fix(bottomUsed), Top_Price: f.top !== '' ? fix(top) : '', Stop_After_Lots: f.stop !== '' ? String(Math.max(1, Math.round(num(f.stop, 1)))) : '' };
      if (!isNew && !ownSymbol && symbol) settings.Symbol = symbol;
      await api.saveSettings(name, settings);
      await api.start(name);
      await refreshBots();
      Alert.alert(running ? 'Restarted' : 'Started', `${name} is trading ${symbol} with this plan.`);
      onOpenBot(name);
    } catch (e) {
      const fl = e.fields ? ' ' + Object.entries(e.fields).map(([k, v]) => `${k}: ${v}`).join('; ') : '';
      setMsg({ kind: 'error', text: (isNew && name !== target ? `The bot ${name} was created, but: ` : '') + e.message + fl + (didStop ? ' The bot was stopped: fix this and press the button again, or start it from the Home screen.' : '') });
      if (isNew && name !== target) { refreshBots(); setTarget(name); }
    } finally { setBusy(false); }
  }

  const r30 = rep[30], r365 = rep[365];
  const est = (r, days) => {
    if (!r || !plan) return null;
    const p = cyclesNet({ cycles: r.cycles, vol: r.cycle_vol, lotsPerLevel: lotsPer, step, contract });
    const real = Math.min(days, r.history_days || days);                    // days of history really there
    const cap = gridCapital({ anchor: r.anchor, step, lots: r.max_lots, contract, lotsPerLevel: lotsPer });
    return { cycles: r.cycles, profit: p, perDay: perDay(p, real), ret: returnPct(p, cap), days, lots: r.max_lots * lotsPer, short: real < days - 1 ? Math.max(1, Math.round(real)) : 0 };
  };
  const e30 = est(r30, 30), e365 = est(r365, 365);
  const rr = rep.range;
  const eRange = rr && plan && contract ? (() => {
    const p = cyclesNet({ cycles: rr.cycles, vol: rr.cycle_vol, lotsPerLevel: lotsPer, step, contract });
    const real = Math.min(365, rr.history_days || 365);
    return { cycles: rr.cycles, profit: p, perDay: perDay(p, real), lots: rr.max_lots * lotsPer, short: real < 364 ? Math.max(1, Math.round(real)) : 0 };
  })() : null;
  const atPrice = plan && plan.fits && contract && price ? paperLossAt({ top, step, levels: plan.levels, price, contract, lotsPerLevel: lotsPer }) : null;
  const pass = plan && plan.fits && contract ? onePassNet({ top, step, levels: plan.levels, contract, lotsPerLevel: lotsPer }) : 0;
  const retLine = (e) => (e.ret === null || e.ret === undefined ? null : h(T, { color: C.sky, size: 13 }, `Estimated return ${e.ret}% on max capital, ${periodName(e.days)}`));
  const since = (e, name) => (e.short ? `${name} (only ${e.short} day${e.short === 1 ? '' : 's'} of history)` : name);

  return h(View, { style: { flex: 1 } }, h(ScrollView, { style: { flex: 1 }, contentContainerStyle: { padding: PAD }, keyboardShouldPersistTaps: 'handled' },
    h(Card, null,
      h(Label, null, 'Plan a strategy for'),
      h(Gap, { n: 8 }),
      h(Row, { style: { flexWrap: 'wrap' } },
        names.map((n) => h(Chip, { key: n, title: n, on: n === target, onPress: () => setTarget(n) })),
        h(Chip, { title: '+ New bot', on: isNew, onPress: () => setTarget(NEW) })),
      isNew ? h(View, null,
        h(Label, { style: { marginBottom: 6 } }, 'On the Delta account of'),
        h(Row, { style: { flexWrap: 'wrap' } }, names.map((n) => h(Chip, { key: n, title: n, on: n === from, onPress: () => setFrom(n) }))),
        h(T, { color: C.dim, size: 12, style: { marginBottom: 10 } }, 'The keys are copied on the server and never shown. Two bots on one account must trade different instruments.'),
        h(InstrumentPicker, { label: 'Instrument', value: chosen, onChange: setChosen, mine: bots.map((b) => b.state && b.state.symbol).filter(Boolean) }))
        : ctx && !ownSymbol ? h(InstrumentPicker, { label: 'Instrument (this bot has none yet)', value: chosen, onChange: setChosen }) : null,
      !isNew && ownSymbol ? h(T, { color: C.dim, style: { marginTop: 4 } }, `${target} trades ${ownSymbol}.`) : null,
      symbol && price ? h(T, { style: { marginTop: 6 } }, `${symbol} is at ${px(price)}. One lot = ${contract || '?'} of the underlying.`) : null),
    h(Msg, { kind: 'error' }, ctxErr),
    !ctx && !ctxErr && planBot ? h(Spin) : null,

    symbol && ctx ? h(View, null,
      h(Card, null,
        h(Label, null, 'Buy range'),
        h(Gap, { n: 6 }),
        h(Row, null,
          h(View, { style: { flex: 1, marginRight: 8 } }, h(Field, { label: 'Top price', value: f.top, placeholder: priceHint ? `now ${priceHint}` : '', onChangeText: (v) => set('top', v), keyboard: 'decimal-pad' })),
          h(View, { style: { flex: 1 } }, h(Field, { label: 'Bottom price', value: f.bottom, onChangeText: (v) => set('bottom', v), keyboard: 'decimal-pad' }))),
        h(Row, null,
          h(View, { style: { flex: 1, marginRight: 8 } }, h(Field, { label: 'Step (move size)', value: f.step, onChangeText: (v) => set('step', v), keyboard: 'decimal-pad' })),
          h(View, { style: { flex: 1 } }, h(Field, { label: 'Lots per level', value: f.lots, onChangeText: (v) => set('lots', v), keyboard: 'numeric' }))),
        h(Row, null,
          h(View, { style: { flex: 1, marginRight: 8 } }, h(Field, { label: 'Leverage', value: f.lev, placeholder: levHint ? `${levHint}x` : '', onChangeText: (v) => set('lev', v), keyboard: 'decimal-pad' })),
          h(View, { style: { flex: 1 } }, h(Field, { label: 'Max capital (blank = whole range)', value: f.cap, onChangeText: (v) => set('cap', v), keyboard: 'decimal-pad' }))),
        h(Field, { label: 'Stop when sold out, after holding >= ___ lots', value: f.stop, placeholder: 'blank = never stops', onChangeText: (v) => set('stop', v), keyboard: 'numeric' }),
        h(T, { color: C.dim, size: 12 }, 'The bot buys from the current price downward. Top is used for the estimates; the bottom becomes its floor price.')),

      plan ? h(Card, null,
        h(Label, null, 'Capital needed'),
        h(Gap, { n: 6 }),
        !plan.fits ? h(Msg, { kind: 'error' }, `Max capital ${money(maxCap, 0)} is too small for even one level` + (plan.needForOne ? ` (it needs about ${money(plan.needForOne, 0)}).` : '.')) : h(View, null,
          plan.limited ? h(Msg, null, `Your max capital covers ${plan.levels} of ${plan.fullLevels} levels, so buying stops at ${px(plan.bottomUsed)} instead of ${px(bottom)}.`) : null,
          h(Row, null,
            h(Stat, { label: 'Levels', value: String(plan.levels) }),
            h(Stat, { label: 'Lots', value: String(plan.lots) }),
            h(Stat, { label: 'Lots worth', value: money(plan.value, 0) })),
          h(Gap, { n: 10 }),
          h(Row, null,
            h(Stat, { label: 'Margin', value: money(plan.margin, 0) }),
            h(Stat, { label: 'Paper loss at bottom', value: money(plan.paperLoss, 0), color: C.red })),
          atPrice ? h(View, null,
            h(Gap, { n: 10 }),
            h(Row, null,
              h(Stat, { label: `Held at ${px(price)}`, value: `${atPrice.lots} lots` }),
              h(Stat, { label: `Paper loss at ${px(price)}`, value: money(atPrice.loss, 0), color: C.red }))) : null,
          h(Gap, { n: 12 }),
          h(Label, null, 'Keep at least'),
          h(Big, { color: C.sky }, money(plan.keep, 0)),
          h(T, { color: C.dim, size: 12, style: { marginTop: 4 } }, `To trade the whole range ${px(top)} to ${px(bottomUsed)}: loss at the bottom plus margin on the lots at their bottom value, plus 10%. The lots cost the amount shown as Lots worth, which is the most they can lose.`))) : h(Card, null, h(T, { color: C.dim }, 'Fill the bottom price, step and leverage to see the capital needed.')),

      plan && plan.fits ? h(Card, null,
        h(Label, null, 'Estimated profit'),
        h(Gap, { n: 6 }),
        !rr && !rep.err ? h(T, { color: C.dim, size: 13 }, 'Counting the last 12 months in this range...') : null,
        eRange ? h(View, null,
          h(Label, null, 'This range, last 12 months'),
          h(T, { style: { marginTop: 4 } }, `${since(eRange, 'Every level from ' + px(top) + ' to ' + px(bottomUsed))}: ${eRange.cycles} cycles, ${money(eRange.profit, 2)} (about ${money(eRange.perDay, 2)} a day), up to ${eRange.lots} lots held at once.`),
          h(T, { color: C.dim, size: 12, style: { marginTop: 4 } }, 'A cycle is one lot bought at a level and sold one step higher. A level can do it again and again.')) : null,
        h(T, { color: C.dim, size: 13, style: { marginTop: 8 } }, `For info, one pass (every lot bought and sold once): ${money(pass, 2)}.`),
        h(Gap, { n: 10 }),
        h(Label, null, 'Same plan replayed from today\'s price'),
        rep.err ? h(T, { color: C.red, size: 13 }, rep.err) : null,
        !r30 && !rep.err ? h(T, { color: C.dim, size: 13 }, 'Counting from past candles...') : null,
        e30 ? h(T, { style: { marginTop: 4 } }, `${since(e30, 'Last 30 days')}: ${e30.cycles} cycles, ${money(e30.profit, 2)} (about ${money(e30.perDay, 2)} a day), up to ${e30.lots} lots held.`) : null,
        e30 ? retLine(e30) : null,
        r30 && !r365 && !rep.err ? h(T, { color: C.dim, size: 13 }, 'Checking the last 12 months...') : null,
        e365 ? h(T, { style: { marginTop: 4 } }, `${since(e365, 'Last 12 months')}: ${e365.cycles} cycles, ${money(e365.profit, 2)} (about ${money(e365.perDay, 2)} a day), up to ${e365.lots} lots held.`) : null,
        e365 ? retLine(e365) : null,
        e365 && e365.perDay > 0 ? h(T, { color: C.sky, style: { marginTop: 6 } }, `A full pass of ${money(pass, 0)} at that pace takes ${span(Math.ceil(pass / e365.perDay))}.`) : null,
        h(T, { color: C.dim, size: 12, style: { marginTop: 8 } }, 'The replay uses your exact step on the real prices (3 minute candles). It starts at the first price of each period, buys no lower than the floor and holds at most Max position. It is a guide from history, not a promise.')) : null,

      plan && plan.fits ? h(Card, null,
        h(Label, null, 'Money on the account'),
        h(Gap, { n: 6 }),
        ctx.account && ctx.account.error ? h(View, null, h(Msg, null, ctx.account.error), h(Field, { label: 'Money in the account (type it)', value: f.balance, onChangeText: (v) => set('balance', v), keyboard: 'decimal-pad' })) : null,
        h(Row, null,
          h(Stat, { label: 'On Delta now', value: balance === null ? '-' : money(balance, 2) }),
          h(Stat, { label: 'Other bots may need', value: money(reserve, 0) })),
        ctx.others.length ? h(View, { style: { marginTop: 6 } }, ctx.others.map((o) => h(T, { key: o.name, color: C.dim, size: 12 },
          `${o.name} (${o.symbol || 'no instrument'}): ` + (o.need === null || o.need === undefined ? (o.note || 'unknown') : `holds ${o.held} of ${o.max_position} lots, may need ${money(o.need, 0)}`)))) : h(T, { color: C.dim, size: 12, style: { marginTop: 6 } }, 'No other bots on this account.'),
        h(Field, { label: 'Reserve for other bots (blank = the estimate above)', value: f.reserve, onChangeText: (v) => set('reserve', v), keyboard: 'decimal-pad' }),
        h(Row, null,
          h(Stat, { label: 'This plan needs', value: money(plan.keep, 0) }),
          h(Stat, { label: 'Left over', value: left === null ? '-' : money(left, 0), color: left !== null && left < 0 ? C.red : C.green })),
        left !== null && left < 0 ? h(T, { color: C.red, size: 13, style: { marginTop: 8 } },
          `Short by about ${money(-left, 0)}. Raise the bottom price, use a bigger step, fewer lots, or set a max capital.`) : null,
        h(T, { color: C.dim, size: 12, style: { marginTop: 8 } }, 'What other bots may need is an estimate: margin on their lots plus the paper loss if each fills up to its Max Position (or its floor). Change the reserve if you know better.')) : null,

      plan && plan.fits ? h(Card, null,
        h(Label, null, isNew ? 'Create the bot and start' : 'Start trading with this plan'),
        h(T, { color: C.dim, size: 13, style: { marginVertical: 6 } },
          `Saves Step ${f.step || '-'}, ${lotsPer} lot${lotsPer === 1 ? '' : 's'} per level, Max position ${maxPos}, Floor ${px(bottomUsed)} and Leverage ${lev}, then starts the bot.`),
        running ? h(Msg, null, `${target} is running. One tap stops it (its orders are cancelled), applies this plan and starts it again.`) : null,
        h(Msg, { kind: msg && msg.kind }, msg && msg.text),
        h(Btn, { title: busy ? 'Working...' : isNew ? 'Create and start' : running ? 'Stop, apply and restart' : 'Save and start', kind: running ? 'danger' : 'good', onPress: () => confirm(), disabled: !ready || busy })) : null) : null),
    h(NameModal, { open: naming, value: label, onChange: setLabel, onCancel: () => setNaming(false), onOk: (n) => { setNaming(false); confirm(n); } }));
}

// Asked once, when a new bot is about to be created: what to call it.
function NameModal({ open, value, onChange, onCancel, onOk }) {
  const [err, setErr] = useState('');
  const ok = () => {
    const n = String(value || '').trim();
    if (!/^[A-Za-z0-9]{2,24}$/.test(n)) { setErr('Use 2 to 24 letters and digits, no spaces.'); return; }
    setErr(''); onOk(n);
  };
  return h(Modal, { visible: open, transparent: true, animationType: 'fade', onRequestClose: onCancel },
    h(View, { style: { flex: 1, backgroundColor: '#000000bb', justifyContent: 'center', padding: PAD } },
      h(Card, null,
        h(Label, null, 'Name the new bot'),
        h(T, { color: C.dim, size: 13, style: { marginVertical: 6 } }, 'Letters and digits only, for example BhavuETH. You can see it by this name everywhere in the app.'),
        h(Field, { label: 'Name', value, onChangeText: onChange, placeholder: 'BhavuETH', autoCap: 'words' }),
        err ? h(Msg, { kind: 'error' }, err) : null,
        h(Row, null, h(Btn, { title: 'Cancel', kind: 'ghost', onPress: onCancel, style: { flex: 1 } }), h(Gap, { n: 8 }), h(Btn, { title: 'Continue', kind: 'good', onPress: ok, style: { flex: 1 } })))));
}

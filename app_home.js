import React, { useEffect, useState, useCallback } from 'react';
import { View, ScrollView, Pressable, RefreshControl } from 'react-native';
import { C, PAD } from './theme';
import { h, Card, Row, Label, Big, T, Btn, Dot, Msg, Gap, Icon, usePoll } from './ui';
import { money, signed, px } from './logic';
import { api } from './api';
import DailyCard from './daily';

const pnlColor = (v) => (v === null || v === undefined ? C.dim : v < 0 ? C.red : v > 0 ? C.green : C.text);

// One bot. Position, open profit/loss and orders are what Delta itself reports; profit is what the bot has banked.
function BotCard({ row, live, busy, onOpen, act }) {
  const st = row.state;
  const lots = live && live.lots !== undefined ? live.lots : st ? st.held_lots : null;
  const upl = live && live.upl !== undefined ? live.upl : null;
  const pill = row.status === 'restarting' ? ['Restarting', C.amber] : row.running ? ['Running', C.green] : ['Stopped', '#52607a'];
  return h(Card, null,
    h(Pressable, { onPress: () => onOpen(row.name) },
      h(Row, { style: { justifyContent: 'space-between' } },
        h(Row, null, h(Dot, { color: pill[1] }), h(T, { bold: true, size: 17 }, row.name)),
        h(View, { style: { alignItems: 'flex-end' } }, h(T, { color: C.dim, size: 13 }, st ? st.symbol : ''), h(T, { color: pill[1], size: 12, bold: true }, pill[0]))),
      h(Gap, { n: 10 }),
      st ? h(View, null,
        h(Row, { style: { justifyContent: 'space-between' } },
          h(View, null, h(Label, null, 'Position'), h(T, { bold: true, size: 18 }, lots === null ? '-' : `${lots} lots`)),
          h(View, { style: { alignItems: 'center' } }, h(Label, null, 'Open P&L'), h(T, { bold: true, size: 18, color: pnlColor(upl) }, upl === null ? '-' : signed(upl))),
          h(View, { style: { alignItems: 'flex-end' } }, h(Label, null, 'Orders'), h(T, { bold: true, size: 18 }, live && live.orders !== undefined ? String(live.orders) : '-'))),
        h(Gap, { n: 10 }),
        h(Row, { style: { justifyContent: 'space-between' } },
          h(T, { color: C.dim, size: 13 }, `Price ${st.price ? px(st.price) : '-'}`),
          h(T, { color: C.dim, size: 13 }, `Banked ${signed(st.net)} \u00b7 ${st.cycles_done} cycles`),
          h(T, { color: pnlColor(st.today_net), size: 13, bold: true }, `Today ${signed(st.today_net)}`)))
        : h(T, { color: row.setup_needed && row.setup_needed.length ? C.amber : C.dim },
          row.setup_needed && row.setup_needed.length ? 'Keys saved. Choose the instrument and settings to finish setup.'
            : row.status === 'restarting' ? 'Restarting: the bot keeps stopping. Open it for details.' : row.running ? 'Starting... the first numbers appear after the bot has run once.' : 'Not started yet.')),
    h(Gap, { n: 12 }),
    h(Row, null,
      row.running
        ? h(Btn, { title: busy ? '...' : 'Stop', kind: 'ghost', onPress: () => act(row.name, 'stop'), disabled: busy, style: { flex: 1 } })
        : row.setup_needed && row.setup_needed.length
          ? h(Btn, { title: 'Finish setup', kind: 'primary', onPress: () => onOpen(row.name), style: { flex: 1 } })
          : h(Btn, { title: busy ? '...' : 'Start', kind: 'good', onPress: () => act(row.name, 'start'), disabled: busy, style: { flex: 1 } }),
      h(Gap, { n: 8 }),
      h(Btn, { title: 'Open', kind: 'ghost', onPress: () => onOpen(row.name), style: { flex: 1 } })));
}

// Warns when an account holds less than its running bots may need if the price keeps falling.
function LowMoney({ low, onOpen }) {
  return (low || []).map((a) => h(Card, { key: a.account, style: { borderColor: C.amber } },
    h(T, { bold: true, color: C.amber }, 'Low money on the account'),
    h(T, { style: { marginTop: 4 } },
      `${a.bots.join(', ')} may need about ${money(a.need, 0)} if the price keeps falling. The account has ${money(a.balance, 0)}, short by about ${money(a.shortfall, 0)}.`),
    h(T, { color: C.dim, size: 12, style: { marginTop: 4 } }, 'Add money on Delta, or lower Max position / raise the step. The Strategy screen shows the numbers.'),
    h(Gap, { n: 8 }),
    h(Btn, { title: 'Open ' + a.bots[0], kind: 'ghost', onPress: () => onOpen(a.bots[0]) })));
}

function QuickLink({ icon, title, onPress }) {
  return h(Pressable, { onPress, style: { alignItems: 'center', flex: 1 } },
    h(View, { style: { width: 58, height: 58, borderRadius: 29, backgroundColor: C.card2, borderWidth: 1, borderColor: C.line, alignItems: 'center', justifyContent: 'center' } },
      h(Icon, { name: icon, color: C.sky, size: 26 })),
    h(T, { size: 13, style: { marginTop: 6 } }, title));
}

export default function Home({ bots, error, loading, onRefresh, onOpen, act, busy, go }) {
  const [data, setData] = useState(null);                       // what Delta says: balance, open P&L, positions, orders
  const [dataErr, setDataErr] = useState('');
  const names = bots.map((b) => b.name).join(',');
  const load = useCallback(() => {
    if (!names) { setData(null); return Promise.resolve(); }
    return api.home().then((r) => { setData(r); setDataErr(''); }).catch((e) => setDataErr(e.message));
  }, [names]);
  useEffect(() => { load(); }, [load]);
  usePoll(load, 60000, false);

  const today = bots.reduce((s, b) => s + (b.state ? b.state.today_net : 0), 0);
  const banked = bots.reduce((s, b) => s + (b.state ? b.state.net : 0), 0);
  const cycles = bots.reduce((s, b) => s + (b.state ? b.state.cycles_done : 0), 0);
  const running = bots.filter((b) => b.status === 'running').length;
  const t = data && data.totals;
  return h(ScrollView, {
    style: { flex: 1 }, contentContainerStyle: { padding: PAD, paddingTop: 8 },
    refreshControl: h(RefreshControl, { refreshing: loading, onRefresh: () => { onRefresh(); load(); }, tintColor: C.sky }),
  },
    h(Card, null,
      h(Label, null, 'Account value'),
      h(Big, { style: { fontSize: 34, marginTop: 2 } }, t ? money(t.equity !== undefined ? t.equity : t.balance) : '-'),
      t && t.equity !== undefined ? h(T, { color: C.dim, size: 12 }, t.equity_from === 'delta' ? 'Delta net equity. Wallet ' + money(t.balance) : 'Wallet ' + money(t.balance) + ' + open P&L (estimate)') : null,
      h(Gap, { n: 12 }),
      h(Row, { style: { justifyContent: 'space-between' } },
        h(View, null, h(Label, null, 'Open P&L'), h(T, { bold: true, size: 18, color: pnlColor(t ? t.upl : null) }, t && t.upl !== null ? signed(t.upl) : '-')),
        h(View, { style: { alignItems: 'center' } }, h(Label, null, 'Positions / orders'), h(T, { bold: true, size: 18 }, t ? `${t.positions} / ${t.orders}` : '-')),
        h(View, { style: { alignItems: 'flex-end' } }, h(Label, null, 'Bots running'), h(T, { bold: true, size: 18 }, `${running} of ${bots.length}`))),
      h(View, { style: { height: 1, backgroundColor: C.line, marginVertical: 12 } }),
      h(Row, { style: { justifyContent: 'space-between' } },
        h(View, null, h(Label, null, 'Profit today'), h(T, { bold: true, size: 18, color: pnlColor(today) }, signed(today))),
        h(View, { style: { alignItems: 'flex-end' } }, h(Label, null, 'Banked so far'), h(T, { bold: true, size: 18, color: pnlColor(banked) }, signed(banked))))),
    dataErr ? h(T, { color: C.dim, size: 12, style: { marginBottom: 8 } }, 'Delta numbers are not available right now. ' + dataErr) : null,
    h(Row, { style: { marginBottom: 16 } },
      h(QuickLink, { icon: 'ladder', title: 'Bot', onPress: () => go('bot') }),
      h(QuickLink, { icon: 'target', title: 'Strategy', onPress: () => go('strategy') }),
      h(QuickLink, { icon: 'bars', title: 'Analyze', onPress: () => go('analyze') }),
      h(QuickLink, { icon: 'once', title: 'Once', onPress: () => go('once') }),
      h(QuickLink, { icon: 'eye', title: 'Outlook', onPress: () => go('outlook') })),
    h(Msg, { kind: 'error' }, error),
    h(LowMoney, { low: data && data.low, onOpen }),
    bots.length === 0 && !loading
      ? h(Card, null, h(T, null, 'No accounts yet.'), h(T, { color: C.dim }, 'Tap the profile icon at the top and add your Delta account.'))
      : null,
    bots.map((b) => h(BotCard, { key: b.name, row: b, live: data && data.bots ? data.bots[b.name] : null, busy: !!busy[b.name], onOpen, act })),
    bots.length ? h(DailyCard, { reload: loading ? 0 : bots.length + ':' + today.toFixed(2), net: banked, cycles }) : null);
}

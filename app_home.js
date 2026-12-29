import React, { useEffect, useState } from 'react';
import { View, ScrollView, Pressable, RefreshControl } from 'react-native';
import { C, PAD } from './theme';
import { h, Card, Row, Label, Big, T, Btn, Dot, Msg, Gap } from './ui';
import { money, signed, px } from './logic';
import { api } from './api';
import DailyCard from './daily';

function BotCard({ row, busy, onOpen, act }) {
  const st = row.state;
  const upColor = st && st.today_net < 0 ? C.red : C.green;
  return h(Card, null,
    h(Pressable, { onPress: () => onOpen(row.name) },
      h(Row, { style: { justifyContent: 'space-between' } },
        h(Row, null, h(Dot, { on: row.running && row.status !== 'restarting', color: row.status === 'restarting' ? C.amber : undefined }), h(T, { bold: true, size: 17 }, row.name)),
        h(T, { color: C.dim }, st ? st.symbol : '')),
      h(Gap, { n: 10 }),
      st ? h(View, null,
        h(Row, { style: { justifyContent: 'space-between' } },
          h(View, null, h(Label, null, 'Today'), h(Big, { color: upColor, style: { fontSize: 24 } }, signed(st.today_net))),
          h(View, { style: { alignItems: 'flex-end' } }, h(Label, null, 'Price'), h(T, { bold: true, size: 20 }, st.price ? px(st.price) : '-'))),
        h(Gap, { n: 10 }),
        h(Row, { style: { justifyContent: 'space-between' } },
          h(View, null, h(Label, null, 'Held'), h(T, { bold: true }, `${st.held_lots} lots`)),
          h(View, null, h(Label, null, 'Cycles'), h(T, { bold: true }, `${st.cycles_done}  (+${st.today_cycles} today)`)),
          h(View, null, h(Label, null, 'Net'), h(T, { bold: true, color: st.net < 0 ? C.red : C.text }, signed(st.net)))),
        st.alerts && st.alerts.length ? h(View, { style: { marginTop: 10 } }, h(Msg, null, st.alerts[st.alerts.length - 1])) : null)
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

// Warns when the money on a Delta account is below what its running bots may need if the price keeps falling.
function LowMoney({ bots, onOpen }) {
  const [rows, setRows] = useState([]);
  const running = bots.filter((b) => b.running).map((b) => b.name).join(',');
  useEffect(() => {
    let live = true;
    if (!running) { setRows([]); return undefined; }
    api.money().then((r) => { if (live) setRows((r.accounts || []).filter((a) => a.short)); }).catch(() => { if (live) setRows([]); });
    return () => { live = false; };
  }, [running]);
  return rows.map((a) => h(Card, { key: a.account, style: { borderColor: C.amber } },
    h(T, { bold: true, color: C.amber }, 'Low money on the account'),
    h(T, { style: { marginTop: 4 } },
      `${a.bots.join(', ')} may need about ${money(a.need, 0)} if the price keeps falling. The account has ${money(a.balance, 0)}, short by about ${money(a.shortfall, 0)}.`),
    h(T, { color: C.dim, size: 12, style: { marginTop: 4 } }, 'Add money on Delta, or lower Max position / raise the step. The Strategy tab shows the numbers.'),
    h(Gap, { n: 8 }),
    h(Btn, { title: 'Open ' + a.bots[0], kind: 'ghost', onPress: () => onOpen(a.bots[0]) })));
}

export default function Home({ bots, error, loading, onRefresh, onOpen, act, busy }) {
  const total = bots.reduce((s, b) => s + (b.state ? b.state.today_net : 0), 0);
  const running = bots.filter((b) => b.status === 'running').length;
  return h(ScrollView, {
    style: { flex: 1 }, contentContainerStyle: { padding: PAD },
    refreshControl: h(RefreshControl, { refreshing: loading, onRefresh, tintColor: C.sky }),
  },
    h(Label, null, 'Profit today'),
    h(Big, { color: total < 0 ? C.red : C.green, style: { fontSize: 34 } }, signed(total)),
    h(T, { color: C.dim, style: { marginBottom: 14 } }, `${running} of ${bots.length} bots running`),
    h(Msg, { kind: 'error' }, error),
    h(LowMoney, { bots, onOpen }),
    bots.length === 0 && !loading
      ? h(Card, null, h(T, null, 'No accounts yet.'), h(T, { color: C.dim }, 'Open the Account tab and add your Delta account.'))
      : null,
    bots.map((b) => h(BotCard, { key: b.name, row: b, busy: !!busy[b.name], onOpen, act })),
    bots.length ? h(DailyCard, { reload: loading ? 0 : bots.length + ':' + total.toFixed(2) }) : null);
}

import React, { useEffect, useState } from 'react';
import { View } from 'react-native';
import { C } from './theme';
import { h, Card, Row, Label, T, Gap } from './ui';
import { api } from './api';
import { signed, dayLabel } from './logic';

// Profit per day, newest first. `name` = one bot, no name = all bots of this login. No chart, just the list.
export default function DailyCard({ name, reload, net, cycles }) {
  const [rows, setRows] = useState(null);
  const [since, setSince] = useState(null);
  const [err, setErr] = useState('');
  useEffect(() => {
    let live = true;
    (name ? api.dailyBot(name, 14) : api.daily(14))
      .then((r) => { if (live) { setRows(r.days || []); setSince(r.since); setErr(''); } })
      .catch((e) => { if (live) setErr(e.message); });
    return () => { live = false; };
  }, [name, reload]);
  if (err) return h(Card, null, h(Label, null, 'Progress'), h(T, { color: C.dim, size: 13 }, err));
  if (rows === null) return null;
  return h(Card, null,
    h(Label, null, 'Progress'),
    net !== undefined ? h(Row, { style: { justifyContent: 'space-between', marginTop: 8 } },
      h(View, null, h(Label, null, 'Since the bot launched'), h(T, { bold: true, size: 20, color: net < 0 ? C.red : net > 0 ? C.green : C.dim }, signed(net))),
      h(View, { style: { alignItems: 'flex-end' } }, h(Label, null, 'Cycles'), h(T, { bold: true, size: 20 }, String(cycles || 0)))) : null,
    h(Gap, { n: 8 }),
    h(Label, null, 'Day by day'),
    h(Gap, { n: 4 }),
    rows.length === 0
      ? h(T, { color: C.dim, size: 13 }, 'Days appear here as the bot trades. The server writes them down every few minutes.')
      : rows.map((r) => h(Row, { key: r.date, style: { justifyContent: 'space-between', paddingVertical: 5 } },
        h(T, null, dayLabel(r.date)),
        h(T, { color: C.dim, size: 13 }, `${r.cycles} cycle${r.cycles === 1 ? '' : 's'}`),
        h(T, { bold: true, color: r.profit < 0 ? C.red : r.profit > 0 ? C.green : C.dim }, signed(r.profit)))),
    since ? h(T, { color: C.dim, size: 12, style: { marginTop: 8 } }, `Recorded since ${dayLabel(since)}. Before that, the daily split is not known.`) : null);
}

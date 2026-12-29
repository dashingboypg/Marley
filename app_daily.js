import React, { useEffect, useState } from 'react';
import { View } from 'react-native';
import { C } from './theme';
import { h, Card, Row, Label, T, Gap } from './ui';
import { api } from './api';
import { signed, dayLabel } from './logic';

// Profit per day, newest first. `name` = one bot, no name = all bots of this login. No chart, just the list.
export default function DailyCard({ name, reload }) {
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
  if (err) return h(Card, null, h(Label, null, 'Profit per day'), h(T, { color: C.dim, size: 13 }, err));
  if (rows === null) return null;
  return h(Card, null,
    h(Label, null, 'Profit per day'),
    h(Gap, { n: 6 }),
    rows.length === 0
      ? h(T, { color: C.dim, size: 13 }, 'Days appear here as the bot trades. The server writes them down every few minutes.')
      : rows.map((r) => h(Row, { key: r.date, style: { justifyContent: 'space-between', paddingVertical: 5 } },
        h(T, null, dayLabel(r.date)),
        h(T, { color: C.dim, size: 13 }, `${r.cycles} cycle${r.cycles === 1 ? '' : 's'}`),
        h(T, { bold: true, color: r.profit < 0 ? C.red : r.profit > 0 ? C.green : C.dim }, signed(r.profit)))),
    since ? h(T, { color: C.dim, size: 12, style: { marginTop: 8 } }, `Recorded since ${dayLabel(since)}. Before that, the daily split is not known.`) : null);
}

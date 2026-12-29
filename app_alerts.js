import React, { useState, useEffect, useCallback } from 'react';
import { ScrollView, RefreshControl } from 'react-native';
import { C, PAD } from './theme';
import { h, Card, Label, T, Msg, Gap, Spin } from './ui';
import { api } from './api';

export default function Alerts({ names }) {
  const [items, setItems] = useState(null);
  const [err, setErr] = useState('');
  const [loading, setLoading] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const out = [];
      for (const n of names) {
        const j = await api.info(n);
        (j.alerts || []).forEach((a, i) => out.push({ key: n + i, bot: n, text: a, i }));
        if (!j.running) out.push({ key: n + 'off', bot: n, text: 'This bot is not running.', i: -1 });
      }
      setItems(out.reverse()); setErr('');
    } catch (e) { setErr(e.message); } finally { setLoading(false); }
  }, [names.join(',')]);

  useEffect(() => { load(); }, [load]);

  return h(ScrollView, { style: { flex: 1 }, contentContainerStyle: { padding: PAD }, refreshControl: h(RefreshControl, { refreshing: loading, onRefresh: load, tintColor: C.sky }) },
    h(Msg, { kind: 'error' }, err),
    items === null && !err ? h(Spin) : null,
    items && items.length === 0 ? h(Card, null, h(T, null, 'All quiet.'), h(T, { color: C.dim }, 'Notices from your bots appear here: Delta refusals, a price below the floor, orders that could not be verified.')) : null,
    items ? items.map((a) => h(Card, { key: a.key },
      h(Label, null, a.bot), h(Gap, { n: 4 }), h(T, null, a.text))) : null);
}

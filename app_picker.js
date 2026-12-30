import React, { useState, useEffect, useMemo } from 'react';
import { View, Text, Modal, Pressable, FlatList, TextInput } from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';
import { C, PAD } from './theme';
import { h, Label, T, Btn, Field, Msg, Spin } from './ui';
import { api, memo } from './api';

// Delta's live perpetual futures, fetched once per app session. Also teaches the app every lot size.
export async function loadInstruments() {
  if (memo.instruments) return memo.instruments;
  const r = await api.instruments();
  memo.instruments = r.instruments || [];
  for (const i of memo.instruments) if (i.symbol && i.contract_value) memo.contract[i.symbol] = i.contract_value;
  return memo.instruments;
}

export default function InstrumentPicker({ label, value, onChange, disabled, note, mine }) {
  const [open, setOpen] = useState(false);
  const [list, setList] = useState(memo.instruments || null);
  const [err, setErr] = useState('');
  const [q, setQ] = useState('');

  useEffect(() => {
    if (list) return;
    loadInstruments().then(setList).catch((e) => setErr(e.message));
  }, []);

  const shown = useMemo(() => {
    const t = q.trim().toUpperCase();
    const own = (mine || []).filter(Boolean);
    const all = (list || []).filter((i) => !own.includes(i.symbol));
    const first = own.map((sym) => (list || []).find((i) => i.symbol === sym) || { symbol: sym, underlying: '', contract_value: memo.contract[sym] || '' })
      .map((i) => ({ ...i, yours: true }));
    const rows = [...first, ...all];
    return (t ? rows.filter((i) => i.symbol.toUpperCase().includes(t) || (i.underlying || '').toUpperCase().includes(t)) : rows).slice(0, 200);
  }, [list, q, (mine || []).join(',')]);

  // if Delta's list cannot be loaded, fall back to typing the name
  if (err && !list) {
    return h(View, null,
      h(Msg, null, 'Could not load the instrument list, so type the name instead. ' + err),
      h(Field, { label, value, onChangeText: (v) => onChange(v.toUpperCase()), autoCap: 'characters' }));
  }

  return h(View, { style: { marginBottom: 10 } },
    h(Label, { style: { marginBottom: 4 } }, label),
    h(Pressable, {
      onPress: () => { if (!disabled) setOpen(true); },
      style: { backgroundColor: C.card2, borderColor: C.line, borderWidth: 1, borderRadius: 12, paddingHorizontal: 12, paddingVertical: 12, opacity: disabled ? 0.5 : 1 },
    }, h(Text, { style: { color: value ? C.text : '#5f7f89', fontSize: 16 } }, value || 'Choose an instrument')),
    note ? h(T, { color: C.dim, size: 12, style: { marginTop: 4 } }, note) : null,
    h(Modal, { visible: open, animationType: 'slide', onRequestClose: () => setOpen(false) },
      h(SafeAreaView, { style: { flex: 1, backgroundColor: C.bg } },
        h(View, { style: { padding: PAD } },
          h(TextInput, {
            style: { backgroundColor: C.card2, borderColor: C.line, borderWidth: 1, borderRadius: 12, color: C.text, paddingHorizontal: 12, paddingVertical: 10, fontSize: 16 },
            value: q, onChangeText: setQ, placeholder: 'Search, e.g. SOX or BTC', placeholderTextColor: '#5f7f89',
            autoCapitalize: 'characters', autoCorrect: false, autoFocus: true,
          }),
          h(View, { style: { height: 8 } }),
          h(Btn, { title: 'Close', kind: 'ghost', onPress: () => setOpen(false) })),
        !list ? h(Spin) : h(FlatList, {
          data: shown, keyExtractor: (i) => i.symbol, keyboardShouldPersistTaps: 'handled',
          contentContainerStyle: { paddingHorizontal: PAD, paddingBottom: 30 },
          ListEmptyComponent: h(T, { color: C.dim, style: { padding: 16 } }, 'Nothing matches that.'),
          renderItem: ({ item }) => h(Pressable, {
            onPress: () => { onChange(item.symbol); setOpen(false); setQ(''); },
            style: { paddingVertical: 12, borderBottomWidth: 1, borderBottomColor: C.line },
          },
            h(T, { bold: true }, item.symbol + (item.yours ? '   (yours)' : '')),
            h(T, { color: C.dim, size: 12 }, `${item.underlying || ''}${item.contract_value ? '  -  one lot = ' + item.contract_value : ''}`)),
        }))));
}

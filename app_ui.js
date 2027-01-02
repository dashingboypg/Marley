import React, { useEffect, useRef } from 'react';
import { View, Text, Pressable, TextInput, ActivityIndicator, StyleSheet, AppState } from 'react-native';
import { C, PAD } from './theme';

export const h = React.createElement;

const s = StyleSheet.create({
  card: { backgroundColor: C.card, borderColor: C.line, borderWidth: 1, borderRadius: 20, padding: 18, marginBottom: 14 },
  row: { flexDirection: 'row', alignItems: 'center' },
  label: { color: C.dim, fontSize: 12 },
  big: { color: C.text, fontSize: 30, fontWeight: '700' },
  text: { color: C.text, fontSize: 15 },
  btn: { borderRadius: 14, minHeight: 48, paddingVertical: 12, paddingHorizontal: 16, alignItems: 'center', justifyContent: 'center' },
  btnText: { fontWeight: '700', fontSize: 15 },
  input: { backgroundColor: C.bg, borderColor: C.line, borderWidth: 1, borderRadius: 12, color: C.text, minHeight: 48, paddingHorizontal: 14, paddingVertical: 10, fontSize: 16 },
  chip: { borderRadius: 999, borderWidth: 1, minHeight: 40, justifyContent: 'center', paddingVertical: 6, paddingHorizontal: 12, marginRight: 8, marginBottom: 8 },
});

export function Card({ style, children }) { return h(View, { style: [s.card, style] }, children); }
export function Row({ style, children }) { return h(View, { style: [s.row, style] }, children); }
export function Label({ children, style }) { return h(Text, { selectable: true, style: [s.label, style] }, children); }
export function Big({ children, color, style }) { return h(Text, { selectable: true, style: [s.big, color ? { color } : null, style] }, children); }
export function T({ children, color, size, bold, style, lines }) {
  return h(Text, { selectable: true, numberOfLines: lines, style: [s.text, color ? { color } : null, size ? { fontSize: size } : null, bold ? { fontWeight: '700' } : null, style] }, children);
}
export function Gap({ n = 8 }) { return h(View, { style: { height: n, width: n } }); }

export function Btn({ title, onPress, kind = 'primary', disabled, style }) {
  const bg = kind === 'primary' ? C.blue : kind === 'danger' ? C.red : kind === 'good' ? C.green : 'transparent';
  const fg = kind === 'ghost' ? C.sky : kind === 'danger' ? '#2a0f06' : '#04201c';
  return h(Pressable, {
    onPress, disabled,
    style: ({ pressed }) => [s.btn, { backgroundColor: bg, opacity: disabled ? 0.4 : pressed ? 0.75 : 1 },
      kind === 'ghost' ? { borderWidth: 1, borderColor: C.line } : null, style],
  }, h(Text, { style: [s.btnText, { color: fg }] }, title));
}

export function Chip({ title, on, onPress }) {
  return h(Pressable, { onPress, style: [s.chip, { borderColor: on ? C.sky : C.line, backgroundColor: on ? C.sky : 'transparent' }] },
    h(Text, { style: { color: on ? '#04201c' : C.dim, fontSize: 13, fontWeight: '600' } }, title));
}

export function Field({ label, value, onChangeText, secure, keyboard, placeholder, autoCap = 'none' }) {
  return h(View, { style: { marginBottom: 10 } },
    h(Label, { style: { marginBottom: 4 } }, label),
    h(TextInput, {
      style: s.input, value: String(value ?? ''), onChangeText, secureTextEntry: !!secure,
      keyboardType: keyboard || 'default', placeholder, placeholderTextColor: '#5f7f89',
      autoCapitalize: autoCap, autoCorrect: false,
    }));
}

export function Msg({ kind = 'info', children }) {
  if (!children) return null;
  const col = kind === 'error' ? C.red : kind === 'ok' ? C.green : C.amber;
  return h(View, { style: { borderLeftWidth: 3, borderLeftColor: col, backgroundColor: C.card2, padding: 10, borderRadius: 8, marginBottom: 10 } },
    h(Text, { selectable: true, style: { color: C.text, fontSize: 14 } }, children));
}

export function Dot({ on, color }) {
  return h(View, { style: { width: 10, height: 10, borderRadius: 5, backgroundColor: color || (on ? C.green : '#52607a'), marginRight: 8 } });
}

export function Progress({ percent, color }) {
  return h(View, { style: { height: 8, backgroundColor: C.card2, borderRadius: 4, overflow: 'hidden' } },
    h(View, { style: { width: `${Math.max(2, Math.min(100, percent))}%`, height: 8, backgroundColor: color || C.green } }));
}

export function Spin() { return h(ActivityIndicator, { color: C.sky, style: { margin: 24 } }); }

// ---- small icons drawn with plain views (no icon library, no emoji)
export function Icon({ name, color = '#8ea0bd', size = 26 }) {
  const u = size / 26;
  const box = (st, ch) => h(View, { style: st }, ch);
  if (name === 'user') {
    return box({ width: size, height: size, borderRadius: size / 2, borderWidth: 2 * u, borderColor: color, overflow: 'hidden', alignItems: 'center' },
      [h(View, { key: 'h', style: { width: 9 * u, height: 9 * u, borderRadius: 5 * u, backgroundColor: color, marginTop: 4 * u } }),
        h(View, { key: 's', style: { width: 18 * u, height: 12 * u, borderRadius: 9 * u, backgroundColor: color, marginTop: 2 * u } })]);
  }
  if (name === 'bell') {
    return box({ width: size, height: size, alignItems: 'center', justifyContent: 'center' },
      [h(View, { key: 'b', style: { width: 17 * u, height: 15 * u, borderTopLeftRadius: 9 * u, borderTopRightRadius: 9 * u, backgroundColor: color } }),
        h(View, { key: 'l', style: { width: 22 * u, height: 3 * u, borderRadius: 2 * u, backgroundColor: color } }),
        h(View, { key: 'c', style: { width: 6 * u, height: 4 * u, borderBottomLeftRadius: 4 * u, borderBottomRightRadius: 4 * u, backgroundColor: color, marginTop: 1 * u } })]);
  }
  if (name === 'ladder') {                                           // the bot: grid levels
    return box({ width: size, height: size, alignItems: 'center', justifyContent: 'center' },
      [8, 14, 20, 26].map((w, i) => h(View, { key: i, style: { width: w * u, height: 4 * u, borderRadius: 2 * u, backgroundColor: color, marginTop: i ? 3 * u : 0 } }))); 
  }
  if (name === 'target') {                                           // the strategy
    return box({ width: size, height: size, borderRadius: size / 2, borderWidth: 3 * u, borderColor: color, alignItems: 'center', justifyContent: 'center' },
      box({ width: 12 * u, height: 12 * u, borderRadius: 6 * u, borderWidth: 3 * u, borderColor: color, alignItems: 'center', justifyContent: 'center' },
        h(View, { style: { width: 3 * u, height: 3 * u, borderRadius: 2 * u, backgroundColor: color } })));
  }
  if (name === 'bars') {                                             // analyze
    return box({ width: size, height: size, flexDirection: 'row', alignItems: 'flex-end', justifyContent: 'space-between' },
      [12, 22, 16].map((hh, i) => h(View, { key: i, style: { width: 6 * u, height: hh * u, borderRadius: 2 * u, backgroundColor: color } })));
  }
  if (name === 'once') {                                             // one-time orders: two dots and a line
    return box({ width: size, height: size, alignItems: 'center', justifyContent: 'center' },
      [h(View, { key: 'a', style: { width: 8 * u, height: 8 * u, borderRadius: 4 * u, backgroundColor: color } }),
        h(View, { key: 'b', style: { width: 3 * u, height: 8 * u, backgroundColor: color } }),
        h(View, { key: 'c', style: { width: 8 * u, height: 8 * u, borderRadius: 4 * u, borderWidth: 3 * u, borderColor: color } })]);
  }
  if (name === 'eye') {                                              // outlook: an eye
    return box({ width: size, height: size, alignItems: 'center', justifyContent: 'center' },
      h(View, { style: { width: 24 * u, height: 14 * u, borderRadius: 7 * u, borderWidth: 3 * u, borderColor: color, alignItems: 'center', justifyContent: 'center' } },
        h(View, { style: { width: 6 * u, height: 6 * u, borderRadius: 3 * u, backgroundColor: color } })));
  }
  if (name === 'back') return h(Text, { style: { color, fontSize: size * 1.5, lineHeight: size * 1.5, marginTop: -4 } }, '\u2039');
  return null;
}

// Calls fn every `ms` while the app is open on screen; pauses in the background and refreshes once when you come back.
export function usePoll(fn, ms, now = true) {
  const f = useRef(fn);
  f.current = fn;
  useEffect(() => {
    let t = null;
    const stop = () => { if (t) { clearInterval(t); t = null; } };
    const start = () => { stop(); t = setInterval(() => f.current(), ms); };
    if (now) f.current();
    if (AppState.currentState !== 'background') start();
    const sub = AppState.addEventListener('change', (st) => { if (st === 'active') { f.current(); start(); } else stop(); });
    return () => { stop(); if (sub && sub.remove) sub.remove(); };
  }, [ms]);
}

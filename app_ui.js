import React from 'react';
import { View, Text, Pressable, TextInput, ActivityIndicator, StyleSheet } from 'react-native';
import { C, PAD } from './theme';

export const h = React.createElement;

const s = StyleSheet.create({
  card: { backgroundColor: C.card, borderColor: C.line, borderWidth: 1, borderRadius: 16, padding: PAD, marginBottom: 12 },
  row: { flexDirection: 'row', alignItems: 'center' },
  label: { color: C.dim, fontSize: 12, letterSpacing: 0.6, textTransform: 'uppercase' },
  big: { color: C.text, fontSize: 26, fontWeight: '700' },
  text: { color: C.text, fontSize: 15 },
  btn: { borderRadius: 12, paddingVertical: 12, paddingHorizontal: 16, alignItems: 'center', justifyContent: 'center' },
  btnText: { fontWeight: '700', fontSize: 15 },
  input: { backgroundColor: C.card2, borderColor: C.line, borderWidth: 1, borderRadius: 12, color: C.text, paddingHorizontal: 12, paddingVertical: 10, fontSize: 16 },
  chip: { borderRadius: 999, borderWidth: 1, paddingVertical: 6, paddingHorizontal: 12, marginRight: 8, marginBottom: 8 },
});

export function Card({ style, children }) { return h(View, { style: [s.card, style] }, children); }
export function Row({ style, children }) { return h(View, { style: [s.row, style] }, children); }
export function Label({ children, style }) { return h(Text, { style: [s.label, style] }, children); }
export function Big({ children, color, style }) { return h(Text, { style: [s.big, color ? { color } : null, style] }, children); }
export function T({ children, color, size, bold, style, lines }) {
  return h(Text, { numberOfLines: lines, style: [s.text, color ? { color } : null, size ? { fontSize: size } : null, bold ? { fontWeight: '700' } : null, style] }, children);
}
export function Gap({ n = 8 }) { return h(View, { style: { height: n, width: n } }); }

export function Btn({ title, onPress, kind = 'primary', disabled, style }) {
  const bg = kind === 'primary' ? C.blue : kind === 'danger' ? C.red : kind === 'good' ? C.green : 'transparent';
  const fg = kind === 'good' ? '#04110c' : kind === 'ghost' ? C.sky : '#fff';
  return h(Pressable, {
    onPress, disabled,
    style: ({ pressed }) => [s.btn, { backgroundColor: bg, opacity: disabled ? 0.4 : pressed ? 0.75 : 1 },
      kind === 'ghost' ? { borderWidth: 1, borderColor: C.line } : null, style],
  }, h(Text, { style: [s.btnText, { color: fg }] }, title));
}

export function Chip({ title, on, onPress }) {
  return h(Pressable, { onPress, style: [s.chip, { borderColor: on ? C.sky : C.line, backgroundColor: on ? '#0e2a3d' : 'transparent' }] },
    h(Text, { style: { color: on ? C.sky : C.dim, fontSize: 13, fontWeight: '600' } }, title));
}

export function Field({ label, value, onChangeText, secure, keyboard, placeholder, autoCap = 'none' }) {
  return h(View, { style: { marginBottom: 10 } },
    h(Label, { style: { marginBottom: 4 } }, label),
    h(TextInput, {
      style: s.input, value: String(value ?? ''), onChangeText, secureTextEntry: !!secure,
      keyboardType: keyboard || 'default', placeholder, placeholderTextColor: '#4b5b78',
      autoCapitalize: autoCap, autoCorrect: false,
    }));
}

export function Msg({ kind = 'info', children }) {
  if (!children) return null;
  const col = kind === 'error' ? C.red : kind === 'ok' ? C.green : C.amber;
  return h(View, { style: { borderLeftWidth: 3, borderLeftColor: col, backgroundColor: C.card2, padding: 10, borderRadius: 8, marginBottom: 10 } },
    h(Text, { style: { color: C.text, fontSize: 14 } }, children));
}

export function Dot({ on, color }) {
  return h(View, { style: { width: 10, height: 10, borderRadius: 5, backgroundColor: color || (on ? C.green : '#52607a'), marginRight: 8 } });
}

export function Progress({ percent, color }) {
  return h(View, { style: { height: 8, backgroundColor: C.card2, borderRadius: 4, overflow: 'hidden' } },
    h(View, { style: { width: `${Math.max(2, Math.min(100, percent))}%`, height: 8, backgroundColor: color || C.green } }));
}

export function Spin() { return h(ActivityIndicator, { color: C.sky, style: { margin: 24 } }); }

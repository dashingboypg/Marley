import React, { useState } from 'react';
import { View, ScrollView } from 'react-native';
import { C } from './theme';
import { h, Big, T, Field, Btn, Msg, Gap } from './ui';
import { api } from './api';

export default function Login({ onLogin }) {
  const [u, setU] = useState('');
  const [p, setP] = useState('');
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState('');

  async function go() {
    if (!u.trim() || !p) { setErr('Enter your username and password.'); return; }
    setBusy(true); setErr('');
    try {
      const r = await api.login(u.trim(), p);
      await onLogin(r);
    } catch (e) {
      setErr(e.message);
    } finally {
      setBusy(false);
    }
  }

  return h(ScrollView, { style: { flex: 1, backgroundColor: C.bg }, contentContainerStyle: { padding: 24, paddingTop: 80 }, keyboardShouldPersistTaps: 'handled' },
    h(Big, { color: C.sky }, 'Marley and Me'),
    h(T, { color: C.dim, style: { marginBottom: 28, marginTop: 4 } }, 'Your trading bots, in your pocket.'),
    h(Msg, { kind: 'error' }, err),
    h(Field, { label: 'Username', value: u, onChangeText: setU }),
    h(Field, { label: 'Password', value: p, onChangeText: setP, secure: true }),
    h(Gap, { n: 6 }),
    h(Btn, { title: busy ? 'Signing in...' : 'Sign in', onPress: go, disabled: busy }),
    h(Gap, { n: 18 }),
    h(T, { color: C.dim, size: 13 }, 'Your Delta keys never reach this phone. They stay on the server.'));
}

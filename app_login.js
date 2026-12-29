import React, { useState } from 'react';
import { ScrollView } from 'react-native';
import { C } from './theme';
import { h, Big, T, Field, Btn, Msg, Gap } from './ui';
import { api } from './api';

export default function Login({ onLogin }) {
  const [mode, setMode] = useState('in');          // 'in' | 'up'
  const [u, setU] = useState('');
  const [p, setP] = useState('');
  const [p2, setP2] = useState('');
  const [code, setCode] = useState('');
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState('');

  const switchTo = (m) => { setMode(m); setErr(''); setP(''); setP2(''); };

  async function signIn() {
    if (!u.trim() || !p) { setErr('Enter your username and password.'); return; }
    setBusy(true); setErr('');
    try { await onLogin(await api.login(u.trim(), p)); } catch (e) { setErr(e.message); } finally { setBusy(false); }
  }

  async function signUp() {
    if (!code.trim()) { setErr('Enter your invite code.'); return; }
    if (!u.trim()) { setErr('Choose a username.'); return; }
    if (p.length < 12) { setErr('The password needs at least 12 characters.'); return; }
    if (p !== p2) { setErr('The two passwords are different.'); return; }
    setBusy(true); setErr('');
    try { await onLogin(await api.signup(code.trim(), u.trim(), p)); } catch (e) { setErr(e.message); } finally { setBusy(false); }
  }

  const up = mode === 'up';
  return h(ScrollView, { style: { flex: 1, backgroundColor: C.bg }, contentContainerStyle: { padding: 24, paddingTop: 70 }, keyboardShouldPersistTaps: 'handled' },
    h(Big, { color: C.sky }, 'Marley and Me'),
    h(T, { color: C.dim, style: { marginBottom: 26, marginTop: 4 } }, up ? 'Create your account with an invite code.' : 'Your trading bots, in your pocket.'),
    h(Msg, { kind: 'error' }, err),
    up ? h(Field, { label: 'Invite code', value: code, onChangeText: setCode, autoCap: 'characters', placeholder: 'XXXXX-XXXXX' }) : null,
    h(Field, { label: up ? 'Choose a username' : 'Username', value: u, onChangeText: setU }),
    h(Field, { label: up ? 'Password (12 or more characters)' : 'Password', value: p, onChangeText: setP, secure: true }),
    up ? h(Field, { label: 'Password again', value: p2, onChangeText: setP2, secure: true }) : null,
    h(Gap, { n: 6 }),
    up
      ? h(Btn, { title: busy ? 'Creating...' : 'Create account', onPress: signUp, disabled: busy })
      : h(Btn, { title: busy ? 'Signing in...' : 'Sign in', onPress: signIn, disabled: busy }),
    h(Gap, { n: 10 }),
    h(Btn, { title: up ? 'I already have an account' : 'Create account with an invite code', kind: 'ghost', onPress: () => switchTo(up ? 'in' : 'up'), disabled: busy }),
    h(Gap, { n: 18 }),
    h(T, { color: C.dim, size: 13 }, 'Your Delta keys never reach this phone. They stay on the server.'));
}

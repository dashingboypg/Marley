import React, { useState } from 'react';
import { View, ScrollView, Alert } from 'react-native';
import { C, PAD } from './theme';
import { h, Card, Row, Label, T, Btn, Field, Msg, Gap, Dot } from './ui';
import * as Clipboard from 'expo-clipboard';
import { api } from './api';

const SERVER_IP = '13.201.138.94';

function ChangePassword({ onToken }) {
  const [o, setO] = useState(''); const [n, setN] = useState(''); const [n2, setN2] = useState('');
  const [busy, setBusy] = useState(false); const [msg, setMsg] = useState(null);
  async function go() {
    if (n.length < 12) { setMsg({ kind: 'error', text: 'The new password needs at least 12 characters.' }); return; }
    if (n !== n2) { setMsg({ kind: 'error', text: 'The two new passwords are different.' }); return; }
    setBusy(true); setMsg(null);
    try {
      const r = await api.password(o, n);
      if (r && r.token) await onToken(r.token);
      setO(''); setN(''); setN2('');
      setMsg({ kind: 'ok', text: 'Password changed.' });
    } catch (e) { setMsg({ kind: 'error', text: e.message }); } finally { setBusy(false); }
  }
  return h(Card, null,
    h(Label, null, 'Change password'), h(Gap, { n: 8 }),
    h(Field, { label: 'Current password', value: o, onChangeText: setO, secure: true }),
    h(Field, { label: 'New password (12+ characters)', value: n, onChangeText: setN, secure: true }),
    h(Field, { label: 'New password again', value: n2, onChangeText: setN2, secure: true }),
    msg ? h(Msg, { kind: msg.kind }, msg.text) : null,
    h(Btn, { title: busy ? 'Changing...' : 'Change password', onPress: go, disabled: busy }));
}

const EMPTY = { label: '', api_key: '', api_secret: '', symbol: '', step: '', max_position: '', leverage: '1' };

function AddAccount({ onAdded }) {
  const [open, setOpen] = useState(false);
  const [f, setF] = useState(EMPTY);
  const [busy, setBusy] = useState(false); const [msg, setMsg] = useState(null);
  const set = (k) => (v) => setF({ ...f, [k]: v });
  const [copied, setCopied] = useState(false);
  async function copyIp() {
    try { await Clipboard.setStringAsync(SERVER_IP); setCopied(true); setTimeout(() => setCopied(false), 2000); } catch (e) {}
  }

  async function go() {
    setBusy(true); setMsg(null);
    try {
      const body = {
        label: f.label.trim(), api_key: f.api_key.trim(), api_secret: f.api_secret.trim(),
        symbol: f.symbol.trim().toUpperCase(), step: f.step.trim(), max_position: f.max_position.trim(), leverage: f.leverage.trim() || '1',
      };
      const r = await api.addAccount(body);
      setF(EMPTY); setOpen(false);
      setMsg({ kind: 'ok', text: `Added ${r.name || body.label}. Open it and press Start when you are ready.` });
      await onAdded();
    } catch (e) {
      const fl = e.fields ? ' ' + Object.entries(e.fields).map(([k, v]) => `${k}: ${v}`).join('; ') : '';
      setMsg({ kind: 'error', text: e.message + fl });
    } finally { setBusy(false); }
  }

  return h(Card, null,
    h(Label, null, 'Add a Delta account'), h(Gap, { n: 8 }),
    h(View, { style: { backgroundColor: C.card2, borderRadius: 12, padding: 12, marginBottom: 10 } },
      h(Label, null, 'Whitelist this IP in Delta'),
      h(Row, { style: { justifyContent: 'space-between', marginTop: 6 } },
        h(T, { bold: true, size: 20, color: C.sky }, SERVER_IP),
        h(Btn, { title: copied ? 'Copied' : 'Copy', kind: 'ghost', onPress: copyIp, style: { paddingVertical: 8 } }))),
    msg ? h(Msg, { kind: msg.kind }, msg.text) : null,
    !open ? h(Btn, { title: 'Add account', kind: 'ghost', onPress: () => setOpen(true) }) : h(View, null,
      h(T, { color: C.dim, size: 13, style: { marginBottom: 10 } }, 'Use a Delta API key with trade permission only (no withdrawal), with the IP above whitelisted. The key is stored safely on the server and is never shown again.'),
      h(Field, { label: 'Name for this account (e.g. Sox)', value: f.label, onChangeText: set('label') }),
      h(Field, { label: 'API key', value: f.api_key, onChangeText: set('api_key') }),
      h(Field, { label: 'API secret', value: f.api_secret, onChangeText: set('api_secret'), secure: true }),
      h(Field, { label: 'Instrument (e.g. SOXLBUSD)', value: f.symbol, onChangeText: set('symbol'), autoCap: 'characters' }),
      h(Field, { label: 'Step (price gap between lots)', value: f.step, onChangeText: set('step'), keyboard: 'decimal-pad' }),
      h(Field, { label: 'Max position (lots)', value: f.max_position, onChangeText: set('max_position'), keyboard: 'numeric' }),
      h(Field, { label: 'Leverage', value: f.leverage, onChangeText: set('leverage'), keyboard: 'numeric' }),
      h(Row, null,
        h(Btn, { title: busy ? 'Checking the key...' : 'Add', onPress: go, disabled: busy, style: { flex: 1 } }),
        h(Gap, { n: 8 }),
        h(Btn, { title: 'Cancel', kind: 'ghost', onPress: () => setOpen(false), disabled: busy, style: { flex: 1 } }))));
}

export default function Account({ username, bots, onToken, onLogout, onChanged }) {
  const [msg, setMsg] = useState(null);

  function remove(name) {
    Alert.alert('Remove ' + name + '?', 'This deletes the account from the server. The bot must be stopped first. Orders on Delta are not touched.', [
      { text: 'Cancel', style: 'cancel' },
      { text: 'Remove', style: 'destructive', onPress: async () => {
        try { await api.removeAccount(name); setMsg({ kind: 'ok', text: name + ' removed.' }); await onChanged(); }
        catch (e) { setMsg({ kind: 'error', text: e.status === 409 ? 'Stop ' + name + ' first, then remove it.' : e.message }); }
      } },
    ]);
  }

  return h(ScrollView, { style: { flex: 1 }, contentContainerStyle: { padding: PAD }, keyboardShouldPersistTaps: 'handled' },
    h(Card, null,
      h(Label, null, 'Signed in as'), h(T, { bold: true, size: 18 }, username),
      h(Gap, { n: 10 }), h(Btn, { title: 'Sign out', kind: 'ghost', onPress: onLogout })),
    msg ? h(Msg, { kind: msg.kind }, msg.text) : null,
    h(Card, null,
      h(Label, null, 'Your accounts'), h(Gap, { n: 8 }),
      bots.length === 0 ? h(T, { color: C.dim }, 'None yet.') : bots.map((b) => h(Row, { key: b.name, style: { justifyContent: 'space-between', paddingVertical: 6 } },
        h(Row, null, h(Dot, { on: b.running }), h(T, null, b.name)),
        h(Btn, { title: 'Remove', kind: 'ghost', onPress: () => remove(b.name), style: { paddingVertical: 6 } })))),
    h(AddAccount, { onAdded: onChanged }),
    h(ChangePassword, { onToken }));
}

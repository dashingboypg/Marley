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

const EMPTY = { label: '', api_key: '', api_secret: '' };

// Step 1: the API key and secret, once. Settings (instrument, step...) are set on the Bot screen next.
function AddAccount({ onKeysAdded }) {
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
      const r = await api.addKeys(f.label.trim(), f.api_key.trim(), f.api_secret.trim());
      setF(EMPTY); setOpen(false);
      await onKeysAdded(r.name);
    } catch (e) {
      setMsg({ kind: 'error', text: e.message });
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
      h(T, { color: C.dim, size: 13, style: { marginBottom: 10 } }, 'Step 1 of 2: the keys. Use a Delta API key with trade permission only (no withdrawal) and the IP above whitelisted. The key is checked with Delta and stored safely on the server. It is never shown again. Step 2, the instrument and settings, comes right after.'),
      h(Field, { label: 'Name for this account (letters and digits, e.g. Sox)', value: f.label, onChangeText: set('label') }),
      h(Field, { label: 'API key', value: f.api_key, onChangeText: set('api_key') }),
      h(Field, { label: 'API secret', value: f.api_secret, onChangeText: set('api_secret'), secure: true }),
      h(Row, null,
        h(Btn, { title: busy ? 'Checking the key...' : 'Check and save keys', onPress: go, disabled: busy, style: { flex: 1 } }),
        h(Gap, { n: 8 }),
        h(Btn, { title: 'Cancel', kind: 'ghost', onPress: () => setOpen(false), disabled: busy, style: { flex: 1 } }))));
}

// Admin only: one-time invite codes for friends
function Invites() {
  const [code, setCode] = useState(null);
  const [list, setList] = useState([]);
  const [busy, setBusy] = useState(false); const [msg, setMsg] = useState(null);
  const [copied, setCopied] = useState(false);

  const load = async () => { try { setList((await api.invites()).invites); } catch (e) {} };
  React.useEffect(() => { load(); }, []);

  async function make() {
    setBusy(true); setMsg(null);
    try { const r = await api.makeInvite(); setCode(r); setCopied(false); await load(); }
    catch (e) { setMsg({ kind: 'error', text: e.message }); } finally { setBusy(false); }
  }
  async function copy() {
    const days = Math.max(1, Math.round((code.expires * 1000 - Date.now()) / 86400000));
    try { await Clipboard.setStringAsync(`Marley and Me invite code: ${code.code} (works once, valid ${days} days)`); setCopied(true); } catch (e) {}
  }
  const when = (t) => new Date(t * 1000).toLocaleDateString('en-IN', { day: 'numeric', month: 'short' });

  return h(Card, null,
    h(Label, null, 'Invite a friend'), h(Gap, { n: 8 }),
    msg ? h(Msg, { kind: msg.kind }, msg.text) : null,
    code ? h(View, { style: { backgroundColor: C.card2, borderRadius: 12, padding: 12, marginBottom: 10 } },
      h(Label, null, 'Send this code (shown only now)'),
      h(Row, { style: { justifyContent: 'space-between', marginTop: 6 } },
        h(T, { bold: true, size: 22, color: C.green }, code.code),
        h(Btn, { title: copied ? 'Copied' : 'Copy', kind: 'ghost', onPress: copy, style: { paddingVertical: 8 } })),
      h(T, { color: C.dim, size: 12, style: { marginTop: 6 } }, 'Works once. Expires ' + when(code.expires) + '.')) : null,
    h(Btn, { title: busy ? 'Making...' : 'Make an invite code', kind: 'ghost', onPress: make, disabled: busy }),
    list.length ? h(View, { style: { marginTop: 12 } },
      h(Label, null, 'Recent codes'),
      list.slice(0, 6).map((i) => h(Row, { key: i.id, style: { justifyContent: 'space-between', paddingVertical: 4 } },
        h(T, { color: C.dim, size: 13 }, 'Made ' + when(i.created)),
        h(T, { size: 13, color: i.state === 'used' ? C.green : i.state === 'expired' ? C.dim : C.sky },
          i.state === 'used' ? 'Used by ' + i.used_by : i.state === 'expired' ? 'Expired' : 'Open until ' + when(i.expires))))) : null);
}

export default function Account({ username, admin, bots, onToken, onLogout, onChanged, onKeysAdded }) {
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
    h(AddAccount, { onKeysAdded }),
    admin ? h(Invites) : null,
    h(ChangePassword, { onToken }));
}

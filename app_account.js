import React, { useState } from 'react';
import { View, ScrollView, Alert, Linking } from 'react-native';
import { C, PAD } from './theme';
import { h, Card, Row, Label, T, Btn, Field, Msg, Gap, Dot } from './ui';
import * as Clipboard from 'expo-clipboard';
import { api } from './api';
import { updateState } from './logic';

const SERVER_IP = '13.201.138.94';
const BUILD = '__BUILD__';                       // the build workflow writes this build's number here
const RELEASE = 'https://api.github.com/repos/dashingboypg/Marley/releases/tags/latest';

// Everyone: is there a newer app? One tap downloads it; Android then asks you to tap Install (it cannot install silently).
function AppUpdate() {
  const [st, setSt] = useState(null);             // { state, url } | { error }
  const [busy, setBusy] = useState(false);
  async function check() {
    setBusy(true);
    try {
      const res = await fetch(RELEASE, { headers: { Accept: 'application/vnd.github+json' } });
      if (!res.ok) throw new Error('no release');
      const j = await res.json();
      const a = (j.assets || []).find((x) => /\.apk$/i.test(x.name));
      if (!a) throw new Error('no apk');
      setSt({ state: updateState(BUILD, j.body), url: a.browser_download_url });
    } catch (e) { setSt({ error: true }); } finally { setBusy(false); }
  }
  React.useEffect(() => { check(); }, []);
  const known = /^\d+$/.test(BUILD);
  return h(Card, null,
    h(Label, null, 'App version'), h(Gap, { n: 6 }),
    h(T, null, known ? 'This app is build ' + BUILD + '.' : 'This copy does not know its build number.'),
    st && st.error ? h(T, { color: C.dim, size: 13, style: { marginTop: 6 } }, 'Could not check for a newer app just now.') : null,
    st && st.state === 'same' ? h(T, { color: C.green, style: { marginTop: 6 } }, 'You have the newest app.') : null,
    st && st.state === 'new' ? h(T, { color: C.sky, style: { marginTop: 6 } }, 'A newer app is ready.') : null,
    st && st.state === 'unknown' ? h(T, { color: C.dim, size: 13, style: { marginTop: 6 } }, 'The newest app is ready to download if you want it.') : null,
    h(Gap, { n: 8 }),
    st && (st.state === 'new' || st.state === 'unknown') ? h(Btn, { title: 'Download the update', onPress: () => Linking.openURL(st.url) }) : null,
    h(Btn, { title: busy ? 'Checking...' : 'Check again', kind: 'ghost', onPress: check, disabled: busy, style: { marginTop: 8 } }),
    st && (st.state === 'new' || st.state === 'unknown') ? h(T, { color: C.dim, size: 12, style: { marginTop: 8 } }, 'Your phone downloads the file, then asks you to open it and tap Install. Your login and settings stay.') : null);
}

// Admin only: pull the newest code onto the server and restart the login server. Running bots are not touched.
function ServerUpdate() {
  const [info, setInfo] = useState(null);
  const [busy, setBusy] = useState(false); const [msg, setMsg] = useState(null);
  const started = React.useRef(0);
  const load = async () => { try { setInfo(await api.updateStatus()); } catch (e) { setInfo((i) => i); } };
  React.useEffect(() => { load(); }, []);
  React.useEffect(() => {                         // while it runs, look again every few seconds (the server restarts once, so one look can fail)
    if (!busy && !(info && info.running)) return undefined;
    const t = setInterval(load, 4000);
    return () => clearInterval(t);
  }, [busy, info && info.running]);
  // finished (or gave up: not running 8 seconds after the tap) -> the button comes back; the log shows what happened
  React.useEffect(() => { if (busy && info && !info.running && Date.now() - started.current > 8000) setBusy(false); }, [info]);
  function go() {
    Alert.alert('Update the server?', 'It pulls the newest code and restarts the login server for a few seconds. Running bots keep running on their old code until you restart them.', [
      { text: 'Cancel', style: 'cancel' },
      { text: 'Update', onPress: async () => {
        setBusy(true); setMsg(null); started.current = Date.now();
        try { await api.updateServer(); setTimeout(load, 3000); }
        catch (e) { setBusy(false); setMsg({ kind: 'error', text: e.message }); }
      } },
    ]);
  }
  const running = busy || (info && info.running);
  const done = info && info.log.some((x) => /UPDATE DONE/.test(x));
  return h(Card, null,
    h(Label, null, 'Server'), h(Gap, { n: 6 }),
    info && info.version ? h(T, { size: 13 }, info.version) : null,
    msg ? h(Msg, { kind: msg.kind }, msg.text) : null,
    running ? h(T, { color: C.sky, style: { marginTop: 6 } }, 'Updating... this takes about a minute.') : null,
    !running && done ? h(T, { color: C.green, style: { marginTop: 6 } }, 'The server is updated.') : null,
    info && info.log.length ? h(T, { color: C.dim, size: 11, selectable: true, style: { marginTop: 6 } }, info.log.join('\n')) : null,
    h(Gap, { n: 8 }),
    h(Btn, { title: running ? 'Updating...' : 'Update the server', kind: 'ghost', onPress: go, disabled: !!running }));
}

function ChangePassword({ onToken }) {
  const [o, setO] = useState(''); const [n, setN] = useState(''); const [n2, setN2] = useState('');
  const [busy, setBusy] = useState(false); const [msg, setMsg] = useState(null);
  async function go() {
    if (n.length < 8) { setMsg({ kind: 'error', text: 'The new password needs at least 8 characters.' }); return; }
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
    h(Field, { label: 'New password (8+ characters)', value: n, onChangeText: setN, secure: true }),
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
    try { await Clipboard.setStringAsync(`Meryl invite code: ${code.code} (works once, valid ${days} days)`); setCopied(true); } catch (e) {}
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
    h(ChangePassword, { onToken }),
    h(AppUpdate),
    admin ? h(ServerUpdate) : null);
}

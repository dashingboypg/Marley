import React, { useState, useEffect, useCallback, useRef } from 'react';
import { View, Text, Pressable, Alert, StatusBar, ActivityIndicator } from 'react-native';
import { SafeAreaProvider, SafeAreaView } from 'react-native-safe-area-context';
import * as SecureStore from 'expo-secure-store';
import { C } from './src/theme';
import { h } from './src/ui';
import { api, setToken, setAuthFail } from './src/api';
import Login from './src/login';
import Home from './src/home';
import Bot from './src/bot';
import Analyze from './src/analyze';
import Strategy from './src/strategy';
import Alerts from './src/alerts';
import Account from './src/account';

const KEY = 'marley_session';
const TABS = [['home', 'Home', '\u{1F3E0}'], ['bot', 'Bot', '\u{1F916}'], ['strategy', 'Strategy', '\u{1F3AF}'], ['analyze', 'Analyze', '\u{1F4CA}'], ['alerts', 'Alerts', '\u{1F514}'], ['account', 'Account', '\u{1F464}']];

export default function App() {
  const [boot, setBoot] = useState(true);
  const [session, setSession] = useState(null);       // {token, username}
  return h(SafeAreaProvider, null,
    h(StatusBar, { barStyle: 'light-content', backgroundColor: C.bg }),
    h(SafeAreaView, { style: { flex: 1, backgroundColor: C.bg } },
      boot ? h(Boot, { setBoot, setSession })
        : session ? h(Main, { session, setSession })
          : h(Login, { onLogin: async (r) => {
              setToken(r.token);
              const s = { token: r.token, username: r.username, admin: !!r.admin };
              try { await SecureStore.setItemAsync(KEY, JSON.stringify(s)); } catch (e) {}
              setSession(s);
            } })));
}

function Boot({ setBoot, setSession }) {
  useEffect(() => {
    (async () => {
      try {
        const raw = await SecureStore.getItemAsync(KEY);
        if (raw) {
          const s = JSON.parse(raw);
          setToken(s.token);
          try { const me = await api.me(); setSession({ ...s, admin: !!me.admin }); } catch (e) { setToken(null); }
        }
      } catch (e) {}
      setBoot(false);
    })();
  }, []);
  return h(View, { style: { flex: 1, alignItems: 'center', justifyContent: 'center' } }, h(ActivityIndicator, { color: C.sky }));
}

function Main({ session, setSession }) {
  const [tab, setTab] = useState('home');
  const [bots, setBots] = useState([]);
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState({});
  const [selected, setSelected] = useState(null);

  const logout = useCallback(async () => {
    setToken(null);
    try { await SecureStore.deleteItemAsync(KEY); } catch (e) {}
    setSession(null);
  }, []);
  useEffect(() => { setAuthFail(logout); return () => setAuthFail(null); }, [logout]);

  const refresh = useCallback(async () => {
    setLoading(true);
    try { const r = await api.bots(); setBots(r.bots || []); setError(''); }
    catch (e) { setError(e.message); } finally { setLoading(false); }
  }, []);
  useEffect(() => { refresh(); const t = setInterval(refresh, 20000); return () => clearInterval(t); }, [refresh]);

  const onToken = async (token) => {
    setToken(token);
    const s = { token, username: session.username, admin: session.admin };
    try { await SecureStore.setItemAsync(KEY, JSON.stringify(s)); } catch (e) {}
    setSession(s);
  };

  // run an action; stopping asks first
  const act = useCallback((name, action) => new Promise((resolve) => {
    const run = async () => {
      setBusy((b) => ({ ...b, [name]: true }));
      try {
        const fn = { start: api.start, restart: api.restart, stop: api.stop, 'stop-keep-orders': api.stopKeep }[action];
        await fn(name);
      } catch (e) { Alert.alert('Could not ' + action, e.message); }
      finally { setBusy((b) => ({ ...b, [name]: false })); await refresh(); resolve(); }
    };
    const ask = {
      stop: ['Stop ' + name + '?', 'The bot stops and cancels its open orders on Delta. Your lots stay held.'],
      restart: ['Restart ' + name + '?', 'This cancels its orders and lays the grid again from your position at the current price.'],
      'stop-keep-orders': ['Stop ' + name + ' and keep its orders?', 'Its orders stay on Delta with nobody watching them.'],
    }[action];
    if (!ask) { run(); return; }
    Alert.alert(ask[0], ask[1], [{ text: 'Cancel', style: 'cancel', onPress: resolve }, { text: 'Yes', style: action === 'start' ? 'default' : 'destructive', onPress: run }]);
  }), [refresh]);

  const names = bots.map((b) => b.name);
  const onKeysAdded = async (name) => { await refresh(); setSelected(name); setTab('bot'); };
  const symbols = [...new Set(bots.map((b) => b.state && b.state.symbol).filter(Boolean))];
  const openBot = (n) => { setSelected(n); setTab('bot'); };
  const row = bots.find((b) => b.name === (selected && names.includes(selected) ? selected : names[0]));

  let body;
  if (tab === 'home') body = h(Home, { bots, error, loading, onRefresh: refresh, onOpen: openBot, act, busy });
  else if (tab === 'bot') body = h(Bot, { names, selected, setSelected, row, act, busy, refreshBots: refresh });
  else if (tab === 'strategy') body = h(Strategy, { names, bots, refreshBots: refresh, onOpenBot: openBot });
  else if (tab === 'analyze') body = h(Analyze, { symbols, names });
  else if (tab === 'alerts') body = h(Alerts, { names });
  else body = h(Account, { username: session.username, admin: session.admin, bots, onToken, onLogout: logout, onChanged: refresh, onKeysAdded });

  return h(View, { style: { flex: 1 } },
    h(View, { style: { flex: 1 } }, body),
    h(View, { style: { flexDirection: 'row', borderTopWidth: 1, borderTopColor: C.line, backgroundColor: C.card } },
      TABS.map(([k, t, icon]) => h(Pressable, { key: k, onPress: () => setTab(k), style: { flex: 1, paddingVertical: 8, alignItems: 'center' } },
        h(Text, { style: { fontSize: 20, opacity: tab === k ? 1 : 0.45 } }, icon),
        h(Text, { style: { color: tab === k ? C.sky : C.dim, fontWeight: tab === k ? '700' : '500', fontSize: 11, marginTop: 2 } }, t)))));
}

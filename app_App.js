import React, { useState, useEffect, useCallback, useRef } from 'react';
import { View, Text, Pressable, Alert, StatusBar, ActivityIndicator, BackHandler } from 'react-native';
import { SafeAreaProvider, SafeAreaView } from 'react-native-safe-area-context';
import * as SecureStore from 'expo-secure-store';
import { C } from './src/theme';
import { h, Icon, usePoll } from './src/ui';
import { api, setToken, setAuthFail } from './src/api';
import Login from './src/login';
import Home from './src/home';
import Bot from './src/bot';
import Analyze from './src/analyze';
import Strategy from './src/strategy';
import Once from './src/once';
import Outlook from './src/outlook';
import Alerts from './src/alerts';
import Account from './src/account';

const KEY = 'marley_session';
const TITLES = { home: 'Meryl', bot: 'Bot', strategy: 'Strategy', analyze: 'Analyze', once: 'Place orders once', outlook: 'Outlook', alerts: 'Alerts', account: 'Account' };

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
  usePoll(refresh, 60000);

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
        const fn = { start: api.start, restart: api.restart, repair: api.repair, fresh: api.fresh, stop: api.stop, 'stop-keep-orders': api.stopKeep }[action];
        await fn(name);
      } catch (e) { Alert.alert(action === 'repair' || action === 'restart' ? 'Not restarted' : 'Could not ' + action, e.message.replace(/^command failed: /, '')); }
      finally { setBusy((b) => ({ ...b, [name]: false })); await refresh(); resolve(); }
    };
    const ask = {
      stop: ['Stop ' + name + '?', 'The bot stops and cancels its open orders on Delta. Your lots stay held.'],
      restart: ['Restart ' + name + '?', 'It cancels only this bot\'s own orders and lays them again at the SAME saved prices. The grid does not move. Lots you bought or sold by hand are taken into account. Your lots are never touched.'],
      fresh: ['Start a fresh grid for ' + name + '?', 'This throws away the saved sell prices: it cancels the bot\'s orders and lays a NEW grid from your position at today\'s price. Use it only when you want the grid to move.'],
      repair: ['Repair ' + name + '?', 'It cancels only this bot\'s own orders and lays them again at the SAME saved prices. If Delta and the bot disagree about your lots it changes nothing and tells you why. Your lots are never touched.'],
      'stop-keep-orders': ['Stop ' + name + ' and keep its orders?', 'Its orders stay on Delta with nobody watching them.'],
    }[action];
    if (!ask) { run(); return; }
    Alert.alert(ask[0], ask[1], [{ text: 'Cancel', style: 'cancel', onPress: resolve }, { text: 'Yes', style: action === 'start' || action === 'repair' || action === 'restart' ? 'default' : 'destructive', onPress: run }]);
  }), [refresh]);

  // phone's back button: any screen goes back to Home, Home closes the app as usual
  useEffect(() => {
    const sub = BackHandler.addEventListener('hardwareBackPress', () => { if (tab !== 'home') { setTab('home'); return true; } return false; });
    return () => sub.remove();
  }, [tab]);

  const names = bots.map((b) => b.name);
  const notices = bots.reduce((n, b) => n + ((b.state && b.state.alerts) || []).length, 0);
  const onKeysAdded = async (name) => { await refresh(); setSelected(name); setTab('bot'); };
  const symbols = [...new Set(bots.map((b) => b.state && b.state.symbol).filter(Boolean))];
  const openBot = (n) => { setSelected(n); setTab('bot'); };
  const row = bots.find((b) => b.name === (selected && names.includes(selected) ? selected : names[0]));

  let body;
  if (tab === 'home') body = h(Home, { bots, error, loading, onRefresh: refresh, onOpen: openBot, act, busy, go: setTab });
  else if (tab === 'bot') body = h(Bot, { names, selected, setSelected, row, act, busy, refreshBots: refresh });
  else if (tab === 'strategy') body = h(Strategy, { names, bots, refreshBots: refresh, onOpenBot: openBot });
  else if (tab === 'once') body = h(Once, { names });
  else if (tab === 'outlook') body = h(Outlook, { symbols, names });
  else if (tab === 'analyze') body = h(Analyze, { symbols, names });
  else if (tab === 'alerts') body = h(Alerts, { names });
  else body = h(Account, { username: session.username, admin: session.admin, bots, onToken, onLogout: logout, onChanged: refresh, onKeysAdded });

  const barBtn = { width: 44, height: 44, alignItems: 'center', justifyContent: 'center' };
  return h(View, { style: { flex: 1 } },
    h(View, { style: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', paddingHorizontal: 8, paddingTop: 4, paddingBottom: 2 } },
      tab === 'home'
        ? h(Pressable, { onPress: () => setTab('account'), style: barBtn, accessibilityLabel: 'Account' }, h(Icon, { name: 'user', color: C.text, size: 28 }))
        : h(Pressable, { onPress: () => setTab('home'), style: barBtn, accessibilityLabel: 'Back' }, h(Icon, { name: 'back', color: C.text, size: 26 })),
      h(Text, { style: { color: C.text, fontSize: 18, fontWeight: '700', letterSpacing: tab === 'home' ? 1 : 0 } }, TITLES[tab]),
      h(Pressable, { onPress: () => setTab('alerts'), style: barBtn, accessibilityLabel: 'Alerts' },
        h(Icon, { name: 'bell', color: tab === 'alerts' ? C.sky : C.text, size: 26 }),
        notices > 0 ? h(View, { style: { position: 'absolute', top: 5, right: 4, minWidth: 18, height: 18, borderRadius: 9, backgroundColor: C.red, alignItems: 'center', justifyContent: 'center', paddingHorizontal: 4 } },
          h(Text, { style: { color: '#fff', fontSize: 11, fontWeight: '700' } }, notices > 9 ? '9+' : String(notices))) : null)),
    h(View, { style: { flex: 1 } }, body));
}

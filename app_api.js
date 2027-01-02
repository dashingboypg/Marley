export const BASE = 'https://marleyandme.in';
export const memo = { contract: {}, instruments: null };      // lot sizes seen on the Bot screen, reused by Analyze

let token = null;
let onAuthFail = null;
export const setToken = (t) => { token = t; };
export const setAuthFail = (f) => { onAuthFail = f; };

async function call(method, path, body, ms = 40000) {
  const ctl = new AbortController();
  const timer = setTimeout(() => ctl.abort(), ms);
  let res;
  try {
    res = await fetch(BASE + path, {
      method,
      headers: { 'Content-Type': 'application/json', ...(token ? { Authorization: 'Bearer ' + token } : {}) },
      body: body === undefined ? undefined : JSON.stringify(body),
      signal: ctl.signal,
    });
  } catch (e) {
    throw new Error(e && e.name === 'AbortError' ? 'The server took too long to answer.' : 'Cannot reach the server. Check your internet.');
  } finally {
    clearTimeout(timer);
  }
  let j = null;
  try { j = await res.json(); } catch (e) { j = null; }
  if (res.status === 401 && path !== '/api/login' && path !== '/api/password') {
    if (onAuthFail) onAuthFail();
    throw new Error('Please sign in again.');
  }
  if (!res.ok) {
    const err = new Error((j && j.error) || `Something went wrong (${res.status})`);
    err.status = res.status;
    err.fields = j && j.fields;
    throw err;
  }
  return j;
}

const enc = encodeURIComponent;
export const api = {
  login: (username, password) => call('POST', '/api/login', { username, password }),
  me: () => call('GET', '/api/me'),
  signup: (code, username, password) => call('POST', '/api/signup', { code, username, password }),
  makeInvite: () => call('POST', '/api/invites', {}),
  invites: () => call('GET', '/api/invites'),
  updateStatus: () => call('GET', '/api/admin/update'),
  updateServer: () => call('POST', '/api/admin/update', {}),
  onceState: (name, symbol, leverage) => call('GET', `/api/onetime/${enc(name)}?symbol=${enc(symbol || '')}&leverage=${enc(leverage || '')}`),
  oncePreview: (name, body) => call('POST', `/api/onetime/${enc(name)}/preview`, body),
  oncePlace: (name, body) => call('POST', `/api/onetime/${enc(name)}/place`, { ...body, confirm: true }, 150000),
  onceCancel: (name, body) => call('POST', `/api/onetime/${enc(name)}/cancel`, body || {}, 150000),
  instruments: () => call('GET', '/api/instruments'),
  addKeys: (label, api_key, api_secret) => call('POST', '/api/accounts/keys', { label, api_key, api_secret }),
  bots: () => call('GET', '/api/bots'),
  info: (name) => call('GET', `/api/bots/${enc(name)}/info`),
  start: (name) => call('POST', `/api/bots/${enc(name)}/start`, {}),
  repair: (name) => call('POST', `/api/bots/${enc(name)}/repair`, {}, 150000),
  restart: (name) => call('POST', `/api/bots/${enc(name)}/restart`, {}, 150000),
  fresh: (name) => call('POST', `/api/bots/${enc(name)}/fresh`, {}, 150000),
  stop: (name) => call('POST', `/api/bots/${enc(name)}/stop`, { confirm: name }),
  stopKeep: (name) => call('POST', `/api/bots/${enc(name)}/stop-keep-orders`, { confirm: name }),
  saveSettings: (name, settings) => call('PUT', `/api/bots/${enc(name)}/settings`, { settings }),
  moves: (symbol, size, days, candle, bottom, levels, start, counter) =>
    call('GET', `/api/moves?symbol=${enc(symbol)}&size=${enc(size)}&days=${enc(days)}&candle=${enc(candle)}${bottom ? `&bottom=${enc(bottom)}` : ''}${levels ? `&levels=${enc(levels)}` : ''}${start ? '&start=1' : ''}${counter ? `&counter=${enc(counter)}` : ''}`, undefined, 240000),
  outlook: (q) =>
    call('GET', '/api/outlook?' + Object.entries(q).filter(([, v]) => v !== '' && v !== undefined && v !== null && v !== 0).map(([k, v]) => `${k}=${enc(v)}`).join('&'), undefined, 240000),
  outlookLog: () => call('GET', '/api/outlook/log'),
  reality: (name) => call('GET', `/api/bots/${enc(name)}/reality`, undefined, 240000),
  plan: (name, symbol, isNew) =>
    call('GET', `/api/bots/${enc(name)}/plan${symbol ? `?symbol=${enc(symbol)}${isNew ? '&new=1' : ''}` : ''}`),
  rangeCycles: (symbol, top, bottom, step, days, counter) =>
    call('GET', `/api/plan/range?symbol=${enc(symbol)}&top=${enc(top)}&bottom=${enc(bottom)}&step=${enc(step)}&days=${enc(days)}${counter ? `&counter=${enc(counter)}` : ''}`, undefined, 240000),
  cloneAccount: (from, label, symbol) => call('POST', '/api/accounts/clone', { from, label, symbol }),
  daily: (days) => call('GET', `/api/daily?days=${enc(days)}`),
  dailyBot: (name, days) => call('GET', `/api/bots/${enc(name)}/daily?days=${enc(days)}`),
  money: () => call('GET', '/api/accounts/money'),
  home: () => call('GET', '/api/home'),
  check: (name) => call('GET', `/api/bots/${enc(name)}/check`),
  password: (oldPw, newPw) => call('POST', '/api/password', { old: oldPw, new: newPw }),
  addAccount: (b) => call('POST', '/api/accounts', b),
  removeAccount: (name) => call('DELETE', `/api/accounts/${enc(name)}`, { confirm: name }),
};

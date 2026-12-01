import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { FolderPlus, Plus, RefreshCw, Star, Trash2 } from 'lucide-react';
import DataNavigation from '../components/DataNavigation.jsx';
import { BACKEND_API_BASE_URL, getApiSymbol, getAuthHeaders, marketConfigs } from '../lib/portfolioCore.jsx';

const AUTO_REFRESH_MS = 60_000;
const MANUAL_REFRESH_COOLDOWN_MS = 10_000;
const defaultGroups = [
  { id: 'core', name: '核心关注', symbols: [] },
  { id: 'cn', name: 'A股观察', symbols: [] },
  { id: 'hk', name: '港股观察', symbols: [] },
  { id: 'us', name: '美股观察', symbols: [] },
];

function readState() { return { groups: defaultGroups, activeGroupId: 'core' }; }

function normalizeSymbol(symbol, market) {
  const raw = String(symbol || '').trim();
  if (market === 'cn') return raw.replace(/^SH|^SZ/i, '').padStart(6, '0');
  if (market === 'hk') return raw.replace(/^HK/i, '').replace(/^0+(?=\d)/, '').padStart(4, '0');
  return raw.toUpperCase();
}
function numberOrNull(value) {
  const number = Number(value);
  return Number.isFinite(number) ? number : null;
}

export default function WatchlistPage({ isDarkTheme, onChangeTab }) {
  const [state, setState] = useState(readState);
  const [quotes, setQuotes] = useState({});
  const [isLoading, setIsLoading] = useState(false);
  const [error, setError] = useState('');
  const [lastUpdated, setLastUpdated] = useState(null);
  const [symbolInput, setSymbolInput] = useState('');
  const [suggestions, setSuggestions] = useState([]);
  const [newGroupInput, setNewGroupInput] = useState('');
  const lastRequestRef = useRef(0);
  const requestInFlightRef = useRef(false);
  const activeGroup = useMemo(() => state.groups.find((group) => group.id === state.activeGroupId) || state.groups[0], [state]);
  const activeSymbols = useMemo(() => activeGroup?.symbols || [], [activeGroup]);

  useEffect(() => { fetch(`${BACKEND_API_BASE_URL}/watchlist`, { headers: getAuthHeaders() }).then((r) => r.json()).then((data) => { if (data.groups?.length) setState((s) => ({ ...s, groups: data.groups })); }).catch(() => {}); }, []);
  const searchSymbols = useCallback(async (query) => {
    const value = query.trim();
    if (!value) return setSuggestions([]);
    try {
      const response = await fetch(`/api/security-master?q=${encodeURIComponent(value)}&limit=12`, { headers: getAuthHeaders() });
      if (!response.ok) throw new Error(`搜索失败（${response.status}）`);
      const data = await response.json();
      setSuggestions(Array.isArray(data.items) ? data.items : []);
    } catch {
      setSuggestions([]);
    }
  }, []);

  const refreshQuotes = useCallback(async (force = false) => {
    if (!activeSymbols.length || requestInFlightRef.current) return;
    const now = Date.now();
    if (now - lastRequestRef.current < (force ? MANUAL_REFRESH_COOLDOWN_MS : AUTO_REFRESH_MS)) return;
    requestInFlightRef.current = true;
    lastRequestRef.current = now;
    setIsLoading(true);
    setError('');
    try {
      const symbolLookup = new Map();
      const apiSymbols = activeSymbols.map((item) => {
        const apiSymbol = getApiSymbol(item.symbol, item.market);
        symbolLookup.set(apiSymbol, item.id);
        return apiSymbol;
      });
      const response = await fetch(`${BACKEND_API_BASE_URL}/market/quote?symbols=${encodeURIComponent([...new Set(apiSymbols)].join(','))}`, { headers: getAuthHeaders() });
      if (!response.ok) throw new Error(`行情请求失败（${response.status}）`);
      const payload = await response.json();
      const nextQuotes = {};
      (Array.isArray(payload?.data) ? payload.data : []).forEach((item) => {
        const id = symbolLookup.get(item.symbol);
        if (id) nextQuotes[id] = item;
      });
      setQuotes((current) => ({ ...current, ...nextQuotes }));
      setLastUpdated(new Date());
      if (!Object.keys(nextQuotes).length) setError('暂未获取到有效行情，稍后会自动重试。');
    } catch (requestError) {
      setError(requestError.message || '行情暂不可用');
    } finally {
      requestInFlightRef.current = false;
      setIsLoading(false);
    }
  }, [activeSymbols]);

  useEffect(() => {
    refreshQuotes();
    const timer = window.setInterval(() => refreshQuotes(), AUTO_REFRESH_MS);
    return () => window.clearInterval(timer);
  }, [refreshQuotes]);

  const addSymbol = async (item) => {
    const symbol = normalizeSymbol(item.symbol, item.market);
    if (!symbol || !activeGroup) return;
    const entry = { id: `${item.market}:${symbol}`, symbol, market: item.market, name: item.name, nameZh: item.name_zh, nameEn: item.name_en, apiSymbol: item.api_symbol };
    await fetch(`${BACKEND_API_BASE_URL}/watchlist`, { method: 'POST', headers: { ...getAuthHeaders(), 'Content-Type': 'application/json' }, body: JSON.stringify({ ...entry, groupId: activeGroup.id, groupName: activeGroup.name }) });
    setState((current) => ({ ...current, groups: current.groups.map((group) => group.id !== activeGroup.id || group.symbols.some((e) => e.id === entry.id) ? group : { ...group, symbols: [...group.symbols, entry] }) }));
    setSymbolInput('');
    setSuggestions([]);
  };

  const addGroup = async (event) => {
    event.preventDefault();
    const name = newGroupInput.trim();
    if (!name) return;
    const id = `group-${Date.now()}`;
    const response = await fetch(`${BACKEND_API_BASE_URL}/watchlist/groups`, {
      method: 'POST',
      headers: { ...getAuthHeaders(), 'Content-Type': 'application/json' },
      body: JSON.stringify({ id, name }),
    });
    if (!response.ok) {
      setError('新建自选分组失败，请稍后重试。');
      return;
    }
    setState((current) => ({ ...current, groups: [...current.groups, { id, name, symbols: [] }], activeGroupId: id }));
    setNewGroupInput('');
  };

  const removeSymbol = async (id) => { const item = activeSymbols.find((e) => e.id === id); if (item) await fetch(`${BACKEND_API_BASE_URL}/watchlist/${activeGroup.id}/${item.market}/${encodeURIComponent(item.symbol)}`, { method: 'DELETE', headers: getAuthHeaders() }); setState((current) => ({ ...current, groups: current.groups.map((group) => group.id !== activeGroup.id ? group : { ...group, symbols: group.symbols.filter((item) => item.id !== id) }) })); };
  const theme = isDarkTheme;
  const cardClass = theme ? 'border-white/10 bg-zinc-950/90 text-zinc-100' : 'border-violet-100 bg-white/90 text-slate-800';
  const mutedClass = theme ? 'text-zinc-500' : 'text-slate-500';

  return (
    <div className={`portfolio-app ${theme ? 'portfolio-theme-dark bg-black' : 'portfolio-theme-light bg-slate-50'} min-h-[100dvh] px-4 pb-8 pt-24 text-sm md:px-8`}>
      <DataNavigation activeTab="watchlist" onChange={onChangeTab} isDarkTheme={theme} />
      <div className="mx-auto max-w-[1600px]">
        <div className="mb-5 flex flex-wrap items-end justify-between gap-3">
          <div><p className={`text-xs font-semibold uppercase tracking-[0.2em] ${theme ? 'text-violet-300' : 'text-violet-600'}`}>Market workspace</p><h1 className="mt-1 text-2xl font-bold">自选行情</h1><p className={`mt-1 ${mutedClass}`}>按分组管理关注标的，行情统一批量请求，自动刷新间隔 60 秒。</p></div>
          <button type="button" onClick={() => refreshQuotes(true)} disabled={isLoading || !activeSymbols.length} className={`inline-flex items-center gap-2 rounded-xl border px-3 py-2 font-semibold ${theme ? 'border-white/10 bg-zinc-900 hover:bg-zinc-800' : 'border-violet-100 bg-white hover:bg-violet-50'}`}><RefreshCw size={15} className={isLoading ? 'animate-spin' : ''} />刷新行情</button>
        </div>
        <div className="grid gap-5 lg:grid-cols-[240px_minmax(0,1fr)]">
          <aside className={`rounded-2xl border p-3 shadow-sm ${cardClass}`}>
            <div className="mb-2 flex items-center justify-between"><span className="font-semibold">自选分组</span><FolderPlus size={16} className={mutedClass} /></div>
            <div className="space-y-1">{state.groups.map((group) => <button key={group.id} type="button" onClick={() => setState((current) => ({ ...current, activeGroupId: group.id }))} className={`flex w-full items-center justify-between rounded-xl px-3 py-2 text-left ${group.id === activeGroup.id ? (theme ? 'bg-white text-black' : 'bg-violet-600 text-white') : (theme ? 'hover:bg-white/10' : 'hover:bg-violet-50')}`}><span>{group.name}</span><span className="text-xs opacity-70">{group.symbols.length}</span></button>)}</div>
            <form onSubmit={addGroup} className="mt-4 flex gap-2"><input value={newGroupInput} onChange={(event) => setNewGroupInput(event.target.value)} placeholder="新建分组" className={`min-w-0 flex-1 rounded-lg border px-2 py-2 text-xs outline-none ${theme ? 'border-white/10 bg-black' : 'border-slate-200 bg-slate-50'}`} /><button type="submit" className="rounded-lg bg-violet-600 px-2 text-white" aria-label="新建分组"><Plus size={15} /></button></form>
          </aside>
          <section className={`rounded-2xl border p-4 shadow-sm ${cardClass}`}>
            <div className="mb-4 flex flex-wrap items-center justify-between gap-2"><div><h2 className="text-lg font-bold">{activeGroup.name}</h2><p className={`text-xs ${mutedClass}`}>{activeSymbols.length} 个标的{lastUpdated ? ` · 更新于 ${lastUpdated.toLocaleTimeString()}` : ''}</p></div><div className="relative"><input value={symbolInput} onChange={(event) => { setSymbolInput(event.target.value); searchSymbols(event.target.value); }} placeholder="搜索代码或名称" className="w-64 rounded-lg border bg-transparent px-3 py-2 text-xs outline-none" />{suggestions.length > 0 && <div className="absolute right-0 z-10 mt-1 w-80 overflow-hidden rounded-lg border bg-white text-slate-800 shadow-xl">{suggestions.map((item) => <button key={`${item.market}:${item.symbol}`} type="button" onClick={() => addSymbol(item)} className="flex w-full items-center justify-between px-3 py-2 text-left text-xs hover:bg-violet-50"><span><b>{item.symbol}</b> · {item.name_zh || item.name_en || item.name}</span><Plus size={15} className="text-violet-600" /></button>)}</div>}</div></div>
            {error && <p className="mb-3 rounded-lg bg-amber-500/10 px-3 py-2 text-xs text-amber-600">{error}</p>}
            {activeSymbols.length === 0 ? <div className={`flex min-h-64 flex-col items-center justify-center gap-2 rounded-xl border border-dashed ${theme ? 'border-white/10' : 'border-slate-200'}`}><Star size={28} className="text-violet-400" /><p className="font-semibold">这个分组还没有自选标的</p><p className={mutedClass}>输入股票代码后加入，分组会自动保存在本机。</p></div> : <div className="overflow-x-auto"><table className="w-full min-w-[680px] text-left"><thead className={`border-b text-xs ${theme ? 'border-white/10 text-zinc-500' : 'border-slate-100 text-slate-500'}`}><tr><th className="px-3 py-3">代码</th><th className="px-3 py-3">市场</th><th className="px-3 py-3 text-right">最新价</th><th className="px-3 py-3 text-right">涨跌</th><th className="px-3 py-3 text-right">涨跌幅</th><th className="px-3 py-3 text-right">操作</th></tr></thead><tbody>{activeSymbols.map((item) => { const quote = quotes[item.id]; const price = numberOrNull(quote?.regularMarketPrice); const change = numberOrNull(quote?.regularMarketChange); const changePercent = numberOrNull(quote?.regularMarketChangePercent); const positive = (change || 0) >= 0; return <tr key={item.id} className={`border-b last:border-0 ${theme ? 'border-white/5' : 'border-slate-100'}`}><td className="px-3 py-4 font-semibold">{item.symbol}</td><td className={`px-3 py-4 ${mutedClass}`}>{marketConfigs[item.market]?.label || item.market}</td><td className="px-3 py-4 text-right font-semibold">{price == null ? '--' : price.toLocaleString(undefined, { maximumFractionDigits: 4 })}</td><td className={`px-3 py-4 text-right font-medium ${positive ? 'text-emerald-500' : 'text-rose-500'}`}>{change == null ? '--' : `${positive ? '+' : ''}${change.toFixed(4)}`}</td><td className={`px-3 py-4 text-right font-medium ${positive ? 'text-emerald-500' : 'text-rose-500'}`}>{changePercent == null ? '--' : `${positive ? '+' : ''}${changePercent.toFixed(2)}%`}</td><td className="px-3 py-4 text-right"><button type="button" onClick={() => removeSymbol(item.id)} className="rounded-lg p-2 text-slate-400 hover:bg-rose-500/10 hover:text-rose-500" aria-label={`删除 ${item.symbol}`}><Trash2 size={15} /></button></td></tr>; })}</tbody></table></div>}
          </section>
        </div>
      </div>
    </div>
  );
}

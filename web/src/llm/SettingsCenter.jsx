import React, { useEffect, useState, useCallback } from 'react';
import { Icon } from './icons';
import './settings.css';
import MemorySection from './MemorySection.jsx';
import LogsSection from './LogsSection.jsx';

const SECTIONS = [
  { id: 'model', icon: 'plug', label: '模型与 Token' },
  { id: 'usage', icon: 'chart', label: 'Token 消耗统计' },
  { id: 'ext', icon: 'puzzle', label: '扩展' },
  { id: 'portfolio', icon: 'package', label: '持仓源' },
  { id: 'data', icon: 'database', label: '数据管理' },
  { id: 'logs', icon: 'history', label: '日志回溯' },
  { id: 'memory', icon: 'brain', label: '记忆管理' },
  { id: 'about', icon: 'info', label: '关于' },
];

const SOURCE_ICON = { portfolio: 'package', quote: 'trending-up', llm: 'cpu' };

const BUDGET_KEY = 'lumavest.tokenBudget';

/* ============================ 设置中心外壳 ============================ */
export default function SettingsCenter({ onClose, onLlmConfigured }) {
  const [active, setActive] = useState('model');
  const [theme, setTheme] = useState(() =>
    document.querySelector('.portfolio-theme-dark') ? 'dark' : 'light'
  );

  const toggleTheme = useCallback(() => {
    const root = document.querySelector('.lumavest-root');
    if (!root) return;
    const next = root.classList.toggle('portfolio-theme-dark') ? 'dark' : 'light';
    try { localStorage.setItem('portfolio-theme', next); } catch { /* ignore */ }
    setTheme(next);
  }, []);

  useEffect(() => {
    const onKey = (e) => { if (e.key === 'Escape') onClose(); };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onClose]);

  const current = SECTIONS.find((s) => s.id === active);

  return (
    <div
      className="settings-scrim"
      role="dialog"
      aria-modal="true"
      aria-label="设置中心"
      onMouseDown={(e) => { if (e.target === e.currentTarget) onClose(); }}
    >
      <div className="settings-shell">
        <aside className="settings-rail">
          <div className="settings-rail-head">
            <div className="settings-brand"><Icon name="paw" size={18} className="brand-paw" /><span>LumaVest</span></div>
            <div className="settings-rail-sub">设置中心</div>
          </div>
          <nav className="settings-nav">
            {SECTIONS.map((s) => (
              <button
                key={s.id}
                type="button"
                className={`settings-navitem ${active === s.id ? 'is-on' : ''}`}
                onClick={() => setActive(s.id)}
              >
                <Icon name={s.icon} size={18} className="settings-nav-ico" />
                <span>{s.label}</span>
              </button>
            ))}
          </nav>
          <div className="settings-rail-foot">
            <button className="settings-theme" type="button" onClick={toggleTheme}>
              <Icon name={theme === 'dark' ? 'sun' : 'moon'} size={15} />
              <span>{theme === 'dark' ? '切换到浅色' : '切换到深色'}</span>
            </button>
          </div>
        </aside>

        <section className="settings-body">
          <header className="settings-topbar">
            <h2 className="settings-title">{current?.label}</h2>
            <button className="settings-close" type="button" onClick={onClose} aria-label="关闭设置">
              <Icon name="close" size={18} />
            </button>
          </header>
          <div className="settings-content">
            {active === 'model' && <ModelSection onLlmConfigured={onLlmConfigured} />}
            {active === 'usage' && <UsageSection />}
            {active === 'ext' && <ExtensionSection />}
            {active === 'portfolio' && <PortfolioSourcesPanel />}
            {active === 'data' && <DataSection />}
            {active === 'logs' && <LogsSection />}
            {active === 'memory' && <MemorySection />}
            {active === 'about' && <AboutSection />}
          </div>
        </section>
      </div>
    </div>
  );
}

/* ============================ ① 模型与 Token ============================ */
const EMPTY_LLM_FORM = {
  id: '', name: '', base_url: '', model_fast: '', model_deep: '', api_key: '',
  price_per_1m_in: '', price_per_1m_out: '',
};

function ModelSection({ onLlmConfigured }) {
  const [providers, setProviders] = useState([]);
  const [presets, setPresets] = useState([]);
  const [quickThink, setQuickThink] = useState('');
  const [deepThink, setDeepThink] = useState('');
  const [form, setForm] = useState(EMPTY_LLM_FORM);
  const [message, setMessage] = useState('');
  const [msgType, setMsgType] = useState('');
  const [testing, setTesting] = useState(false);
  const [saving, setSaving] = useState(false);
  const [savingActive, setSavingActive] = useState(false);
  const [fetchingModels, setFetchingModels] = useState(false);
  const [models, setModels] = useState([]);
  const [removingProvider, setRemovingProvider] = useState('');
  const [lastTestOk, setLastTestOk] = useState(false);

  const reload = useCallback(() => {
    fetch(`/api/llm/providers?_=${Date.now()}`, { cache: 'no-store' })
      .then((r) => r.json())
      .then((p) => {
        setProviders(p.providers || []);
        setQuickThink(p.quickThink || '');
        setDeepThink(p.deepThink || '');
      });
  }, []);
  useEffect(() => { reload(); }, [reload]);
  useEffect(() => {
    fetch('/api/llm/presets').then((r) => r.json()).then((p) => setPresets(p.presets || [])).catch(() => {});
  }, []);

  const update = (e) => {
    setForm({ ...form, [e.target.name]: e.target.value });
    setLastTestOk(false);
  };
  const selectProvider = (id) => {
    if (!id) { setForm(EMPTY_LLM_FORM); setLastTestOk(false); return; }
    const p = providers.find((x) => x.id === id);
    if (p) {
      setForm({
        id: p.id || '',
        name: p.name || '',
        base_url: p.baseUrl || '',
        model_fast: p.modelFast || '',
        model_deep: p.modelDeep || '',
        api_key: '',
        price_per_1m_in: p.pricePer1mIn ?? '',
        price_per_1m_out: p.pricePer1mOut ?? '',
      });
      setLastTestOk(false);
    }
  };

  const selectPreset = (id) => {
    const preset = presets.find((p) => p.id === id);
    if (!preset) return;
    setForm({
      id: preset.id,
      name: preset.name,
      base_url: preset.baseUrl,
      model_fast: preset.modelFast,
      model_deep: preset.modelDeep,
      api_key: '',
      price_per_1m_in: preset.priceIn ?? '',
      price_per_1m_out: preset.priceOut ?? '',
    });
    setModels(preset.models || []);
    setLastTestOk(false);
    setMessage(`${preset.name} 模板已填充，请输入 API Key 后先「测试连接」，通过后再「保存配置」。${preset.note ? ` ${preset.note}` : ''}`);
    setMsgType('');
  };

  const saveActive = async (nextQuick, nextDeep) => {
    setSavingActive(true);
    try {
      const response = await fetch('/api/llm/active', {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ quickThink: nextQuick || null, deepThink: nextDeep || null }),
      });
      const result = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(result.detail || '切换失败');
      setQuickThink(result.quickThink || '');
      setDeepThink(result.deepThink || '');
      setMessage('已更新当前快/深思考模型源。');
      setMsgType('ok');
      onLlmConfigured?.();
    } catch (e) {
      setMessage(`切换失败：${e.message}`);
      setMsgType('err');
    } finally {
      setSavingActive(false);
    }
  };

  const fetchModels = async () => {
    setFetchingModels(true);
    setMessage('正在读取厂商模型目录…');
    setMsgType('busy');
    try {
      const r = await fetch('/api/llm/models', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          id: form.id,
          baseUrl: form.base_url,
          apiKey: form.api_key,
          allowAnonymous: /127\.0\.0\.1|localhost|\[::1\]/i.test(form.base_url || ''),
        }),
      });
      const d = await r.json();
      setMessage(d.message || '');
      setMsgType(d.ok ? 'ok' : 'err');
      if (d.ok) setModels(d.models || []);
    } catch (e) {
      setMessage('请求失败：' + e.message);
      setMsgType('err');
    } finally {
      setFetchingModels(false);
    }
  };

  const test = async () => {
    setTesting(true);
    setLastTestOk(false);
    setMessage('连接测试中…（不会写入配置）');
    setMsgType('busy');
    try {
      const r = await fetch('/api/llm/providers/test', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ ...form, provider: 'openai-compatible' }),
      });
      const d = await r.json();
      setMessage(d.ok ? `${d.message || '连接成功'}。请点击「保存配置」落盘。` : (d.message || '连接失败'));
      setMsgType(d.ok ? 'ok' : 'err');
      setLastTestOk(Boolean(d.ok));
    } catch (e) {
      setMessage('请求失败：' + e.message);
      setMsgType('err');
      setLastTestOk(false);
    } finally {
      setTesting(false);
    }
  };

  const save = async () => {
    setSaving(true);
    setMessage('正在保存配置…');
    setMsgType('busy');
    try {
      const payload = {
        ...form,
        provider: 'openai-compatible',
        price_per_1m_in: form.price_per_1m_in === '' ? null : Number(form.price_per_1m_in),
        price_per_1m_out: form.price_per_1m_out === '' ? null : Number(form.price_per_1m_out),
      };
      const saved = await fetch(`/api/llm/providers/${encodeURIComponent(form.id)}`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
      const result = await saved.json().catch(() => ({}));
      if (!saved.ok) {
        setMessage(result.detail || '配置保存失败。');
        setMsgType('err');
        return;
      }
      setMessage(result.provider?.hasKey
        ? (lastTestOk ? '已保存。连接测试此前已通过。' : '配置已保存（含 API Key）。建议先点「测试连接」确认可用。')
        : (lastTestOk ? '已保存。连接测试此前已通过。' : '配置已保存。若尚未测试，建议先点「测试连接」。'));
      setMsgType('ok');
      reload();
      onLlmConfigured?.();
    } catch (e) {
      setMessage('保存失败：' + e.message);
      setMsgType('err');
    } finally {
      setSaving(false);
    }
  };

  const removeProvider = async (provider) => {
    if (!window.confirm(`确定删除“${provider.name || provider.id}”吗？该模型源的 Key、地址和模型配置都会删除。`)) return;
    setRemovingProvider(provider.id);
    setMessage('正在删除模型源…');
    setMsgType('busy');
    try {
      const response = await fetch(`/api/llm/providers/${encodeURIComponent(provider.id)}`, { method: 'DELETE' });
      const result = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(result.detail || '删除失败');
      if (form.id === provider.id) setForm(EMPTY_LLM_FORM);
      setMessage('模型源及其 API Key 已删除。');
      setMsgType('ok');
      reload();
      onLlmConfigured?.();
    } catch (e) {
      setMessage(`删除失败：${e.message}`);
      setMsgType('err');
    } finally {
      setRemovingProvider('');
    }
  };

  const canEdit = Boolean(form.id && form.base_url && form.model_fast && form.model_deep);
  const busy = testing || saving || savingActive;

  return (
    <div className="set-block">
      <h3 className="set-h">当前使用的模型源</h3>
      {providers.length === 0 ? (
        <div className="set-empty">先在下方新增至少一个模型源，再选择快/深思考来源。</div>
      ) : (
        <div className="set-form" style={{ marginBottom: 8 }}>
          <div className="set-field">
            <label className="set-label">快速思考（路由 / 轻量）</label>
            <select
              className="set-select"
              value={quickThink || ''}
              disabled={savingActive}
              onChange={(e) => saveActive(e.target.value, deepThink)}
            >
              <option value="">自动（第一个已配置源）</option>
              {providers.map((p) => (
                <option key={`q-${p.id}`} value={p.id}>{p.name || p.id} · {p.modelFast}</option>
              ))}
            </select>
          </div>
          <div className="set-field">
            <label className="set-label">深度思考（研判 / 重量）</label>
            <select
              className="set-select"
              value={deepThink || ''}
              disabled={savingActive}
              onChange={(e) => saveActive(quickThink, e.target.value)}
            >
              <option value="">自动（第一个已配置源）</option>
              {providers.map((p) => (
                <option key={`d-${p.id}`} value={p.id}>{p.name || p.id} · {p.modelDeep}</option>
              ))}
            </select>
          </div>
        </div>
      )}

      <h3 className="set-h">已配置的模型源</h3>
      <div className="set-provider-list">
        {providers.length === 0 && <div className="set-empty">还没有配置任何模型源，在下方新增一个 OpenAI 兼容端点。</div>}
        {providers.map((p) => (
          <div className="set-provider" key={p.id}>
            <button type="button" className="set-provider-button" onClick={() => selectProvider(p.id)} title="编辑模型源" aria-label={`编辑${p.name || p.id}`}>
              <div>
                <div className="sp-name">
                  {p.name || p.id}
                  {(quickThink === p.id || deepThink === p.id) && (
                    <span className="set-h-sub"> · {[
                      quickThink === p.id ? '快' : null,
                      deepThink === p.id ? '深' : null,
                    ].filter(Boolean).join('/')}思考</span>
                  )}
                </div>
                <div className="sp-meta">
                  {p.baseUrl} · {p.modelFast} / {p.modelDeep}
                  {(p.pricePer1mIn != null || p.pricePer1mOut != null)
                    ? ` · $${p.pricePer1mIn ?? '—'} / $${p.pricePer1mOut ?? '—'} /1M`
                    : ' · 未定价（不计入美元预算）'}
                </div>
              </div>
              <Icon name="edit" size={15} className="sp-action-icon" />
            </button>
            <button type="button" className="set-provider-delete" onClick={() => removeProvider(p)} disabled={removingProvider === p.id} title="删除模型源" aria-label={`删除${p.name || p.id}模型源`}><Icon name="trash" size={15} /></button>
          </div>
        ))}
      </div>

      <h3 className="set-h">新增 / 编辑模型源 <span className="set-h-sub">OpenAI 兼容网关</span></h3>
      <div className="set-form">
        <div className="set-field full">
          <label className="set-label">快速选择厂商</label>
          <select className="set-select" defaultValue="" onChange={(e) => selectPreset(e.target.value)}>
            <option value="">选择预设，自动填充连接信息</option>
            {['official', 'cn_official', 'aggregator', undefined].map((category) => {
              const items = presets.filter((p) => p.category === category);
              if (!items.length) return null;
              return <optgroup key={category || 'other'} label={category === 'official' ? '官方' : category === 'cn_official' ? '国内官方' : category === 'aggregator' ? '聚合 / 中转' : '本地 / 其它'}>{items.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}</optgroup>;
            })}
          </select>
        </div>
        <div className="set-field">
          <label className="set-label">Provider ID（唯一标识）</label>
          <input className="set-input" name="id" value={form.id} onChange={update} placeholder="例如 openai / my-gateway" />
        </div>
        <div className="set-field">
          <label className="set-label">显示名称</label>
          <input className="set-input" name="name" value={form.name} onChange={update} placeholder="例如 我的网关" />
        </div>
        <div className="set-field full">
          <label className="set-label">接口地址 Base URL</label>
          <input className="set-input" name="base_url" value={form.base_url} onChange={update} placeholder="https://api.example.com/v1" />
        </div>
        <div className="set-field">
          <label className="set-label">快速思考模型</label>
          <input className="set-input" name="model_fast" list="llm-model-options" value={form.model_fast} onChange={update} placeholder="从模型目录选择或手动填写" />
        </div>
        <div className="set-field">
          <label className="set-label">深度思考模型</label>
          <input className="set-input" name="model_deep" list="llm-model-options" value={form.model_deep} onChange={update} placeholder="从模型目录选择或手动填写" />
          <datalist id="llm-model-options">{models.map((id) => <option key={id} value={id} />)}</datalist>
          <button className="set-link-btn" type="button" onClick={fetchModels} disabled={fetchingModels}>
            {fetchingModels ? '读取中…' : '从接口获取模型'}
          </button>
        </div>
        <div className="set-field">
          <label className="set-label">输入价（$/1M tokens）</label>
          <input className="set-input" name="price_per_1m_in" type="number" min="0" step="0.01" value={form.price_per_1m_in} onChange={update} placeholder="留空则不计入美元预算" />
        </div>
        <div className="set-field">
          <label className="set-label">输出价（$/1M tokens）</label>
          <input className="set-input" name="price_per_1m_out" type="number" min="0" step="0.01" value={form.price_per_1m_out} onChange={update} placeholder="厂商预设会带参考价" />
        </div>
        <div className="set-field full">
          <label className="set-label">API Key</label>
          <input className="set-input" name="api_key" type="password" value={form.api_key} onChange={update} placeholder="留空表示沿用已保存的密钥" />
        </div>
      </div>

      <div className="set-actions">
        <button className="set-btn" type="button" onClick={test} disabled={!canEdit || busy}>
          {testing ? '测试中…' : '测试连接'}
        </button>
        <button className="set-btn set-btn-primary" type="button" onClick={save} disabled={!canEdit || busy}>
          {saving ? '保存中…' : '保存配置'}
        </button>
        {message && <span className={`set-msg ${msgType}`}>{message}</span>}
      </div>

      <div className="set-note" style={{ marginTop: 18 }}>
        <Icon name="lock" size={16} className="set-note-ico" />
        <span>API Key 仅发送到<strong>本机服务端（127.0.0.1）</strong>。「测试连接」只探活、不落盘；「保存配置」才写入本机凭据。填定价后，美元日预算才会按真实用量累计。</span>
      </div>
    </div>
  );
}

/* ============================ ② Token 消耗统计 ============================ */
function UsageSection() {
  const [usage, setUsage] = useState({ today: {}, total: {}, byProvider: [] });
  const [budget, setBudget] = useState(() => Number(localStorage.getItem(BUDGET_KEY) || 0));
  const [runtime, setRuntime] = useState({ maxRunTokens: 100000, runTimeoutSec: 300, maxTurns: 20 });
  const [saved, setSaved] = useState('');

  useEffect(() => {
    fetch('/api/llm/usage').then((r) => r.json()).then(setUsage).catch(() => {});
    fetch('/api/agent/settings').then((r) => r.json()).then((s) => { setRuntime(s); setBudget(s.dailyTokenBudget || 0); }).catch(() => {});
  }, []);

  const setBudgetHandler = (v) => {
    const n = Number(v) || 0;
    setBudget(n);
    try { localStorage.setItem(BUDGET_KEY, String(n)); } catch { /* ignore */ }
  };
  const saveRuntime = async () => {
    setSaved('保存中…');
    const response = await fetch('/api/agent/settings', { method:'PUT', headers:{'Content-Type':'application/json'}, body:JSON.stringify({ ...runtime, dailyTokenBudget:budget }) });
    if (!response.ok) { setSaved('保存失败'); return; }
    const next = await response.json(); setRuntime(next); setBudget(next.dailyTokenBudget); setSaved('已保存并由后端强制执行');
  };

  const todayTotal = usage.today?.total || 0;
  const totalTotal = usage.total?.total || 0;
  const requests = usage.total?.requests || (usage.byProvider || []).reduce((n, x) => n + (x.requests || 0), 0);
  const pct = budget > 0 ? Math.min(100, Math.round((todayTotal / budget) * 100)) : 0;
  const over = budget > 0 && todayTotal > budget;
  const maxProvider = Math.max(1, ...(usage.byProvider || []).map((x) => x.total_tokens || 0));

  return (
    <div className="set-block">
      <div className="set-tiles">
        <div className="set-tile">
          <div className="st-label">今日 Token</div>
          <div className="st-value">{(todayTotal || 0).toLocaleString()}</div>
        </div>
        <div className="set-tile">
          <div className="st-label">累计 Token</div>
          <div className="st-value">{(totalTotal || 0).toLocaleString()}</div>
        </div>
        <div className="set-tile">
          <div className="st-label">累计请求</div>
          <div className="st-value">{(requests || 0).toLocaleString()}<span className="st-unit">次</span></div>
        </div>
      </div>

      <h3 className="set-h">Agent 运行保护</h3>
      <div className="set-kv">
        <label className="set-kv-item"><span className="k">单次 Token 上限</span><input className="set-budget-input" type="number" min="1000" max="2000000" value={runtime.maxRunTokens} onChange={(e) => setRuntime({...runtime,maxRunTokens:Number(e.target.value)})} /></label>
        <label className="set-kv-item"><span className="k">总超时（秒）</span><input className="set-budget-input" type="number" min="5" max="3600" value={runtime.runTimeoutSec} onChange={(e) => setRuntime({...runtime,runTimeoutSec:Number(e.target.value)})} /></label>
        <label className="set-kv-item"><span className="k">会话最大轮数</span><input className="set-budget-input" type="number" min="1" max="100" value={runtime.maxTurns} onChange={(e) => setRuntime({...runtime,maxTurns:Number(e.target.value)})} /></label>
      </div>
      <button className="set-btn" type="button" onClick={saveRuntime}>保存运行保护</button>
      {saved && <div className="set-progress-cap">{saved}</div>}

      <div className="set-budget">
        <div className="set-budget-row">
          <span className="set-budget-label">今日预算上限（Token）</span>
          <input
            className="set-budget-input"
            type="number"
            min="0"
            value={budget || ''}
            placeholder="未设上限"
            onChange={(e) => setBudgetHandler(e.target.value)}
          />
        </div>
        <div className={`set-progress ${over ? 'is-over' : ''}`}>
          <i style={{ width: `${pct}%` }} />
        </div>
        <div className="set-progress-cap">
          {budget > 0
            ? `今日已用 ${pct}%${over ? ' · 已超出预算，注意控制调用频率' : ''}`
            : '设置预算后可在此直观看到今日用量进度'}
        </div>
      </div>

      <h3 className="set-h">按厂商 / 模型拆分</h3>
      {!usage.byProvider || usage.byProvider.length === 0 ? (
        <div className="set-empty">暂无用量记录，运行一次投研任务后这里会显示各模型的 token 消耗。</div>
      ) : (
        <div className="set-bars">
          {usage.byProvider.map((x) => (
            <div className="set-bar-row" key={`${x.provider_id}-${x.model}`}>
              <div className="set-bar-name" title={`${x.provider_id} / ${x.model}`}>{x.provider_id} / {x.model}</div>
              <div className="set-bar-track">
                <i style={{ width: `${Math.round(((x.total_tokens || 0) / maxProvider) * 100)}%` }} />
              </div>
              <div className="set-bar-val">{(x.total_tokens || 0).toLocaleString()}</div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

/* ============================ ③ 数据管理 ============================ */
function DataSection() {
  const [info, setInfo] = useState(null);
  const [sessions, setSessions] = useState([]);
  const [cleared, setCleared] = useState(false);
  const [conversationBusy, setConversationBusy] = useState(false);
  const [conversationMsg, setConversationMsg] = useState(null);
  const [retentionDays, setRetentionDays] = useState(30);

  const refreshData = useCallback(() => {
    Promise.all([
      fetch('/api/data/management').then((r) => r.json()),
      fetch('/api/agent/data/sessions?limit=100').then((r) => r.json()),
    ]).then(([data, conversationData]) => {
      setInfo(data);
      setSessions(conversationData.sessions || []);
    }).catch(() => { setInfo(null); setSessions([]); });
  }, []);

  useEffect(() => { refreshData(); }, [refreshData]);

  const cache = info?.cache || {};
  const storage = info?.storage || {};
  const sources = info?.sources || [];

  const downloadConversation = async (sessionId) => {
    const response = await fetch(`/api/agent/sessions/${encodeURIComponent(sessionId)}/export`);
    if (!response.ok) throw new Error('导出失败');
    const blob = await response.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `lumavest-conversation-${sessionId}.json`;
    a.click();
    URL.revokeObjectURL(url);
  };

  const manageConversation = async (action, sessionId) => {
    if (action === 'delete' && !window.confirm('删除这个本地会话？会同时删除消息、运行记录和组件回放，持仓与行情数据不受影响。')) return;
    setConversationBusy(true); setConversationMsg(null);
    try {
      if (action === 'export') await downloadConversation(sessionId);
      else {
        const response = await fetch(`/api/agent/sessions/${encodeURIComponent(sessionId)}`, { method: 'DELETE' });
        if (!response.ok) throw new Error((await response.json()).detail || '删除失败');
        refreshData();
      }
      setConversationMsg({ type: 'ok', text: action === 'export' ? '会话已导出' : '会话已删除' });
    } catch (error) { setConversationMsg({ type: 'err', text: error.message || '操作失败' }); }
    finally { setConversationBusy(false); }
  };

  const purgeConversations = async () => {
    if (!window.confirm(`清理超过 ${retentionDays} 天且已关闭的本地会话？正在运行的会话不会删除。`)) return;
    setConversationBusy(true); setConversationMsg(null);
    try {
      const response = await fetch('/api/agent/data/conversations/purge', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ retentionDays }),
      });
      if (!response.ok) throw new Error((await response.json()).detail || '清理失败');
      const result = await response.json();
      setConversationMsg({ type: 'ok', text: `已清理 ${result.removed} 个会话` }); refreshData();
    } catch (error) { setConversationMsg({ type: 'err', text: error.message || '清理失败' }); }
    finally { setConversationBusy(false); }
  };

  const exportConfig = () => {
    const data = {
      theme: localStorage.getItem('portfolio-theme') || 'light',
      mode: localStorage.getItem('lumavest.mode') || 'agent',
      tokenBudget: Number(localStorage.getItem(BUDGET_KEY) || 0),
      exportedAt: new Date().toISOString(),
    };
    const blob = new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = 'lumavest-local-config.json';
    a.click();
    URL.revokeObjectURL(url);
  };

  const importConfig = (e) => {
    const file = e.target.files?.[0];
    if (!file) return;
    const reader = new FileReader();
    reader.onload = () => {
      try {
        const data = JSON.parse(String(reader.result));
        if (data.theme) localStorage.setItem('portfolio-theme', data.theme);
        if (data.mode) localStorage.setItem('lumavest.mode', data.mode);
        if (data.tokenBudget) localStorage.setItem(BUDGET_KEY, String(data.tokenBudget));
        alert('本地配置已导入，刷新页面后生效。');
      } catch {
        alert('配置文件解析失败，请检查文件格式。');
      }
    };
    reader.readAsText(file);
    e.target.value = '';
  };

  const clearCache = () => {
    if (!window.confirm('确定清除本地缓存？将删除浏览器中保存的主题、模式与预算等本地偏好（不影响服务端数据）。')) return;
    Object.keys(localStorage)
      .filter((k) => k.startsWith('portfolio') || k.startsWith('lumavest'))
      .forEach((k) => localStorage.removeItem(k));
    setCleared(true);
    setTimeout(() => setCleared(false), 2500);
  };

  return (
    <div className="set-block">
      <h3 className="set-h">数据源</h3>
      {sources.length === 0 ? (
        <div className="set-empty">读取数据源信息失败，请确认本地服务已启动。</div>
      ) : (
        <div className="set-sources">
          {sources.map((s) => (
            <div className="set-source" key={s.id}>
              <div className="src-ico">
                <Icon name={SOURCE_ICON[s.kind] || 'database'} size={18} />
              </div>
              <div className="src-main">
                <div className="src-name">{s.name}</div>
                <div className="src-detail">{s.detail}</div>
              </div>
              <span className={`src-state ${s.configured ? 'on' : 'off'}`}>{s.configured ? '已接入' : '未接入'}</span>
            </div>
          ))}
        </div>
      )}

      <h3 className="set-h">本地数据与存储</h3>
      <div className="set-kv">
        <div className="set-kv-item"><div className="k">数据库大小</div><div className="v">{(storage.sizeKb || 0).toLocaleString()} KB</div></div>
        <div className="set-kv-item"><div className="k">持仓记录</div><div className="v">{(cache.securities || 0).toLocaleString()}</div></div>
        <div className="set-kv-item"><div className="k">交易记录</div><div className="v">{(cache.trades || 0).toLocaleString()}</div></div>
        <div className="set-kv-item"><div className="k">行情缓存</div><div className="v">{(cache.quotes || 0).toLocaleString()}</div></div>
        <div className="set-kv-item"><div className="k">投研运行</div><div className="v">{(cache.agent_runs || 0).toLocaleString()}</div></div>
        <div className="set-kv-item"><div className="k">本地会话</div><div className="v">{(cache.sessions || 0).toLocaleString()}</div></div>
        <div className="set-kv-item"><div className="k">对话消息</div><div className="v">{(cache.messages || 0).toLocaleString()}</div></div>
        <div className="set-kv-item"><div className="k">分红记录</div><div className="v">{(cache.dividends || 0).toLocaleString()}</div></div>
      </div>
      {storage.db && <div className="set-progress-cap" style={{ marginTop: 10 }}>数据库路径：{storage.db}</div>}

      <h3 className="set-h">对话数据</h3>
      <div className="set-note" style={{ marginTop: 0 }}>
        <Icon name="database" size={16} className="set-note-ico" />
        <span>对话、Agent 过程和组件回放保存在本机 SQLite；可单独导出或删除，不会清理持仓、交易与行情。</span>
      </div>
      <div className="set-actions">
        <label className="set-label" htmlFor="conversation-retention">清理已关闭会话：</label>
        <select id="conversation-retention" className="set-select" value={retentionDays} onChange={(e) => setRetentionDays(Number(e.target.value))} style={{ width: 110 }}>
          <option value={7}>7 天前</option><option value={30}>30 天前</option><option value={90}>90 天前</option><option value={365}>1 年前</option>
        </select>
        <button className="set-btn" type="button" disabled={conversationBusy} onClick={purgeConversations}><Icon name="trash" size={16} /> 清理</button>
        {conversationMsg && <span className={`set-msg ${conversationMsg.type}`}>{conversationMsg.text}</span>}
      </div>
      <div className="set-conversation-list">
        {sessions.length === 0 ? <div className="set-empty">暂无本地对话记录</div> : sessions.slice(0, 20).map((session) => (
          <div className="set-conversation" key={session.id}>
            <div className="set-conversation-main">
              <div className="set-conversation-title">{session.title || '未命名会话'}</div>
              <div className="set-conversation-meta">{session.message_count || 0} 条消息 · {session.run_count || 0} 次运行 · {session.status === 'closed' ? '已关闭' : '进行中'}</div>
            </div>
            <button className="set-link-btn" type="button" disabled={conversationBusy || session.running} onClick={() => manageConversation('export', session.id)}>导出</button>
            <button className="set-link-btn danger" type="button" disabled={conversationBusy || session.running} onClick={() => manageConversation('delete', session.id)}>删除</button>
          </div>
        ))}
        {sessions.length > 20 && <div className="set-progress-cap">仅显示最近 20 个，会话仍全部保存在本机数据库。</div>}
      </div>

      <h3 className="set-h">本地配置</h3>
      <div className="set-actions">
        <button className="set-btn" type="button" onClick={exportConfig}>
          <Icon name="download" size={16} /> 导出本地配置
        </button>
        <label className="set-btn" style={{ display: 'inline-flex', alignItems: 'center', gap: 7 }}>
          <Icon name="upload" size={16} /> 导入本地配置
          <input type="file" accept="application/json" onChange={importConfig} style={{ display: 'none' }} />
        </label>
        <button className="set-btn" type="button" onClick={clearCache}>
          <Icon name={cleared ? 'check' : 'trash'} size={16} /> {cleared ? '已清除' : '清除本地缓存'}
        </button>
      </div>
      <div className="set-note" style={{ marginTop: 14 }}>
        <Icon name="info" size={16} className="set-note-ico" />
        <span>数据管理仅操作<strong>本机</strong>数据。服务端密钥与持仓数据隔离存储，永不进入前端或仓库；行情与组合后端地址全部来自本机配置，代码零硬编码。</span>
      </div>
    </div>
  );
}

/* ============================ ④ 关于 ============================ */
function AboutSection() {
  const links = [
    { ico: 'github', label: 'GitHub 仓库', href: 'https://github.com/mohui1999' },
    { ico: 'doc', label: '开源协议 MIT', href: '#' },
    { ico: 'list', label: '更新日志', href: '#' },
    { ico: 'home', label: 'LumaVest 项目主页', href: '#' },
  ];
  return (
    <div className="set-block set-about">
      <div className="set-about-hero">
        <div className="set-about-logo"><img src="/lumavest-logo.png" alt="LumaVest" /></div>
        <div>
          <div className="set-about-name">LumaVest · 流明投研</div>
          <div className="set-about-ver">版本 v0.1.0</div>
        </div>
      </div>

      <div>
        <h3 className="set-h">技术栈</h3>
        <div className="set-kv">
          <div className="set-kv-item"><div className="k">前端</div><div className="v" style={{ fontSize: 14 }}>React 19 + Vite</div></div>
          <div className="set-kv-item"><div className="k">内核</div><div className="v" style={{ fontSize: 14 }}>TradingAgents</div></div>
          <div className="set-kv-item"><div className="k">本地存储</div><div className="v" style={{ fontSize: 14 }}>SQLite</div></div>
          <div className="set-kv-item"><div className="k">大模型</div><div className="v" style={{ fontSize: 14 }}>OpenAI 兼容</div></div>
        </div>
      </div>

      <div>
        <h3 className="set-h">链接</h3>
        <div className="set-linklist">
          {links.map((l) => (
            <a className="set-link" key={l.label} href={l.href} target="_blank" rel="noreferrer">
              <Icon name={l.ico} size={17} className="sl-ico" />
              <span>{l.label}</span>
              <Icon name="arrow-up-right" size={15} className="sl-arrow" />
            </a>
          ))}
        </div>
      </div>

    </div>
  );
}

/* ==================== ③ 扩展（MCP / Skill / 工具） ==================== */
const PERM_TEXT = { read: '只读', network: '联网', write: '可写', trade: '交易' };
const MCP_CAPABILITIES = [
  { id: 'portfolio', label: '持仓' },
  { id: 'market', label: '行情' },
  { id: 'research', label: '投研' },
  { id: 'quant', label: '量化' },
  { id: 'news', label: '资讯' },
  { id: 'general', label: '通用' },
];
const EMPTY_REMOTE = {
  id: '', name: '', url: '', token: '', transport: 'http', capabilities: ['general'],
};

function ExtensionSection() {
  const [tab, setTab] = useState('mcp');
  const [data, setData] = useState(null);
  const [busy, setBusy] = useState('');
  const [msg, setMsg] = useState('');
  const [msgType, setMsgType] = useState('');
  const [pending, setPending] = useState(null);
  const [source, setSource] = useState('');
  const [openInstall, setOpenInstall] = useState(false);
  const [mcpMode, setMcpMode] = useState('remote'); // remote | local
  const [remoteForm, setRemoteForm] = useState(EMPTY_REMOTE);
  const [capFilter, setCapFilter] = useState('all');

  const reload = useCallback(() => {
    fetch('/api/extensions')
      .then((r) => r.json())
      .then(setData)
      .catch(() => setData(null));
  }, []);
  useEffect(() => { reload(); }, [reload]);

  const call = async (url, method = 'POST', body) => {
    const opt = { method };
    if (body !== undefined) {
      opt.headers = { 'Content-Type': 'application/json' };
      opt.body = JSON.stringify(body);
    }
    const r = await fetch(url, opt);
    try { return await r.json(); } catch { return { ok: r.ok }; }
  };

  const toggleCapability = (id) => {
    setRemoteForm((prev) => {
      const has = prev.capabilities.includes(id);
      let next = has
        ? prev.capabilities.filter((c) => c !== id)
        : [...prev.capabilities, id];
      if (next.length === 0) next = ['general'];
      return { ...prev, capabilities: next };
    });
  };

  const buildInstallBody = (confirm = false) => {
    if (tab === 'skill') {
      const raw = source.trim();
      if (!raw) throw new Error('请填写技能目录路径（内含 skill.toml 或 SKILL.md）');
      return { kind: 'skill', source: raw, enable: true, confirm };
    }
    if (mcpMode === 'remote') {
      const url = remoteForm.url.trim();
      if (!url) throw new Error('请填写远程 MCP 地址（https://…）');
      if (!/^https?:\/\//i.test(url)) throw new Error('远程地址必须以 http:// 或 https:// 开头');
      const id = remoteForm.id.trim()
        || `remote.${(url.replace(/^https?:\/\//i, '').split('/')[0] || 'mcp').replace(/[^A-Za-z0-9._-]/g, '-').slice(0, 40)}`;
      const sourcePayload = {
        id,
        name: remoteForm.name.trim() || id,
        transport: remoteForm.transport || 'http',
        url,
        capabilities: remoteForm.capabilities?.length ? remoteForm.capabilities : ['general'],
        permissions: ['read_only', 'network'],
        headers: remoteForm.token.trim() ? ['Authorization'] : [],
        auth: remoteForm.token.trim() ? 'bearer' : undefined,
      };
      const body = { kind: 'mcp', source: sourcePayload, enable: true, confirm };
      if (remoteForm.token.trim()) {
        body.credentials = { token: remoteForm.token.trim() };
      }
      return body;
    }
    const raw = source.trim();
    if (!raw) throw new Error('请填写本地目录 / manifest.json / git URL，或粘贴 JSON 清单');
    let payload = raw;
    if (raw.startsWith('{')) {
      try { payload = JSON.parse(raw); } catch { throw new Error('粘贴的 JSON 清单格式有误'); }
    }
    return { kind: 'mcp', source: payload, enable: true, confirm };
  };

  const install = async (confirm = false) => {
    setBusy('install');
    setMsg('安装中…');
    setMsgType('busy');
    try {
      const body = buildInstallBody(confirm);
      const d = await call('/api/extensions/install', 'POST', body);
      if (d.needConfirm) {
        setPending({ id: d.id, permissions: d.permissions || [] });
        setMsg('');
        setMsgType('');
        return;
      }
      if (d.ok) {
        const healthy = d.health === 'healthy';
        setMsg(healthy
          ? `已安装并启用 ${d.id} · ${d.toolCount} 个工具可用`
          : `已安装 ${d.id}${d.error ? ` · 未启用：${d.error}` : ''}`);
        setMsgType(healthy ? 'ok' : 'warn');
        setPending(null);
        setSource('');
        setRemoteForm(EMPTY_REMOTE);
        setOpenInstall(false);
        reload();
      } else {
        setMsg(d.error || d.detail || '安装失败');
        setMsgType('err');
      }
    } catch (e) {
      setMsg(e.message);
      setMsgType('err');
    } finally {
      setBusy('');
    }
  };

  const toggle = async (item) => {
    setBusy(item.id);
    try {
      const d = await call(`/api/extensions/${encodeURIComponent(item.id)}/${item.enabled ? 'disable' : 'enable'}`);
      if (!item.enabled && d.ok === false) {
        setMsg(`${item.id} 启用失败：${d.error || '未知错误'}`);
        setMsgType('err');
      } else if (!item.enabled && d.healthy === false) {
        setMsg(`${item.id} 健康检查未通过：${d.error || ''}（不会向 Agent 注入任何工具）`);
        setMsgType('warn');
      } else {
        setMsg(`${item.id} 已${item.enabled ? '停用' : '启用'}`);
        setMsgType('ok');
      }
      reload();
    } finally {
      setBusy('');
    }
  };

  const uninstall = async (item) => {
    if (!window.confirm(`确定卸载「${item.name}」？该操作会移除其全部工具与本地文件。`)) return;
    setBusy(item.id);
    try {
      await call(`/api/extensions/${encodeURIComponent(item.id)}`, 'DELETE');
      setMsg(`${item.id} 已卸载`);
      setMsgType('ok');
      reload();
    } finally {
      setBusy('');
    }
  };

  const mcpList = data?.mcp || [];
  const skillList = data?.skills || [];
  const health = data?.health || null;
  const healthById = Object.fromEntries(
    [...(health?.mcp || []), ...(health?.skills || [])].map((h) => [h.id, h]),
  );
  const healthSummary = health?.summary || {};
  const unhealthy = [...(health?.mcp || []), ...(health?.skills || [])]
    .filter((h) => h.status === 'degraded' || h.status === 'missing');
  const filteredMcp = capFilter === 'all'
    ? mcpList
    : mcpList.filter((item) => (item.capabilities || []).includes(capFilter));
  const list = tab === 'mcp' ? filteredMcp : skillList;
  const maxPerm = data?.maxPermission || 'network';
  const isMarket = tab === 'market';
  const STATUS_LABEL = {
    healthy: '健康', degraded: '降级', missing: '缺失', disabled: '停用',
  };
  const canInstall = tab === 'skill'
    ? !!source.trim()
    : (mcpMode === 'remote' ? !!remoteForm.url.trim() : !!source.trim());

  return (
    <div className="set-block">
      <div className="ext-policy">
        <Icon name="shield" size={16} className="ext-policy-ico" />
        <span>
          权限上限 <strong>{PERM_TEXT[maxPerm] || maxPerm}</strong>；申请
          <strong> 可写 / 交易 </strong>的扩展默认被拒绝，需你逐项确认。
          <strong>交易类工具永久禁用</strong>——Agent 永远不会自行下单。
        </span>
      </div>

      {health && (
        <div className={`ext-health-banner ${unhealthy.length ? 'is-warn' : 'is-ok'}`}>
          <Icon name={unhealthy.length ? 'alert' : 'check'} size={15} />
          <span>
            扩展健康：健康 {healthSummary.healthy || 0}
            · 降级 {healthSummary.degraded || 0}
            · 缺失 {healthSummary.missing || 0}
            · 停用 {healthSummary.disabled || 0}
            {health.enabled === false ? '（总开关已关闭）' : ''}
            {unhealthy.length > 0
              ? ` — ${unhealthy.map((h) => `${h.id}(${STATUS_LABEL[h.status] || h.status})`).join('、')} 不会静默当作可用工具`
              : ' — 当前无静默失效的 MCP/Skill'}
          </span>
        </div>
      )}

      <div className="set-tabs">
        <button type="button" className={`set-tab ${tab === 'mcp' ? 'is-on' : ''}`} onClick={() => setTab('mcp')}>
          <Icon name="plug" size={15} /> MCP <span className="set-tab-n">({mcpList.length})</span>
        </button>
        <button type="button" className={`set-tab ${tab === 'skill' ? 'is-on' : ''}`} onClick={() => setTab('skill')}>
          <Icon name="doc" size={15} /> Skill <span className="set-tab-n">({skillList.length})</span>
        </button>
        <button type="button" className={`set-tab ${isMarket ? 'is-on' : ''}`} onClick={() => setTab('market')}>
          <Icon name="trending-up" size={15} /> 行情源
        </button>
        <button type="button" className="set-tab set-tab-ghost" onClick={reload} title="刷新">
          <Icon name="refresh" size={15} />
        </button>
      </div>

      {isMarket && <MarketSourcesPanel />}

      {!isMarket && (() => {
        const kind = tab === 'mcp' ? 'mcp' : 'skill';
        const missingOnly = (kind === 'mcp' ? health?.mcp : health?.skills || [])
          ?.filter((h) => h.status === 'missing' && !list.some((item) => item.id === h.id)) || [];
        if (list.length === 0 && missingOnly.length === 0) {
          return (
            <div className="set-empty">
              {tab === 'mcp'
                ? (mcpList.length > 0 && filteredMcp.length === 0
                  ? '当前分类下没有 MCP。切换上方筛选或添加对应类型的接入。'
                  : '还没有接入 MCP。可添加远程（URL + 口令）或本地 stdio 服务，覆盖持仓 / 行情 / 投研 / 量化等能力。')
                : '还没有安装 Skill。Skill 不改工具，只把「该怎么分析」的指令注入到对应角色。'}
            </div>
          );
        }
        return (
        <div className="ext-list">
          {tab === 'mcp' && mcpList.length > 0 && (
            <div className="ext-cap-filter">
              <button
                type="button"
                className={`ext-chip ${capFilter === 'all' ? 'is-on' : ''}`}
                onClick={() => setCapFilter('all')}
              >
                全部
              </button>
              {MCP_CAPABILITIES.map((c) => (
                <button
                  key={c.id}
                  type="button"
                  className={`ext-chip ${capFilter === c.id ? 'is-on' : ''}`}
                  onClick={() => setCapFilter(c.id)}
                >
                  {c.label}
                </button>
              ))}
            </div>
          )}
          {list.map((item) => {
            const isMcp = item.kind === 'mcp';
            const healthRow = healthById[item.id];
            const status = healthRow?.status
              || (isMcp ? (item.healthy ? 'healthy' : (item.enabled ? 'degraded' : 'disabled'))
                : (item.enabled ? 'healthy' : 'disabled'));
            const healthy = status === 'healthy';
            return (
              <div className="ext-card" key={item.id}>
                <div className="ext-head">
                  <div className="ext-title">
                    <span className={`ext-dot ${healthy ? 'on' : status === 'degraded' || status === 'missing' ? 'warn' : 'off'}`} />
                    <span className="ext-name">{item.name}</span>
                    <span className={`ext-status ${status}`}>{STATUS_LABEL[status] || status}</span>
                    {item.version && <span className="ext-ver">v{item.version}</span>}
                    {isMcp && item.remote && <span className="ext-tag">远程</span>}
                    {isMcp && !item.remote && item.transport && <span className="ext-tag">本地</span>}
                    {isMcp && item.transport && <span className="ext-tag">{item.transport}</span>}
                    {!isMcp && item.format && <span className="ext-tag">{item.format}</span>}
                  </div>
                  <div className="ext-actions">
                    {!item.builtin && <button
                      type="button"
                      className="ext-btn"
                      disabled={busy === item.id}
                      onClick={() => toggle(item)}
                    >
                      <Icon name={item.enabled ? 'pause' : 'play'} size={14} />
                      {item.enabled ? '停用' : '启用'}
                    </button>}
                    {!item.builtin && <button
                      type="button"
                      className="ext-btn ext-btn-danger"
                      disabled={busy === item.id}
                      onClick={() => uninstall(item)}
                      title="卸载"
                    >
                      <Icon name="trash" size={14} />
                    </button>}
                  </div>
                </div>

                <div className="ext-meta">
                  <code>{item.id}</code>
                  {isMcp
                    ? <span> · {item.toolCount || 0} 个工具 · {item.running ? '运行中' : '未运行'}</span>
                    : <span> · 注入 {item.targets?.length ? item.targets.join(' / ') : '全部角色'}</span>}
                </div>

                {!isMcp && item.triggers?.length > 0 && (
                  <div className="ext-tags">
                    {item.triggers.map((t) => <span className="ext-chip" key={t}>{t}</span>)}
                  </div>
                )}
                {isMcp && (item.capabilityLabels?.length > 0 || item.permissions?.length > 0) && (
                  <div className="ext-tags">
                    {(item.capabilityLabels || []).map((label, idx) => (
                      <span className="ext-chip ext-chip-cap" key={`cap-${item.capabilities?.[idx] || label}`}>{label}</span>
                    ))}
                    {(item.permissions || []).map((p) => (
                      <span className={`ext-chip ${p === 'write' || p === 'trade' ? 'warn' : ''}`} key={p}>{p}</span>
                    ))}
                  </div>
                )}
                {isMcp && item.url && (
                  <div className="ext-meta ext-meta-tight"><code>{item.url}</code></div>
                )}
                {!isMcp && item.declaresTools?.length > 0 && (
                  <div className="ext-meta ext-meta-tight">
                    声明工具：{item.declaresTools.map((d) => <code key={d}>{d}</code>)}
                  </div>
                )}
                {(healthRow?.reason || item.error) && status !== 'healthy' && (
                  <div className="ext-err"><Icon name="alert" size={14} /> {healthRow?.reason || item.error}</div>
                )}
                {status === 'healthy' && healthRow?.reason && (
                  <div className="ext-meta">{healthRow.reason}</div>
                )}
              </div>
            );
          })}
          {missingOnly.map((h) => (
            <div className="ext-card" key={`missing-${h.id}`}>
              <div className="ext-head">
                <div className="ext-title">
                  <span className="ext-dot warn" />
                  <span className="ext-name">{h.name || h.id}</span>
                  <span className="ext-status missing">{STATUS_LABEL.missing}</span>
                </div>
              </div>
              <div className="ext-meta"><code>{h.id}</code></div>
              {h.reason && (
                <div className="ext-err"><Icon name="alert" size={14} /> {h.reason}</div>
              )}
            </div>
          ))}
        </div>
        );
      })()}

      {!isMarket && (
        <>
          <h3 className="set-h">
            {tab === 'mcp' ? '接入 MCP' : '安装 Skill'}
            <button type="button" className="set-h-btn" onClick={() => setOpenInstall((v) => !v)}>
              <Icon name={openInstall ? 'close' : 'plus'} size={14} /> {openInstall ? '收起' : '添加'}
            </button>
          </h3>

          {openInstall && (
            <div className="ext-install">
              {tab === 'mcp' && (
                <div className="set-tabs ext-mode-tabs">
                  <button
                    type="button"
                    className={`set-tab ${mcpMode === 'remote' ? 'is-on' : ''}`}
                    onClick={() => setMcpMode('remote')}
                  >
                    远程（URL + 口令）
                  </button>
                  <button
                    type="button"
                    className={`set-tab ${mcpMode === 'local' ? 'is-on' : ''}`}
                    onClick={() => setMcpMode('local')}
                  >
                    本地（stdio / 清单）
                  </button>
                </div>
              )}

              {tab === 'mcp' && mcpMode === 'remote' ? (
                <div className="ext-remote-form">
                  <div className="set-grid">
                    <div className="set-field full">
                      <label className="set-label">服务地址</label>
                      <input
                        className="set-input"
                        value={remoteForm.url}
                        onChange={(e) => setRemoteForm({ ...remoteForm, url: e.target.value })}
                        placeholder="https://mcp.example.com/mcp"
                      />
                    </div>
                    <div className="set-field full">
                      <label className="set-label">访问口令 / Token（可选）</label>
                      <input
                        className="set-input"
                        type="password"
                        value={remoteForm.token}
                        onChange={(e) => setRemoteForm({ ...remoteForm, token: e.target.value })}
                        placeholder="写入 credentials.toml，不会出现在清单里"
                      />
                    </div>
                    <div className="set-field">
                      <label className="set-label">显示名称</label>
                      <input
                        className="set-input"
                        value={remoteForm.name}
                        onChange={(e) => setRemoteForm({ ...remoteForm, name: e.target.value })}
                        placeholder="例如 券商持仓 / 行情桥"
                      />
                    </div>
                    <div className="set-field">
                      <label className="set-label">传输协议</label>
                      <select
                        className="set-input"
                        value={remoteForm.transport}
                        onChange={(e) => setRemoteForm({ ...remoteForm, transport: e.target.value })}
                      >
                        <option value="http">Streamable HTTP（推荐）</option>
                        <option value="sse">遗留 HTTP+SSE</option>
                      </select>
                    </div>
                    <div className="set-field">
                      <label className="set-label">扩展 ID（可选）</label>
                      <input
                        className="set-input"
                        value={remoteForm.id}
                        onChange={(e) => setRemoteForm({ ...remoteForm, id: e.target.value })}
                        placeholder="自动根据域名生成"
                      />
                    </div>
                  </div>
                  <div className="set-field full">
                    <label className="set-label">能力类型（可多选）</label>
                    <div className="ext-tags">
                      {MCP_CAPABILITIES.map((c) => (
                        <button
                          key={c.id}
                          type="button"
                          className={`ext-chip ${remoteForm.capabilities.includes(c.id) ? 'is-on' : ''}`}
                          onClick={() => toggleCapability(c.id)}
                        >
                          {c.label}
                        </button>
                      ))}
                    </div>
                    <span className="ext-hint">
                      持仓类可再去「持仓源」绑定；行情类可去「行情源」绑定。投研 / 量化工具会直接进入 Agent 工具箱。
                    </span>
                  </div>
                </div>
              ) : (
                <textarea
                  className="set-input ext-textarea"
                  value={source}
                  onChange={(e) => setSource(e.target.value)}
                  placeholder={tab === 'mcp'
                    ? '本地目录 / manifest.json 路径 / git 仓库 URL，或直接粘贴 JSON 清单'
                    : '技能目录路径（内含 skill.toml 或 SKILL.md）'}
                  rows={3}
                />
              )}

              <div className="ext-install-actions">
                <button
                  type="button"
                  className="set-btn set-btn-primary"
                  disabled={busy === 'install' || !canInstall}
                  onClick={() => install(false)}
                >
                  {busy === 'install' ? '安装中…' : '安装并启用'}
                </button>
                <span className="ext-hint">
                  {tab === 'mcp'
                    ? (mcpMode === 'remote'
                      ? 'Token 只写入本机 credentials.toml（0600）；清单里只保留请求头键名。'
                      : '本地密钥请写入 credentials.toml 的 [extensions.mcp.&lt;id&gt;.env]，绝不写进清单。')
                    : 'Skill 只注入提示词，不执行任何代码；命中触发词时才会生效。'
                      + ' 想让它带上行情源，就在 skill.toml 里加 [[data_sources]]。'}
                </span>
              </div>
            </div>
          )}
        </>
      )}

      {msg && <div className={`set-msg ${msgType}`} style={{ marginTop: 10 }}>{msg}</div>}

      {pending && (
        <div className="ext-confirm">
          <div className="ext-confirm-head">
            <Icon name="alert" size={17} />
            <strong>{pending.id} 申请敏感权限</strong>
          </div>
          <div className="ext-tags">
            {pending.permissions.map((p) => <span className="ext-chip warn" key={p}>{p}</span>)}
          </div>
          <div className="ext-confirm-body">
            该扩展申请写入或交易能力。默认拒绝；仅在你确认来源可信后才继续。
            <strong> 交易类工具无论是否确认都会被内核永久拒绝。</strong>
          </div>
          <div className="ext-install-actions">
            <button type="button" className="set-btn" onClick={() => { setPending(null); setMsg('已拒绝安装'); setMsgType('err'); }}>
              拒绝
            </button>
            <button type="button" className="set-btn set-btn-primary" disabled={busy === 'install'} onClick={() => install(true)}>
              确认风险并安装
            </button>
          </div>
        </div>
      )}
    </div>
  );
}

/* ==================== 行情源（用户自建：MCP / Skill） ==================== */
function MarketSourcesPanel() {
  const [status, setStatus] = useState(null);
  const [tools, setTools] = useState([]);
  const [busy, setBusy] = useState('');
  const [msg, setMsg] = useState('');
  const [msgType, setMsgType] = useState('');
  const [probeOf, setProbeOf] = useState('');
  const [probeSymbol, setProbeSymbol] = useState('');
  const [probeResult, setProbeResult] = useState(null);
  const [form, setForm] = useState({
    id: '', tool: '', priority: 10, symbols_arg: '', currency: '',
    chart_tool: '', chart_symbol_arg: '',
  });

  const reload = useCallback(() => {
    fetch('/api/market/providers').then((r) => r.json()).then(setStatus).catch(() => setStatus(null));
    fetch('/api/tools?source=mcp').then((r) => r.json())
      .then((d) => setTools((d.tools || []).filter((t) => t.permission === 'read' || t.permission === 'network')))
      .catch(() => setTools([]));
  }, []);
  useEffect(() => { reload(); }, [reload]);

  const call = async (url, method = 'POST', body) => {
    const opt = { method };
    if (body !== undefined) {
      opt.headers = { 'Content-Type': 'application/json' };
      opt.body = JSON.stringify(body);
    }
    const r = await fetch(url, opt);
    let data;
    try { data = await r.json(); } catch { data = { ok: r.ok }; }
    if (!r.ok && !data.detail) data.detail = 'HTTP ' + r.status;
    return data;
  };

  const bind = async () => {
    if (!form.id.trim() || !form.tool) { setMsg('请填写绑定 id 并选择工具'); setMsgType('err'); return; }
    setBusy('bind');
    setMsg('绑定中…');
    setMsgType('busy');
    try {
      const d = await call('/api/market/providers', 'POST', {
        id: form.id.trim(), kind: 'mcp', tool: form.tool,
        priority: Number(form.priority) || 0,
        symbols_arg: form.symbols_arg.trim(), currency: form.currency.trim(),
        chart_tool: form.chart_tool, chart_symbol_arg: form.chart_symbol_arg.trim(),
      });
      if (d.ok) {
        setMsg('已绑定 ' + d.binding.id + ' → ' + d.binding.tool
          + (d.binding.symbolsArg ? '（标的入参 ' + d.binding.symbolsArg + '）' : '')
          + (d.binding.chartTool ? '，K 线 ' + d.binding.chartTool : '')
          + ' · 下一步请点「探测」验证字段映射');
        setMsgType('ok');
        setForm({
          id: '', tool: '', priority: 10, symbols_arg: '', currency: '',
          chart_tool: '', chart_symbol_arg: '',
        });
        reload();
      } else {
        setMsg(d.detail || '绑定失败');
        setMsgType('err');
      }
    } finally { setBusy(''); }
  };

  const unbind = async (b) => {
    if (!window.confirm('解除行情源绑定「' + b.id + '」？')) return;
    setBusy(b.id);
    try {
      const d = await call('/api/market/providers/' + encodeURIComponent(b.id), 'DELETE');
      setMsg(d.ok ? b.id + ' 已解除' : (d.detail || '解除失败'));
      setMsgType(d.ok ? 'ok' : 'err');
      reload();
    } finally { setBusy(''); }
  };

  const probe = async (id, save) => {
    const sym = (probeSymbol || '').trim().toUpperCase();
    if (!sym) { setMsg('请先填一个标的代码再探测，例如 600519 或 AAPL'); setMsgType('err'); return; }
    setBusy('probe:' + id);
    setMsg('调用中…');
    setMsgType('busy');
    try {
      const d = await call('/api/market/providers/probe', 'POST',
        { binding: id, symbols: [sym], save: !!save });
      setProbeResult(d);
      if (!d.ok) {
        setMsg(id + ' 探测失败：' + (d.message || d.detail || d.error));
        setMsgType('err');
      } else if (d.saved) {
        setMsg(id + ' 探测成功，已把识别到的字段映射写回绑定');
        setMsgType('ok');
      } else if (save) {
        setMsg(id + ' 探测成功，但映射不完整（缺 '
          + ((d.detected && d.detected.missing) || []).join('、') + '），未写回');
        setMsgType('warn');
      } else {
        setMsg(id + ' 探测成功');
        setMsgType('ok');
      }
      if (d.saved) reload();
    } finally { setBusy(''); }
  };

  if (!status) return <div className="set-empty">正在读取行情源…</div>;

  const order = status.order || [];
  const issues = status.issues || [];
  const bindings = status.bindings || [];
  const KIND_LABEL = { builtin: '内建', mcp: 'MCP', skill: 'Skill' };

  return (
    <div className="set-block mkt">
      <div className="ext-policy">
        <Icon name="trending-up" size={16} className="ext-policy-ico" />
        <span>
          取行情时按下面的顺序<strong>依次尝试</strong>，任一条成功即采纳。
          {status.preferUserSources ? '你的自建源排在前面' : '内建源排在前面'}
          {status.fallbackToBuiltin ? '，内建源兜底' : '，且已关闭内建兜底'}。
          每条结果都带上实际来源，Agent 引用的价格可溯源到具体数据源。
        </span>
      </div>

      <h3 className="set-h">来源顺序</h3>
      <div className="mkt-chain">
        {order.map((s, i) => (
          <React.Fragment key={s.name + '-' + i}>
            {i > 0 && <span className="mkt-arrow"><Icon name="chevron-right" size={13} /></span>}
            <span className={'mkt-node ' + s.kind}>
              <span className="mkt-node-name">{s.name}</span>
              <span className="mkt-node-kind">{KIND_LABEL[s.kind] || s.kind}</span>
            </span>
          </React.Fragment>
        ))}
        {order.length === 0 && <span className="mkt-hint">没有任何可用行情源</span>}
      </div>

      {issues.length > 0 && (
        <div className="mkt-issues">
          {issues.map((it, i) => (
            <div className={'mkt-issue ' + (it.level === 'error' ? 'err' : 'warn')} key={it.binding + '-' + i}>
              <Icon name="alert" size={13} />
              <code>{it.binding}</code>
              <span>{it.reason}</span>
            </div>
          ))}
        </div>
      )}

      <h3 className="set-h">已声明的绑定 <span className="set-h-n">{bindings.length}</span></h3>
      {bindings.length === 0 ? (
        <div className="set-empty">
          还没有自建行情源。先装一个提供行情能力的 MCP server，再把它的工具绑到下面。
        </div>
      ) : (
        <div className="ext-list">
          {bindings.map((b) => (
            <div className="ext-card" key={b.id}>
              <div className="ext-head">
                <div className="ext-title">
                  <span className={'ext-dot ' + (b.enabled ? 'on' : 'off')} />
                  <span className="ext-name">{b.label || b.id}</span>
                  <span className={'ext-tag mkt-kind-' + b.kind}>{KIND_LABEL[b.kind] || b.kind}</span>
                  {b.priority > 0 && <span className="ext-ver">优先级 {b.priority}</span>}
                </div>
                <div className="ext-actions">
                  <button
                    type="button"
                    className="ext-btn"
                    disabled={busy === 'probe:' + b.id}
                    onClick={() => { setProbeOf(b.id); setProbeResult(null); }}
                  >
                    <Icon name="search" size={14} /> 探测
                  </button>
                  {b.skillId ? (
                    <span className="mkt-owned" title="由 Skill 声明，请编辑该 Skill 的 data_sources">
                      <Icon name="doc" size={13} /> {b.skillId}
                    </span>
                  ) : (
                    <button
                      type="button"
                      className="ext-btn ext-btn-danger"
                      disabled={busy === b.id}
                      onClick={() => unbind(b)}
                      title="解除绑定"
                    >
                      <Icon name="trash" size={14} />
                    </button>
                  )}
                </div>
              </div>

              <div className="ext-meta">
                <code>{b.tool || '未绑定工具'}</code>
                <span> · 溯源标签 {b.sourceLabel}</span>
                {b.symbolsArg && <span> · 标的入参 {b.symbolsArg}</span>}
              </div>

              {Object.keys(b.quoteMap || {}).length > 0 && (
                <div className="ext-meta ext-meta-tight">
                  字段映射：
                  {Object.entries(b.quoteMap).map(([k, v]) => <code key={k}>{k}→{v}</code>)}
                </div>
              )}

              {(b.chartTool || (b.chartMap && b.chartMap.rows)) && (
                <div className="ext-meta ext-meta-tight">
                  K 线：{b.chartTool ? <code>{b.chartTool}</code> : '未绑定工具'}
                  {b.chartMap && b.chartMap.rows ? <code> rows→{b.chartMap.rows}</code> : null}
                </div>
              )}

              {probeOf === b.id && (
                <div className="mkt-probe">
                  <div className="mkt-probe-row">
                    <input
                      className="set-input mkt-probe-input"
                      value={probeSymbol}
                      onChange={(e) => setProbeSymbol(e.target.value)}
                      placeholder="标的代码，如 600519 / AAPL"
                    />
                    <button type="button" className="set-btn" disabled={busy === 'probe:' + b.id}
                      onClick={() => probe(b.id, false)}>试一下</button>
                    <button type="button" className="set-btn set-btn-primary" disabled={busy === 'probe:' + b.id}
                      onClick={() => probe(b.id, true)}>探测并落盘映射</button>
                    <button type="button" className="set-btn"
                      onClick={() => { setProbeOf(''); setProbeResult(null); }}>收起</button>
                  </div>
                  <div className="mkt-probe-hint">
                    探测会真实调用一次你的数据源，显示「原始返回 → 识别出的字段 → 归一化结果」。
                    确认无误后点「探测并落盘映射」，把识别结果写进绑定，之后就不再依赖运行时自动探测。
                  </div>

                  {probeResult && probeResult.ok && (
                    <React.Fragment>
                      {probeResult.detected && (
                        <div className="mkt-probe-det">
                          rows 路径 <code>{probeResult.detected.usedPath || '—'}</code> ·
                          共 {probeResult.detected.rowCount} 行 ·
                          识别字段 <code>{JSON.stringify(probeResult.detected.fields)}</code>
                          {probeResult.detected.missing && probeResult.detected.missing.length > 0 && (
                            <span className="mkt-probe-miss">
                              未能识别 {probeResult.detected.missing.join('、')}，需手工在绑定里指定 quote_map
                            </span>
                          )}
                        </div>
                      )}
                      <div className="mkt-probe-quotes">
                        {(probeResult.quotes || []).map((q) => (
                          q.error ? (
                            <div className="mkt-q err" key={q.symbol}>
                              <code>{q.symbol}</code><span>{q.error}</span>
                            </div>
                          ) : (
                            <div className="mkt-q" key={q.symbol}>
                              <code>{q.symbol}</code>
                              <strong>{q.price}</strong>
                              <span className={q.changePct >= 0 ? 'up' : 'down'}>
                                {q.changePct >= 0 ? '+' : ''}{Number(q.changePct || 0).toFixed(2)}%
                              </span>
                              <span className="mkt-q-dim">{q.currency} · {q.source}</span>
                              {q.derived && q.derived.length > 0 && (
                                <span className="ext-chip warn" title="数据源未提供，由本地按昨收派生">
                                  本地派生 {q.derived.join('/')}
                                </span>
                              )}
                            </div>
                          )
                        ))}
                      </div>
                      {probeResult.raw !== undefined && probeResult.raw !== null && (
                        <details className="mkt-raw">
                          <summary>原始返回</summary>
                          <pre>{JSON.stringify(probeResult.raw, null, 2).slice(0, 2000)}</pre>
                        </details>
                      )}
                    </React.Fragment>
                  )}
                </div>
              )}
            </div>
          ))}
        </div>
      )}

      <h3 className="set-h">绑定一个新的行情源</h3>
      <div className="ext-install">
        <div className="mkt-form">
          <label className="mkt-field">
            <span>绑定 id</span>
            <input className="set-input" value={form.id}
              onChange={(e) => setForm({ ...form, id: e.target.value })}
              placeholder="my-feed" />
          </label>
          <label className="mkt-field mkt-field-wide">
            <span>MCP 工具</span>
            <select className="set-input" value={form.tool}
              onChange={(e) => setForm({ ...form, tool: e.target.value })}>
              <option value="">— 选择一个已启用的 MCP 工具 —</option>
              {tools.map((t) => (
                <option value={t.id} key={t.id}>{t.name}（{t.id}）</option>
              ))}
            </select>
          </label>
          <label className="mkt-field">
            <span>优先级</span>
            <input className="set-input" type="number" value={form.priority}
              onChange={(e) => setForm({ ...form, priority: e.target.value })} />
          </label>
          <label className="mkt-field">
            <span>标的入参（可留空）</span>
            <input className="set-input" value={form.symbols_arg}
              onChange={(e) => setForm({ ...form, symbols_arg: e.target.value })}
              placeholder="自动探测" />
          </label>
          <label className="mkt-field">
            <span>默认币种（可留空）</span>
            <input className="set-input" value={form.currency}
              onChange={(e) => setForm({ ...form, currency: e.target.value })}
              placeholder="CNY / HKD / USD" />
          </label>
          <label className="mkt-field mkt-field-wide">
            <span>K 线工具（可留空，不影响行情）</span>
            <select className="set-input" value={form.chart_tool}
              onChange={(e) => setForm({ ...form, chart_tool: e.target.value })}>
              <option value="">— 不绑定 K 线 —</option>
              {tools.map((t) => (
                <option value={t.id} key={t.id}>{t.name}（{t.id}）</option>
              ))}
            </select>
          </label>
          <label className="mkt-field">
            <span>K 线标的入参（可留空）</span>
            <input className="set-input" value={form.chart_symbol_arg}
              onChange={(e) => setForm({ ...form, chart_symbol_arg: e.target.value })}
              disabled={!form.chart_tool}
              placeholder={form.chart_tool ? '自动探测，通常是 symbol' : '先选 K 线工具'} />
          </label>
        </div>
        <div className="ext-install-actions">
          <button type="button" className="set-btn set-btn-primary"
            disabled={busy === 'bind' || !form.id.trim() || !form.tool}
            onClick={bind}>
            {busy === 'bind' ? '绑定中…' : '绑定'}
          </button>
          <span className="ext-hint">
            优先级越大越靠前，内建源恒在最后兜底。字段映射要靠真实返回才能确定——
            绑完请立刻点「探测」验证，确认后落盘。K 线工具可留空，此时 K 线自动走内建源。
          </span>
        </div>
      </div>

      {tools.length === 0 && (
        <div className="mkt-hint" style={{ marginTop: 10 }}>
          当前没有可用的 MCP 工具。先到上面的「MCP」页签装一个提供行情能力的 server 并启用。
        </div>
      )}

      {msg && <div className={'set-msg ' + msgType} style={{ marginTop: 10 }}>{msg}</div>}
    </div>
  );
}

/* ============================ ⑤ 持仓源 ============================ */
const PF_RESOURCES = [
  { id: 'holdings', label: '持仓', required: true },
  { id: 'trades', label: '交易流水' },
  { id: 'dividends', label: '股息' },
  { id: 'brokers', label: '券商' },
  { id: 'securities', label: '标的' },
];
const PF_KIND_LABEL = { builtin: '内建', mcp: 'MCP', skill: 'Skill' };
const PF_MARKET_LABEL = { us: '美股', cn: 'A股', hk: '港股', all: '全部市场' };

function pfIngestSource(source) {
  const value = String(source || '');
  if (value === 'local') return { key: 'manual', label: '手动录入', detail: '数据管理中的手动新增或编辑' };
  if (value.startsWith('preview:')) return { key: 'agent', label: 'Agent 录入', detail: 'Agent 识别、确认后写入' };
  return { key: 'external', label: 'MCP / Skill 同步', detail: value || '外部持仓工具' };
}

function pfCall(url, method = 'POST', body) {
  return fetch(url, {
    method,
    ...(body !== undefined
      ? { headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }
      : {}),
  }).then(async (r) => {
    let data;
    try { data = await r.json(); } catch { data = { ok: r.ok }; }
    if (!r.ok && !data.detail) data.detail = 'HTTP ' + r.status;
    return data;
  });
}

function PortfolioSourcesPanel() {
  const [status, setStatus] = useState(null);
  const [tools, setTools] = useState([]);
  const [busy, setBusy] = useState('');
  const [msg, setMsg] = useState('');
  const [msgType, setMsgType] = useState('');
  const [probeOf, setProbeOf] = useState('');
  const [probeRes, setProbeRes] = useState('holdings');
  const [probeMkt, setProbeMkt] = useState('');
  const [probeResult, setProbeResult] = useState(null);
  const [form, setForm] = useState({
    id: '', tool: '', tradesTool: '', dividendsTool: '', brokersTool: '',
    securitiesTool: '', market: 'us', currency: '',
  });

  const reload = useCallback(() => {
    fetch('/api/portfolio/sources').then((r) => r.json()).then(setStatus).catch(() => setStatus(null));
    fetch('/api/tools?source=mcp').then((r) => r.json())
      .then((d) => setTools((d.tools || []).filter((t) => t.permission === 'read' || t.permission === 'network')))
      .catch(() => setTools([]));
  }, []);
  useEffect(() => { reload(); }, [reload]);

  const bind = async () => {
    if (!form.id.trim() || !form.tool) { setMsg('请填写绑定 id，并至少选择一个「持仓」工具'); setMsgType('err'); return; }
    setBusy('bind'); setMsg('绑定中…'); setMsgType('busy');
    try {
      const d = await pfCall('/api/portfolio/sources', 'POST', {
        id: form.id.trim(), kind: 'mcp',
        tool: form.tool, tradesTool: form.tradesTool, dividendsTool: form.dividendsTool,
        brokersTool: form.brokersTool, securitiesTool: form.securitiesTool,
        market: form.market, currency: form.currency.trim(),
      });
      if (d.ok) {
        setMsg('已绑定 ' + d.binding.id + ' · 下一步请点「探测」验证字段映射');
        setMsgType('ok');
        setForm({ id: '', tool: '', tradesTool: '', dividendsTool: '', brokersTool: '', securitiesTool: '', market: 'us', currency: '' });
        reload();
      } else { setMsg(d.detail || '绑定失败'); setMsgType('err'); }
    } finally { setBusy(''); }
  };

  const unbind = async (b) => {
    if (!window.confirm('解除持仓源绑定「' + b.id + '」？\n本地库里已同步的数据不会被删除。')) return;
    setBusy(b.id);
    try {
      const d = await pfCall('/api/portfolio/sources/' + encodeURIComponent(b.id), 'DELETE');
      setMsg(d.ok ? b.id + ' 已解除' : (d.detail || '解除失败'));
      setMsgType(d.ok ? 'ok' : 'err');
      reload();
    } finally { setBusy(''); }
  };

  const probe = async (id, save) => {
    setBusy('probe:' + id); setMsg('调用中…'); setMsgType('busy');
    try {
      const d = await pfCall('/api/portfolio/sources/probe', 'POST',
        { binding: id, resource: probeRes, market: probeMkt.trim(), save: !!save });
      setProbeResult(d);
      const det = d.detected || {};
      if (!d.ok && d.detail) { setMsg(id + ' 探测失败：' + d.detail); setMsgType('err'); }
      else if (d.saved) { setMsg(id + ' 的 ' + probeRes + ' 映射已写回绑定'); setMsgType('ok'); }
      else if (save) {
        setMsg('探测不完整（缺 ' + (det.missing || []).join('、') + '），未写回');
        setMsgType('warn');
      } else { setMsg(id + ' 探测完成'); setMsgType('ok'); }
      if (d.saved) reload();
    } finally { setBusy(''); }
  };

  const sync = async () => {
    setBusy('sync'); setMsg('正在按来源链同步到本地库…'); setMsgType('busy');
    try {
      const d = await pfCall('/api/portfolio/sync', 'POST', {});
      if (!d.ok) { setMsg(d.detail || '同步失败'); setMsgType('err'); return; }
      const c = d.counts || {};
      const parts = PF_RESOURCES.filter((r) => c[r.id]).map((r) => r.label + ' ' + c[r.id]);
      const skipped = Number(c.skipped || 0);
      setMsg(parts.length
        ? '已写入：' + parts.join('、') + (skipped ? '；跳过 ' + skipped + ' 条（见下方原因）' : '')
        : '本次没有写入任何数据（来源链为空或全部取数失败 —— 本地库保持原样）');
      setMsgType(parts.length ? (skipped ? 'warn' : 'ok') : 'warn');
      if (d.issues && d.issues.length) setProbeResult({ issues: d.issues });
      reload();
    } finally { setBusy(''); }
  };

  if (!status) return <div className="set-empty">正在读取持仓来源链…</div>;

  const chain = status.sources || [];
  const issues = status.issues || [];
  const declared = status.bindings || [];
  const inv = status.store || {};
  const markets = inv.markets || {};

  return (
    <div className="set-block pf">
      <div className="ext-policy">
        <Icon name="package" size={16} className="ext-policy-ico" />
        <span>
          持仓、交易、股息一律<strong>先写进本地库</strong>，Agent 只读本地库 —— 回答里的每个数字都能溯源到具体来源。
          成本 / 市值 / 盈亏是后端的会计口径，<strong>源没给就留空，本地绝不替你算</strong>。
        </span>
      </div>

      <h3 className="set-h">本地持仓账本</h3>
      <p className="pf-lead">
        这里管理的是<strong>写入本地账本的路径</strong>，不是实时行情供应商。无论数据来自哪里，都会先经过校验、归一化并保存到本机 SQLite；后续持仓分析只读取这份本地账本。
      </p>
      <div className="pf-source-grid">
        <div className="pf-source-card manual"><span className="pf-source-icon"><Icon name="package" size={16} /></span><div><strong>手动录入</strong><span>在数据管理中维护证券、交易、股息和券商</span></div><em>直接写入本地</em></div>
        <div className="pf-source-card agent"><span className="pf-source-icon"><Icon name="brain" size={16} /></span><div><strong>Agent 录入</strong><span>通过对话、图片或文件识别，确认后写入</span></div><em>需用户确认</em></div>
        <div className="pf-source-card external"><span className="pf-source-icon"><Icon name="plug" size={16} /></span><div><strong>MCP / Skill 拉取</strong><span>连接官方或已安装的持仓工具，按需同步</span></div><em>同步后落盘</em></div>
      </div>

      {/* ---- 本地库盘点 ---- */}
      <h3 className="set-h">本地库状态</h3>
      <div className="pf-store">
        {Object.values(markets).map((m) => (
          <div className="pf-store-card" key={m.market}>
            <div className="pf-store-market">{PF_MARKET_LABEL[m.market] || m.market}</div>
            <div className="pf-store-nums">
              {PF_RESOURCES.map((r) => (
                <span key={r.id} className={m[r.id] ? '' : 'is-zero'}>
                  {r.label} <b>{m[r.id] || 0}</b>
                </span>
              ))}
            </div>
            {m.lastSnapshot && <div className="pf-store-snap">最新快照 {m.lastSnapshot}</div>}
          </div>
        ))}
      </div>
      <div className="pf-store-foot">
        <span>最近写入：{inv.lastSyncAt || '尚未写入'} · 本地库是持仓分析的唯一读取来源</span>
        <button type="button" className="set-btn set-btn-primary" onClick={sync} disabled={busy === 'sync'}>
          <Icon name="refresh" size={14} /> {busy === 'sync' ? '同步中…' : '从 MCP / Skill 同步'}
        </button>
      </div>
      {(inv.sources || []).length > 0 && (
        <div className="pf-ingest">
          {(inv.sources || []).slice(0, 8).map((s, i) => (
            <div className="pf-ingest-row" key={s.source + s.resource + s.market + i}>
              <code title={s.source}>{pfIngestSource(s.source).label}</code>
              <span>{PF_RESOURCES.find((r) => r.id === s.resource)?.label || s.resource}</span>
              <span>{PF_MARKET_LABEL[s.market] || s.market}</span>
              <span>{s.rows} 条</span>
              <span className={s.ok ? 'pf-ok' : 'pf-err'}>{s.ok ? '正常' : '有跳过'}</span>
              <span className="pf-ingest-detail">{pfIngestSource(s.source).detail}</span>
            </div>
          ))}
        </div>
      )}

      {/* ---- 来源链 ---- */}
      <h3 className="set-h">外部同步来源</h3>
      <p className="pf-lead">这里的来源只负责“拉取并写入”，不会替代本地账本。来源按优先级尝试，成功取得空仓也会作为有效结果，不会用其他来源覆盖。</p>
      <div className="mkt-chain">
        {chain.map((s, i) => (
          <React.Fragment key={s.name + '-' + i}>
            {i > 0 && <span className="mkt-arrow">→</span>}
            <span className={'mkt-node ' + s.kind}>
              <span className="mkt-node-name">{s.name}</span>
              <span className="mkt-node-kind">{PF_KIND_LABEL[s.kind] || s.kind}</span>
            </span>
          </React.Fragment>
        ))}
        {chain.length === 0 && <span className="mkt-hint">没有可用持仓源（未配自托管后端也没接 MCP 时属正常）</span>}
      </div>

      {issues.length > 0 && (
        <div className="mkt-issues">
          {issues.map((it, i) => (
            <div className={'mkt-issue ' + (it.level === 'error' ? 'err' : 'warn')} key={(it.binding || '') + '-' + i}>
              <Icon name="alert" size={13} />
              <code>{it.binding}</code>
              <span>{it.reason}</span>
            </div>
          ))}
        </div>
      )}

      {/* ---- 已声明的绑定 ---- */}
      <h3 className="set-h">已连接的 MCP / Skill <span className="set-h-n">{declared.length}</span></h3>
      {declared.length === 0 ? (
        <div className="set-empty">
          还没有外部同步连接。先安装能提供持仓的 MCP server，或在 Skill 里声明持仓工具；连接后可按需拉取并写入本地账本。
        </div>
      ) : (
        <div className="ext-list">
          {declared.map((b) => (
            <div className="ext-card" key={b.id}>
              <div className="ext-head">
                <div className="ext-title">
                  <span className={'ext-dot ' + (b.enabled ? 'on' : 'off')} />
                  <span className="ext-name">{b.label || b.id}</span>
                  <span className={'ext-tag mkt-kind-' + b.kind}>{PF_KIND_LABEL[b.kind] || b.kind}</span>
                  {b.market && <span className="ext-ver">{PF_MARKET_LABEL[b.market] || b.market}</span>}
                </div>
                <div className="ext-actions">
                  <button type="button" className="ext-btn" disabled={busy === 'probe:' + b.id}
                    onClick={() => { setProbeOf(b.id); setProbeResult(null); setProbeMkt(b.market || ''); }}>
                    <Icon name="search" size={14} /> 探测
                  </button>
                  {b.skillId ? (
                    <span className="mkt-owned" title="由 Skill 声明，请编辑该 Skill 的 data_sources">
                      <Icon name="doc" size={13} /> {b.skillId}
                    </span>
                  ) : (
                    <button type="button" className="ext-btn ext-btn-danger" disabled={busy === b.id}
                      onClick={() => unbind(b)} title="解除绑定">
                      <Icon name="trash" size={14} />
                    </button>
                  )}
                </div>
              </div>

              <div className="ext-meta ext-meta-tight">
                {PF_RESOURCES.filter((r) => (b.tools || {})[r.id]).map((r) => (
                  <code key={r.id}>{r.label}→{(b.tools || {})[r.id]}</code>
                ))}
                {!(b.tools || {}).holdings && <span className="pf-warn">未绑定持仓工具</span>}
              </div>
              {b.marketArg && <div className="ext-meta ext-meta-tight">市场入参 <code>{b.marketArg}</code></div>}
              {Object.values(b.maps || {}).some((m) => m && Object.keys(m).length) && (
                <div className="ext-meta ext-meta-tight">
                  {Object.entries(b.maps || {}).map(([res, m]) => m && Object.keys(m).length > 0 && (
                    <code key={res}>{res}: {Object.entries(m).map(([k, v]) => `${k}→${v}`).join(' , ')}</code>
                  ))}
                </div>
              )}

              {probeOf === b.id && (
                <div className="mkt-probe">
                  <div className="mkt-probe-row">
                    <select className="set-input" value={probeRes}
                      onChange={(e) => setProbeRes(e.target.value)} aria-label="探测资源">
                      {PF_RESOURCES.map((r) => <option key={r.id} value={r.id}>{r.label}</option>)}
                    </select>
                    <select className="set-input" value={probeMkt}
                      onChange={(e) => setProbeMkt(e.target.value)} aria-label="探测市场">
                      <option value="us">美股</option>
                      <option value="cn">A股</option>
                      <option value="hk">港股</option>
                    </select>
                    <button type="button" className="set-btn" disabled={busy === 'probe:' + b.id}
                      onClick={() => probe(b.id, false)}>试一下</button>
                    <button type="button" className="set-btn set-btn-primary" disabled={busy === 'probe:' + b.id}
                      onClick={() => probe(b.id, true)}>探测并落盘</button>
                    <button type="button" className="set-btn"
                      onClick={() => { setProbeOf(''); setProbeResult(null); }}>收起</button>
                  </div>
                  <div className="mkt-probe-hint">
                    会真实调用一次你的数据源。确认「rows 路径 / 识别字段 / 归一化结果」无误后再落盘 ——
                    落盘后不再依赖运行时自动探测，上游返回形状变了也不会悄悄取错。
                  </div>

                  {probeResult && (probeResult.detected || probeResult.error) && (
                    <div className="pf-probe">
                      {probeResult.error && <div className="mkt-probe-miss">调用失败：{probeResult.error}</div>}
                      {probeResult.detected && (
                        <React.Fragment>
                          <div className="mkt-probe-det">
                            rows 路径 <code>{probeResult.rowsPath || '—'}</code> ·
                            共 {probeResult.rowCount} 行 ·
                            入参 <code>{JSON.stringify(probeResult.args)}</code>
                          </div>
                          <div className="pf-map">
                            {Object.entries(probeResult.detected.fields || {}).map(([k, v]) => (
                              <code key={k}>{k}←{v}</code>
                            ))}
                            {Object.keys(probeResult.detected.fields || {}).length === 0
                              && <span className="pf-warn">没识别出任何字段</span>}
                          </div>
                          {(probeResult.detected.missing || []).length > 0 && (
                            <div className="mkt-probe-miss">
                              必填字段没匹配上：{probeResult.detected.missing.join('、')} —— 请在绑定里手工指定
                            </div>
                          )}
                          {(probeResult.detected.missingOptional || []).length > 0 && (
                            <div className="pf-note">
                              源没提供：{probeResult.detected.missingOptional.join('、')} ——
                              成本 / 市值 / 盈亏是后端会计口径，<strong>本地不会替你算</strong>，入库后留空。
                            </div>
                          )}
                          {(probeResult.rows || []).length > 0 && (
                            <pre className="pf-raw">
{JSON.stringify(probeResult.rows.slice(0, 3), null, 2)}
                            </pre>
                          )}
                        </React.Fragment>
                      )}
                    </div>
                  )}
                </div>
              )}
            </div>
          ))}
        </div>
      )}

      {/* ---- 新增绑定 ---- */}
      <h3 className="set-h">连接一个外部持仓工具</h3>
      <div className="pf-form">
        <label className="set-field">
          <span>绑定 id</span>
          <input className="set-input" value={form.id} onChange={(e) => setForm({ ...form, id: e.target.value })}
            placeholder="例如 my-broker" />
        </label>
        {PF_RESOURCES.map((r) => (
          <label className="set-field" key={r.id}>
            <span>{r.label}{r.required ? ' *' : ''}</span>
            <select className="set-input" value={form[r.id === 'holdings' ? 'tool' : r.id + 'Tool'] || ''}
              onChange={(e) => setForm({ ...form, [r.id === 'holdings' ? 'tool' : r.id + 'Tool']: e.target.value })}>
              <option value="">未绑定</option>
              {tools.map((t) => <option key={t.id} value={t.id}>{t.id}</option>)}
            </select>
          </label>
        ))}
        <label className="set-field">
          <span>市场</span>
          <select className="set-input" value={form.market} onChange={(e) => setForm({ ...form, market: e.target.value })}>
            <option value="us">美股</option>
            <option value="cn">A股</option>
            <option value="hk">港股</option>
            <option value="all">全部市场</option>
          </select>
        </label>
        <label className="set-field">
          <span>默认币种</span>
          <input className="set-input" value={form.currency} onChange={(e) => setForm({ ...form, currency: e.target.value })}
            placeholder="留空跟随市场（CNY / USD / HKD）" />
        </label>
      </div>
      <div className="pf-form-foot">
        <button type="button" className="set-btn set-btn-primary" onClick={bind} disabled={busy === 'bind'}>
          {busy === 'bind' ? '绑定中…' : '绑定'}
        </button>
        <span className="pf-note">
          连接只保存工具和字段映射，不会自动覆盖本地数据；需要你主动点“同步”才会拉取并入库。绑定阶段只读取入参定义，<strong>不会</strong>在你点「探测」前发起真实调用。
        </span>
      </div>

      {msg && <div className={'set-msg ' + msgType} style={{ marginTop: 10 }}>{msg}</div>}
    </div>
  );
}

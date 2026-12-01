import React, { useState, useEffect, useCallback } from 'react';
import PortfolioApp from './data/PortfolioApp.jsx';
import CommandBar from './agent/CommandBar.jsx';
import AgentCanvas from './agent/AgentCanvas.jsx';
import AgentConsole from './agent/AgentConsole.jsx';
import RunWorkspace from './agent/RunWorkspace.jsx';
import SessionSidebar from './agent/SessionSidebar.jsx';
import ProactiveBanner from './agent/ProactiveBanner.jsx';
import { useAgentStream } from './agent/hook/useAgentStream.js';
import './agent/agent.css';
import SettingsCenter from './llm/SettingsCenter.jsx';
import AppHeader from './AppHeader.jsx';

const MODE_KEY = 'lumavest.mode';
const THEME_KEY = 'portfolio-theme';
const SESSION_KEY = 'lumavest.active-session';
/** Default cast when Planner later enters the research workflow. */
const DEFAULT_AGENTS = ['value', 'technic', 'risk', 'bull', 'bear', 'evidence'];

const getInitialMode = () => {
  try {
    const saved = localStorage.getItem(MODE_KEY);
    if (saved === 'agent' || saved === 'data') return saved;
  } catch {
    /* localStorage 不可用时退回默认模式 */
  }
  return 'agent';
};

const getInitialTheme = () => {
  try {
    const saved = localStorage.getItem(THEME_KEY);
    if (saved === 'light' || saved === 'dark') return saved;
  } catch {
    /* 忽略 */
  }
  return window.matchMedia?.('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
};

export default function App() {
  const [mode, setMode] = useState(getInitialMode);
  const [theme] = useState(getInitialTheme);
  const [showSplash, setShowSplash] = useState(true);
  const [consoleOpen, setConsoleOpen] = useState(false);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [localDataReady, setLocalDataReady] = useState(null);
  const [llmConfigured, setLlmConfigured] = useState(false);
  const [providersVersion, setProvidersVersion] = useState(0);
  const [llmPrompt, setLlmPrompt] = useState('');
  const stream = useAgentStream();
  const { widgets, runs, turns, currentQuery, activity, status, phase, error, ask, retry, reset, abort, startTurn, setPhase, replaySession } = stream;
  const [images, setImages] = useState([]);
  const [sidebarOpen, setSidebarOpen] = useState(true);
  const [sessionRefreshKey, setSessionRefreshKey] = useState(0);
  const [intentHint, setIntentHint] = useState('');
  const [focusedAgent, setFocusedAgent] = useState(null);

  const refreshLlmStatus = useCallback(() => {
    const stamp = Date.now();
    return Promise.all([
      fetch(`/api/health?_=${stamp}`, { cache: 'no-store' }).then((response) => (response.ok ? response.json() : null)),
      fetch(`/api/llm/providers?_=${stamp}`, { cache: 'no-store' }).then((response) => (response.ok ? response.json() : null)),
    ])
      .then(([health, modelSources]) => {
        const providers = modelSources?.providers || [];
        const usable = providers.some((provider) => (
          provider.hasKey || /127\.0\.0\.1|localhost|\[::1\]/i.test(String(provider.baseUrl || ''))
        ));
        setLlmConfigured(Boolean(health?.llmConfigured || usable));
        setProvidersVersion((n) => n + 1);
      })
      .catch(() => {});
  }, []);

  useEffect(() => {
    try {
      localStorage.setItem(MODE_KEY, mode);
    } catch {
      /* 忽略写入失败（隐私模式 / 打包环境） */
    }
  }, [mode]);

  useEffect(() => {
    let sessionId = '';
    try { sessionId = localStorage.getItem(SESSION_KEY) || ''; } catch { /* 忽略 */ }
    if (!sessionId) return undefined;
    replaySession(sessionId).catch(() => {
      try { localStorage.removeItem(SESSION_KEY); } catch { /* 忽略 */ }
    });
    return undefined;
  }, [replaySession]);

  useEffect(() => {
    const controller = new AbortController();
    const stamp = Date.now();
    Promise.all([
      fetch(`/api/health?_=${stamp}`, { signal: controller.signal, cache: 'no-store' }).then((response) => (response.ok ? response.json() : null)),
      fetch(`/api/llm/providers?_=${stamp}`, { signal: controller.signal, cache: 'no-store' }).then((response) => (response.ok ? response.json() : null)),
    ])
      .then(([health, modelSources]) => {
        const usable = (modelSources?.providers || []).some((provider) => (
          provider.hasKey || /127\.0\.0\.1|localhost|\[::1\]/i.test(String(provider.baseUrl || ''))
        ));
        setLlmConfigured(Boolean(health?.llmConfigured || usable));
      })
      .catch((error) => {
        if (error.name !== 'AbortError') setLlmConfigured(false);
      });
    return () => controller.abort();
  }, []);

  useEffect(() => {
    const timer = window.setTimeout(() => setShowSplash(false), 900);
    return () => window.clearTimeout(timer);
  }, []);

  /* 视口高度：iOS Safari 的地址栏会让 100vh 偏大，用 visualViewport 实测值。
     --cmdbar-h 让思想流抽屉（fixed）精确停在底栏上方，而不是靠魔法数字。 */
  useEffect(() => {
    const root = document.documentElement;
    const sync = () => {
      const h = window.visualViewport?.height || window.innerHeight;
      root.style.setProperty('--app-h', `${h}px`);
    };
    sync();
    window.visualViewport?.addEventListener('resize', sync);
    window.addEventListener('resize', sync);
    window.addEventListener('orientationchange', sync);

    const bar = document.querySelector('.cmdbar');
    let ro;
    if (bar && typeof ResizeObserver !== 'undefined') {
      ro = new ResizeObserver(() => {
        root.style.setProperty('--cmdbar-h', `${bar.offsetHeight}px`);
      });
      ro.observe(bar);
    }
    return () => {
      window.visualViewport?.removeEventListener('resize', sync);
      window.removeEventListener('resize', sync);
      window.removeEventListener('orientationchange', sync);
      ro?.disconnect();
    };
  }, [mode]);

  useEffect(() => {
    const controller = new AbortController();
    fetch('/api/backend/portfolio/us/data', { signal: controller.signal })
      .then((response) => (response.ok ? response.json() : null))
      .then((payload) => {
        const hasData = Boolean(
          (payload?.holdings?.length || 0)
            + (payload?.trades?.length || 0)
            + (payload?.dividends?.length || 0)
        );
        setLocalDataReady(hasData);
      })
      .catch((error) => {
        if (error.name !== 'AbortError') setLocalDataReady(false);
      });
    return () => controller.abort();
  }, []);

  const handleAsk = useCallback(async (text, modelOptions = {}) => {
    try {
      startTurn(text);
      if (llmConfigured === false) {
        setLlmPrompt('尚未配置 LLM API，请先在设置中心配置 API Key。');
        setPhase('blocked');
        return;
      }
      // LASP IntentStage classifies with the LLM; runtime executes the bound plan.
      setPhase('executing');
      setIntentHint('正在识别意图并执行…');
      setConsoleOpen(true);
      setFocusedAgent(null);
      await ask(text, DEFAULT_AGENTS, { images, ...modelOptions });
      setSessionRefreshKey((key) => key + 1);
      setImages([]);
      setIntentHint('');
    } catch (error) {
      setPhase('failed');
      setLlmPrompt(error.message || 'Agent 执行失败，请稍后重试');
    }
  }, [ask, llmConfigured, images, setPhase, startTurn]);

  const handleInsightOpen = useCallback((insight) => {
    const query = String(insight?.deepLinkQuery || '').trim();
    if (!query) return;
    setMode('agent');
    setConsoleOpen(true);
    void handleAsk(query);
  }, [handleAsk]);

  // 底栏的图片上传：走 RunWorkspace 同一条附件通道，保持单一入口
  const uploadImages = useCallback(async (files) => {
    if (files.length > 4 || files.some((f) => f.size > 15 * 1024 * 1024)) {
      setImages([]);
      return;
    }
    try {
      const refs = await Promise.all(files.map(async (file) => {
        const r = await fetch('/api/agent/attachments', { method: 'POST', body: file });
        if (!r.ok) throw new Error('上传失败');
        return (await r.json()).imageRef;
      }));
      setImages(refs);
    } catch {
      setImages([]);
    }
  }, []);

  const handleSwitch = useCallback((next) => {
    setMode(next);
  }, []);

  const handleNewSession = useCallback(async () => {
    const response = await fetch('/api/agent/sessions', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ title: '新投研任务' }) });
    if (!response.ok) return;
    const data = await response.json();
    stream.selectSession(data.sessionId);
    try { localStorage.setItem(SESSION_KEY, data.sessionId); } catch { /* 忽略 */ }
    setPhase('idle'); setIntentHint(''); setConsoleOpen(false);
    setSessionRefreshKey((key) => key + 1);
  }, [setPhase, stream]);

  const handleSelectSession = useCallback(async (session) => {
    try { localStorage.setItem(SESSION_KEY, session.id); } catch { /* 忽略 */ }
    try { await stream.replaySession(session.id); } catch { stream.selectSession(session.id); }
    // Keep the desktop task navigator open. On narrow screens it overlays the
    // canvas, so close it after selecting a task for a cleaner mobile flow.
    if (window.matchMedia('(max-width: 760px)').matches) setSidebarOpen(false);
  }, [stream]);

  const handleResumeRun = useCallback((runId) => {
    setPhase('executing');
    setIntentHint('正在恢复任务…');
    setConsoleOpen(true);
    void ask('', [], { resumeRunId: runId }).finally(() => {
      setIntentHint('');
      setSessionRefreshKey((key) => key + 1);
    });
  }, [ask, setPhase]);

  const handleRenameSession = useCallback(async (session) => {
    const title = window.prompt('请输入任务名称', session.title || '');
    if (title == null || !title.trim()) return;
    const response = await fetch(`/api/agent/sessions/${encodeURIComponent(session.id)}`, {
      method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ title: title.trim() }),
    });
    if (response.ok) setSessionRefreshKey((key) => key + 1);
  }, []);

  const handleArchiveSession = useCallback(async (session) => {
    const response = await fetch(`/api/agent/sessions/${encodeURIComponent(session.id)}/close`, { method: 'POST' });
    if (response.ok) {
      if (session.id === stream.meta?.sessionId) {
        stream.reset();
        try { localStorage.removeItem(SESSION_KEY); } catch { /* 忽略 */ }
      }
      setSessionRefreshKey((value) => value + 1);
    }
  }, [stream]);

  return (
    <div className={`lumavest-root portfolio-app ${theme === 'dark' ? 'portfolio-theme-dark' : ''}`}>
      {showSplash && (
        <div className="lumavest-splash" role="status" aria-label="LumaVest 正在启动">
          <img src="/lumavest-logo.png" alt="LumaVest" className="lumavest-splash-icon" />
          <div className="lumavest-splash-name">LumaVest</div>
          <div className="lumavest-splash-subtitle">流明投研</div>
        </div>
      )}
      <AppHeader mode={mode} onChange={handleSwitch} onOpenSettings={() => setSettingsOpen(true)} />
      {settingsOpen && <SettingsCenter onClose={() => setSettingsOpen(false)} onLlmConfigured={refreshLlmStatus} />}

      {mode === 'data' ? (
        <div className="data-mode-shell">
          <ProactiveBanner
            className="proactive-banner--data"
            refreshKey={sessionRefreshKey}
            onOpen={handleInsightOpen}
          />
          <PortfolioApp onAnalyzeHolding={(holding) => {
            const label = holding.name || holding.shortName || holding.symbol;
            const context = [
              `标的：${label}（${holding.symbol}）`,
              holding.market ? `市场：${holding.market}` : '',
              holding.totalQuantity != null ? `持仓数量：${holding.totalQuantity}` : '',
              holding.avgCost != null ? `加权成本：${holding.avgCost}` : '',
              holding.currentPrice != null ? `当前价格：${holding.currentPrice}` : '',
              holding.pnlAmount != null ? `持仓盈亏：${holding.pnlAmount}` : '',
            ].filter(Boolean).join('；');
            setMode('agent');
            setConsoleOpen(true);
            startTurn(`请分析这只股票，并结合我的持仓给出基本面、估值、风险和后续观察重点。\n\n当前持仓上下文：${context}`);
            void ask(`请分析这只股票，并结合我的持仓给出基本面、估值、风险和后续观察重点。\n\n当前持仓上下文：${context}`, [], {})
              .finally(() => setSessionRefreshKey((key) => key + 1));
          }} />
        </div>
      ) : (
        <div className="agent-mode">
          <SessionSidebar
            open={sidebarOpen}
            onToggle={() => setSidebarOpen((open) => !open)}
            activeSessionId={stream.meta?.sessionId}
            onNew={handleNewSession}
            onSelect={handleSelectSession}
            onRename={handleRenameSession}
            onArchive={handleArchiveSession}
            refreshKey={sessionRefreshKey}
          />
          <div className="agent-main">
            <AgentCanvas
              turns={turns}
              currentQuery={currentQuery}
              activity={activity}
              runs={runs}
              focusedAgent={focusedAgent}
              onClearAgentFocus={() => setFocusedAgent(null)}
              widgets={widgets}
              status={status}
              phase={phase}
              intentHint={intentHint}
              error={error}
              meta={stream.meta}
              onReset={reset}
              onRetry={retry}
              onResume={handleResumeRun}
              onFollowup={(text) => { void handleAsk(text); }}
              onInsightOpen={handleInsightOpen}
              insightRefreshKey={sessionRefreshKey}
              portfolioReady={localDataReady === true}
              header={(
                <>
                  <RunWorkspace stream={stream} taskPhase={phase} intentHint={intentHint} />
                  {(llmConfigured === false || phase === 'blocked' || llmPrompt) && (
                    <div className={`llm-setup-banner ${phase === 'blocked' || llmPrompt ? 'is-error' : ''}`} role="status">
                      {llmConfigured === false ? (
                        <>
                          <button type="button" className="llm-setup-link" onClick={() => setSettingsOpen(true)}>尚未配置 LLM API</button>
                          <span> · {llmPrompt || '请先在设置中心配置 API Key'}</span>
                        </>
                      ) : (
                        <>
                          <strong>对话失败</strong>
                          <span> · {llmPrompt || '请稍后重试'}</span>
                          <button type="button" className="llm-setup-link" onClick={() => setSettingsOpen(true)}>打开设置</button>
                        </>
                      )}
                    </div>
                  )}
                </>
              )}
            />
            <AgentConsole
              runs={runs}
              open={consoleOpen}
              onClose={() => setConsoleOpen(false)}
              selectedAgent={focusedAgent}
              onSelectAgent={setFocusedAgent}
            />
            {images.length > 0 && (
              <div className="attach-strip">
              <span>已附加 {images.length} 张图片</span>
              <button type="button" onClick={() => handleAsk('请识别持仓并生成录入预览')}>识别持仓</button>
              <button type="button" onClick={() => setImages([])}>移除附件</button>
              </div>
            )}
            <CommandBar
            onAsk={handleAsk}
            onAbort={abort}
            running={status === 'running'}
            consoleOpen={consoleOpen}
            onToggleConsole={() => setConsoleOpen((v) => !v)}
            images={images}
            onPickImages={uploadImages}
            onClearImages={() => setImages([])}
            llmConfigured={llmConfigured}
            providersVersion={providersVersion}
            onLlmMissing={() => {
              setLlmPrompt('发送失败：尚未配置 LLM API，请先在设置中心保存模型源。');
              setSettingsOpen(true);
            }}
            />
          </div>
        </div>
      )}
    </div>
  );
}

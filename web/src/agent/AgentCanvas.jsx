import React, { useEffect, useMemo, useRef, useState } from 'react';
import { renderWidget } from './registry/index.jsx';
import { ZONE_ORDER } from './theme/agentTheme.js';
import { getAgent } from './theme/agentTheme.js';
import { FeedbackContext } from './FeedbackContext.jsx';
import ProactiveBanner from './ProactiveBanner.jsx';

const ZONE_LABEL = {
  hero: '结论',
  main: '分析',
  side: '辅助',
  evidence: '溯源',
};

const GLOBAL_MARKETS = [
  { symbol: '^GSPC', name: '标普 500', market: 'US' },
  { symbol: '^IXIC', name: '纳斯达克', market: 'US' },
  { symbol: '^DJI', name: '道琼斯', market: 'US' },
  { symbol: '^HSI', name: '恒生指数', market: 'HK' },
  { symbol: '000001.SS', name: '上证指数', market: 'CN' },
  { symbol: '399001.SZ', name: '深证成指', market: 'CN' },
];

function GlobalMarketWidget() {
  const [rows, setRows] = useState(GLOBAL_MARKETS.map((item) => ({ ...item })));
  const [updatedAt, setUpdatedAt] = useState('');
  const [marketError, setMarketError] = useState('');
  const [marketReloadKey, setMarketReloadKey] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    const load = async () => {
      setMarketError('');
      try {
        const symbols = GLOBAL_MARKETS.map((item) => item.symbol).join(',');
        const timeout = window.setTimeout(() => controller.abort(), 12000);
        const response = await fetch(`/api/backend/market/quote?symbols=${encodeURIComponent(symbols)}`, { signal: controller.signal });
        window.clearTimeout(timeout);
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        const payload = await response.json();
        const bySymbol = Object.fromEntries((payload.data || []).map((item) => [item.symbol, item]));
        setRows(GLOBAL_MARKETS.map((item) => ({ ...item, ...(bySymbol[item.symbol] || {}) })));
        setUpdatedAt(new Date().toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit' }));
      } catch (err) {
        if (err.name !== 'AbortError') { console.warn('全球行情加载失败', err); setMarketError('行情暂不可用'); }
        else setMarketError('行情请求超时');
      }
    };
    load();
    const timer = window.setInterval(load, 60000);
    return () => { controller.abort(); window.clearInterval(timer); };
  }, [marketReloadKey]);

  return (
    <section className="global-market-card">
      <div className="global-market-head">
        <div>
          <span className="global-market-kicker">MARKET PULSE</span>
          <h3>全球市场行情</h3>
        </div>
        <button type="button" className="global-market-fresh global-market-retry" onClick={() => setMarketReloadKey((key) => key + 1)} title="重新获取行情">
          {updatedAt ? `更新于 ${updatedAt}` : (marketError || '正在获取行情')}
        </button>
      </div>
      <div className="global-market-grid">
        {rows.map((row) => {
          const price = row.price ?? row.regularMarketPrice;
          const changePct = row.changePct ?? row.regularMarketChangePercent;
          const positive = Number(changePct) >= 0;
          return (
            <div className="global-market-item" key={row.symbol}>
              <div className="global-market-label"><span>{row.market}</span>{row.name}</div>
              <strong>{price == null ? '—' : Number(price).toLocaleString('en-US', { maximumFractionDigits: 2 })}</strong>
              <span className={positive ? 'market-up' : 'market-down'}>
                {changePct == null ? '等待数据' : `${positive ? '+' : ''}${Number(changePct).toFixed(2)}%`}
              </span>
            </div>
          );
        })}
      </div>
    </section>
  );
}

function groupWidgets(widgets = []) {
  const seen = new Map();
  for (const w of widgets) {
    const key = w.type === 'DebateStage' ? w.id : `${w.agent || ''}:${w.topicKey || w.id}`;
    seen.set(key, w);
  }
  const list = [...seen.values()];
  const out = { hero: [], main: [], side: [], evidence: [] };
  for (const w of list) {
    const zone = w.layout?.zone && out[w.layout.zone] ? w.layout.zone : 'main';
    out[zone].push(w);
  }
  for (const z of ZONE_ORDER) {
    out[z].sort((a, b) => (a.layout?.order ?? 99) - (b.layout?.order ?? 99));
  }
  return out;
}

function WidgetSections({ widgets = [], runId = null, sessionId = null }) {
  const grouped = useMemo(() => groupWidgets(widgets), [widgets]);
  const hasAny = ZONE_ORDER.some((zone) => grouped[zone].length);
  if (!hasAny) return null;
  return (
    <FeedbackContext.Provider value={{ runId, sessionId }}>
      <div className="chat-widget-stack">
        {ZONE_ORDER.map((zone) => {
          const items = grouped[zone];
          if (!items.length) return null;
          return (
            <section key={zone} className={`chat-widget-zone zone-${zone}`}>
              {zone !== 'hero' && items.length > 1 && <h3 className="zone-label">{ZONE_LABEL[zone]}</h3>}
              <div className="chat-widget-list">
                {items.map((w) => (
                  <div key={w.id} className="chat-widget-item" data-type={w.type}>
                    {renderWidget(w)}
                  </div>
                ))}
              </div>
            </section>
          );
        })}
      </div>
    </FeedbackContext.Provider>
  );
}

function countToolSources(activity = [], runs = []) {
  const tools = activity.filter((item) => (
    item.itemType === 'tool' || String(item.event || '').startsWith('tool.')
  ));
  if (tools.length) return tools.length;
  return runs.filter((run) => run.status === 'done' || run.status === 'running').length;
}

function processSummary({ activity = [], status, phase, intentHint, runs = [] }) {
  const sources = countToolSources(activity, runs);
  const running = status === 'running' || ['executing', 'planning', 'resyncing'].includes(phase);
  if (running) {
    return intentHint || '正在分析…';
  }
  if (status === 'error' || phase === 'failed') return '分析中断';
  if (sources > 0) return `已完成分析，查询 ${sources} 个数据源`;
  if (activity.length || runs.length) return '已完成分析';
  return '';
}

const RUN_ITEM_LABELS = {
  intent: '意图', planner: '规划', agent: 'Agent', workflow: '流程',
  tool: '工具', approval: '审批', result: '结果', error: '错误',
  session: '会话', lifecycle: '生命周期', event: '事件',
};

function RunItem({ item }) {
  const itemType = item.itemType || 'event';
  const label = RUN_ITEM_LABELS[itemType] || itemType;
  return (
    <div
      className={`turn-activity-item is-${itemType} is-status-${item.status || 'updated'}`}
      data-phase={item.phase || ''}
      data-item-type={itemType}
      data-status={item.status || 'updated'}
    >
      <i className={item.event.startsWith('run.error') ? 'is-error' : ''} />
      <b className="run-item-type">{label}</b>
      <span>{item.text}</span>
    </div>
  );
}

function ProcessStrip({ activity = [], status, phase, intentHint, runs = [] }) {
  const summary = processSummary({ activity, status, phase, intentHint, runs });
  const visible = activity.slice(-12);
  const running = status === 'running' || ['executing', 'planning', 'resyncing'].includes(phase);
  if (!summary && !visible.length && !runs.length) return null;

  return (
    <details className={`process-strip ${running ? 'is-live' : ''}`} open={running}>
      <summary>
        <span className="process-strip-dot" aria-hidden="true" />
        <span>{summary || '执行过程'}</span>
      </summary>
      <div className="process-strip-body">
        {runs.length > 0 && (
          <div className="agent-bubble-stream" aria-label="Agent 对话流">
            {[...runs].sort((a, b) => (a.order ?? 99) - (b.order ?? 99)).map((run) => {
              const agent = getAgent(run.agentId) || { name: run.name || '投研 Agent', emoji: '◈', color: '#5b8def' };
              const text = run.status === 'done' ? '已完成本轮分析'
                : run.status === 'failed' ? '本轮分析失败'
                  : run.status === 'running' ? '正在分析相关信息…' : '准备开始分析…';
              return (
                <div className={`agent-bubble-row is-${run.status || 'pending'}`} key={run.agentId}>
                  <div className="agent-bubble-avatar" style={{ '--agent-color': agent.color }}>{agent.emoji}</div>
                  <div className="agent-bubble-copy"><strong>{agent.name}</strong><span>{text}</span></div>
                </div>
              );
            })}
          </div>
        )}
        {visible.map((item) => <RunItem item={item} key={item.id} />)}
      </div>
    </details>
  );
}

function ExecutionReplay({ replay }) {
  if (!replay) return null;
  const actions = replay.actions || [];
  const calls = replay.tool_calls || [];
  const approvals = replay.approvals || [];
  const transitions = replay.transitions || [];
  const retries = replay.retries || [];
  const failures = replay.failures || [];
  return (
    <details className={`execution-replay ${failures.length ? 'has-failures' : ''}`}>
      <summary>
        执行轨迹 · {actions.length} 个 action · {transitions.length} 个节点 · {calls.length} 次工具
        {failures.length ? ` · ${failures.length} 个校验问题` : ''}
      </summary>
      <div className="execution-replay-body">
        {actions.map((action, index) => <div key={`action-${index}`}><strong>Action</strong><span>{action.kind}:{action.name}</span></div>)}
        {calls.map((call, index) => <div key={`call-${index}`}><strong>Tool</strong><span>{call.tool} · 参数已摘要</span></div>)}
        {transitions.map((transition, index) => (
          <div key={`transition-${index}`}>
            <strong>Node</strong>
            <span>
              {transition.node} · {transition.event.replace('workflow.node.', '')} · attempt {transition.attempt || 1}
              {transition.toNode ? ` → ${transition.toNode}` : ''}
            </span>
          </div>
        ))}
        {retries.map((retry, index) => <div key={`retry-${index}`}><strong>Retry</strong><span>{retry.node} · attempt {retry.attempt}</span></div>)}
        {approvals.length > 0 && <div><strong>Approval</strong><span>{approvals.length} 个审批事件</span></div>}
        {failures.map((failure, index) => <div className="execution-replay-failure" key={`failure-${index}`}><strong>校验失败</strong><span>{failure}</span></div>)}
      </div>
    </details>
  );
}

function UserMessage({ query }) {
  return (
    <div className="turn-user-message">
      <div className="turn-user-bubble">{query}</div>
    </div>
  );
}

function FollowupChips({ items = [], onFollowup, disabled = false }) {
  if (!items.length || !onFollowup) return null;
  return (
    <div className="turn-followups" aria-label="后续问题">
      {items.map((item) => (
        <button
          key={item.id || item.query}
          type="button"
          className="turn-followup-chip"
          disabled={disabled}
          onClick={() => onFollowup(item.query || item.label)}
        >
          {item.label || item.query}
        </button>
      ))}
    </div>
  );
}

function TurnBlock({ turn, current = false, header, intentHint, runs = [], onResume, onFollowup, followupDisabled = false }) {
  const widgets = turn.widgets || [];
  const hasWidgets = widgets.length > 0;
  const followups = turn.meta?.followups || [];
  const showFollowups = !current || ['completed', 'done', 'idle'].includes(turn.phase) || turn.meta?.finalized;
  return (
    <article className={`conversation-turn ${current ? 'is-current' : 'is-history'}`}>
      <UserMessage query={turn.query} />
      <div className="turn-agent-content">
        {current && header}
        <ProcessStrip
          activity={turn.activity}
          status={turn.status}
          phase={turn.phase}
          intentHint={current ? intentHint : ''}
          runs={current ? runs : turn.runs || []}
        />
        {turn.meta?.resumable && onResume && (
          <button type="button" className="turn-resume-button" onClick={() => onResume(turn.meta.runId)}>
            继续运行
          </button>
        )}
        {turn.error && (
          <div className="canvas-error">
            <strong>运行中断</strong>
            <span>{turn.error.message}</span>
          </div>
        )}
        <ExecutionReplay replay={turn.meta?.executionReplay} />
        {hasWidgets && (
          <WidgetSections
            widgets={widgets}
            runId={turn.meta?.runId || null}
            sessionId={turn.meta?.sessionId || null}
          />
        )}
        {showFollowups && (
          <FollowupChips
            items={followups}
            onFollowup={onFollowup}
            disabled={followupDisabled}
          />
        )}
      </div>
    </article>
  );
}

export default function AgentCanvas({
  turns = [], currentQuery = '', activity = [], runs = [], widgets, status, phase,
  intentHint = '', error, onReset, onRetry, onResume, onFollowup, onInsightOpen,
  insightRefreshKey = 0, header = null, meta = null,
  focusedAgent = null, onClearAgentFocus,
}) {
  const visibleWidgets = focusedAgent
    ? widgets.filter((widget) => widget.agent === focusedAgent || widget.agentId === focusedAgent)
    : widgets;
  const total = visibleWidgets.length;
  const hasConversation = turns.length > 0 || Boolean(currentQuery);
  const canvasRef = useRef(null);
  const canvasInnerRef = useRef(null);
  const stickToBottom = useRef(true);
  const [showJump, setShowJump] = useState(false);

  useEffect(() => {
    const canvas = canvasRef.current;
    const inner = canvasInnerRef.current;
    if (!canvas || !inner) return undefined;

    const scrollToBottom = () => {
      if (stickToBottom.current) canvas.scrollTop = canvas.scrollHeight;
    };
    const frame = window.requestAnimationFrame(scrollToBottom);
    const observer = typeof ResizeObserver === 'undefined'
      ? null
      : new ResizeObserver(scrollToBottom);
    observer?.observe(inner);
    return () => {
      window.cancelAnimationFrame(frame);
      observer?.disconnect();
    };
  }, [turns, currentQuery, activity, widgets, phase, intentHint]);

  if (status === 'idle' && total === 0 && !hasConversation) {
    return (
      <main className="canvas is-chat">
        <div className="canvas-inner is-empty">
          {header}
          <div className="canvas-empty">
            <img src="/lumavest-logo.png" alt="LumaVest" className="canvas-empty-icon" />
            <div className="canvas-empty-kicker">LumaVest · 流明投研</div>
            <h2>本地投研助手</h2>
            <p>查行情、解读信号、分析持仓。数据留在你的电脑上。</p>
            <ul className="canvas-empty-list">
              <li>持仓分析</li>
              <li>解读个股信号</li>
              <li>A股实时行情</li>
            </ul>
          </div>
          <ProactiveBanner
            className="proactive-banner--empty"
            refreshKey={insightRefreshKey}
            onOpen={onInsightOpen}
          />
          <GlobalMarketWidget />
        </div>
      </main>
    );
  }

  return (
    <main
      ref={canvasRef}
      className="canvas is-chat"
      onScroll={(event) => {
        const node = event.currentTarget;
        const nearBottom = node.scrollHeight - node.scrollTop - node.clientHeight < 96;
        stickToBottom.current = nearBottom;
        setShowJump(!nearBottom);
      }}
    >
      <div ref={canvasInnerRef} className="canvas-inner">
        {turns.map((turn) => (
          <TurnBlock
            key={turn.id}
            turn={turn}
            onResume={onResume}
            onFollowup={onFollowup}
            followupDisabled={status === 'running'}
          />
        ))}
        {currentQuery && (
          <TurnBlock
            turn={{
              query: currentQuery,
              widgets: visibleWidgets,
              activity,
              status,
              phase,
              error,
              meta,
              runs,
            }}
            current
            header={(
              <>
                {focusedAgent && (
                  <button type="button" className="agent-back-button" onClick={onClearAgentFocus}>
                    ← 返回主 Agent
                  </button>
                )}
                {header}
              </>
            )}
            intentHint={intentHint}
            runs={focusedAgent ? runs.filter((run) => run.agentId === focusedAgent) : runs}
            onResume={onResume}
            onFollowup={onFollowup}
            followupDisabled={status === 'running'}
          />
        )}
        {error && error.recoverable && (
          <div className="canvas-error canvas-error-actions">
            <button type="button" onClick={onRetry}>重试任务</button>
            <button type="button" onClick={onReset}>新建任务</button>
          </div>
        )}
      </div>
      {showJump && (
        <button
          type="button"
          className="chat-jump-latest"
          aria-label="跳到最新"
          onClick={() => {
            stickToBottom.current = true;
            if (canvasRef.current) canvasRef.current.scrollTop = canvasRef.current.scrollHeight;
            setShowJump(false);
          }}
        >
          ↓
        </button>
      )}
    </main>
  );
}

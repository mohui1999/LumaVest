import React, { useEffect, useState } from 'react';
import { createPortal } from 'react-dom';
import { getAgent } from '../theme/agentTheme.js';
import { useFeedbackContext } from '../FeedbackContext.jsx';
import { visualClassNames } from './gridSpec.js';

const STATE_LABEL = {
  skeleton: '加载中',
  partial: '补数据中',
  ready: '就绪',
  stale: '已过期',
};

const fmtAge = (fetchedAt) => {
  if (!fetchedAt) return '';
  const ms = Date.now() - new Date(fetchedAt).getTime();
  if (!Number.isFinite(ms) || ms < 0) return '';
  const min = Math.floor(ms / 60000);
  if (min < 1) return '刚刚';
  if (min < 60) return `${min} 分钟前`;
  const h = Math.floor(min / 60);
  if (h < 24) return `${h} 小时前`;
  return `${Math.floor(h / 24)} 天前`;
};

function ExpandIcon() {
  return (
    <svg width="14" height="14" viewBox="0 0 16 16" fill="none" aria-hidden="true">
      <path d="M9.5 2.5H13.5V6.5" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" />
      <path d="M6.5 13.5H2.5V9.5" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" />
      <path d="M13.5 2.5L9 7" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
      <path d="M2.5 13.5L7 9" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
    </svg>
  );
}

/**
 * 所有 Widget 的统一外壳：左侧 Agent 色条、身份头、三态指示、新鲜度、溯源、动作。
 * 组件内部只负责画自己的 data，不重复实现这些边框逻辑。
 *
 * expandContent：大段文字/结构化正文传入后，右上角出现展开 icon，
 * 点击打开占软件界面大半的阅读弹层（卡片内只保留摘要预览）。
 */
export default function WidgetFrame({ spec, children, expandContent = null, expandLabel = '展开全文' }) {
  const [showEvidence, setShowEvidence] = useState(false);
  const [expanded, setExpanded] = useState(false);
  const [feedbackState, setFeedbackState] = useState('idle'); // idle | sending | sent | error
  const agent = getAgent(spec.agent);
  const state = spec.state || 'ready';
  const evidence = spec.evidence || [];
  const fresh = spec.freshness || {};
  const { runId, sessionId } = useFeedbackContext();
  const canDisagree = state !== 'skeleton' && (runId || sessionId);
  const canExpand = Boolean(expandContent);

  useEffect(() => {
    if (!expanded) return undefined;
    const onKey = (event) => event.key === 'Escape' && setExpanded(false);
    document.addEventListener('keydown', onKey);
    const prev = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    return () => {
      document.removeEventListener('keydown', onKey);
      document.body.style.overflow = prev;
    };
  }, [expanded]);

  const sendDisagree = async () => {
    if (!canDisagree || feedbackState === 'sending' || feedbackState === 'sent') return;
    setFeedbackState('sending');
    try {
      const response = await fetch('/api/agent/widget-feedback', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          widgetId: spec.id || '',
          widgetType: spec.type || '',
          topicKey: spec.topicKey || '',
          title: spec.title || '',
          runId: runId || undefined,
          sessionId: sessionId || undefined,
          stance: 'disagree',
        }),
      });
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      setFeedbackState('sent');
    } catch {
      setFeedbackState('error');
    }
  };

  const modal = expanded && canExpand && createPortal(
    <div
      className="widget-expand-backdrop"
      role="presentation"
      onMouseDown={(event) => event.target === event.currentTarget && setExpanded(false)}
    >
      <section
        className="widget-expand-modal"
        role="dialog"
        aria-modal="true"
        aria-label={spec.title || expandLabel}
        style={{ '--agent-color': agent.color }}
      >
        <header className="widget-expand-head">
          <div className="widget-expand-titles">
            <span className="widget-expand-avatar" aria-hidden="true">{agent.emoji}</span>
            <div>
              <h3>{spec.title || expandLabel}</h3>
              {spec.subtitle && <p>{spec.subtitle}</p>}
            </div>
          </div>
          <button type="button" className="widget-expand-close" onClick={() => setExpanded(false)} aria-label="关闭">
            ×
          </button>
        </header>
        <div className="widget-expand-body">{expandContent}</div>
      </section>
    </div>,
    document.body,
  );

  return (
    <>
      <article
        className={`wcard state-${state} ${visualClassNames(spec.visual)}${canExpand ? ' is-expandable' : ''}`}
        style={{ '--agent-color': agent.color }}
        aria-busy={state === 'skeleton' || state === 'partial'}
      >
        <header className="wcard-head">
          <span className="wcard-avatar" title={`${agent.name} · ${agent.school}`}>
            {agent.emoji}
          </span>
          <div className="wcard-titles">
            <h4 className="wcard-title">{spec.title}</h4>
            {spec.subtitle && <p className="wcard-sub">{spec.subtitle}</p>}
          </div>
          <div className="wcard-meta">
            {state !== 'ready' && <span className="wcard-state">{STATE_LABEL[state]}</span>}
            {fresh.fetchedAt && <span className="wcard-age">{fmtAge(fresh.fetchedAt)}</span>}
            {evidence.length > 0 && (
              <button
                type="button"
                className="wcard-info"
                onClick={() => setShowEvidence((v) => !v)}
                aria-label="查看数据来源"
                aria-expanded={showEvidence}
              >
                ⓘ {evidence.length}
              </button>
            )}
            {canExpand && (
              <button
                type="button"
                className="wcard-expand"
                onClick={() => setExpanded(true)}
                aria-label={expandLabel}
                title={expandLabel}
              >
                <ExpandIcon />
              </button>
            )}
          </div>
        </header>

        {showEvidence && evidence.length > 0 && (
          <ul className="wcard-evidence">
            {evidence.map((e, i) => (
              <li key={i}>
                <span className="ev-label">{e.label}</span>
                <span className="ev-value">{e.value}</span>
                <span className="ev-src">{e.source}</span>
              </li>
            ))}
          </ul>
        )}

        <div className="wcard-body">{children}</div>

        {spec.accessibility?.summary && <span className="sr-only">{spec.accessibility.summary}</span>}

        {(canDisagree || (spec.actions?.length > 0)) && (
          <footer className="wcard-actions">
            {spec.actions?.map((a) => (
              <button key={a.id} type="button" className="wcard-action">{a.label}</button>
            ))}
            {canDisagree && (
              <button
                type="button"
                className={`wcard-action wcard-disagree${feedbackState === 'sent' ? ' is-sent' : ''}`}
                onClick={sendDisagree}
                disabled={feedbackState === 'sending' || feedbackState === 'sent'}
                title="将反对意见注入当前运行引导，或记入下一轮会话记忆"
              >
                {feedbackState === 'sent' ? '已记录反对' : feedbackState === 'sending' ? '提交中…' : feedbackState === 'error' ? '重试反对' : '反对此结论'}
              </button>
            )}
          </footer>
        )}
      </article>
      {modal}
    </>
  );
}

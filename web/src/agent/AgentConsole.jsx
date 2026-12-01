import React from 'react';
import { getAgent } from './theme/agentTheme.js';

const STATUS_TEXT = {
  pending: '待命',
  running: '思考中',
  done: '已完成',
  failed: '失败',
  skipped: '已跳过',
};

/**
 * 思想流抽屉：展示每个 Agent 的实时状态，让用户看见"它们在干活"。
 */
export default function AgentConsole({ runs, open, onClose, selectedAgent, onSelectAgent }) {
  if (!open) return null;
  const sorted = [...runs].sort((a, b) => (a.order ?? 99) - (b.order ?? 99));

  return (
    <aside className="console">
      <header className="console-head">
        <span className="console-title">思想流</span>
        <span className="console-count">{runs.length} 位 Agent</span>
        <button type="button" className="console-close" onClick={onClose} aria-label="收起">×</button>
      </header>
      <div className="console-body">
        {sorted.length === 0 && <p className="console-empty">还没有 Agent 启动。</p>}
        {sorted.map((r) => {
          const a = getAgent(r.agentId);
          return (
            <button type="button" key={r.agentId} className={`console-row is-${r.status} ${selectedAgent === r.agentId ? 'is-selected' : ''}`} onClick={() => onSelectAgent?.(r.agentId)}>
              <span className="console-dot" style={{ background: a.color }} />
              <span className="console-emoji">{a.emoji}</span>
              <span className="console-name">{a.name}</span>
              <span className="console-lens">{a.lens}</span>
              <span className="console-status">
                {STATUS_TEXT[r.status] || r.status}
                {r.elapsedMs ? ` · ${(r.elapsedMs / 1000).toFixed(1)}s` : ''}
              </span>
            </button>
          );
        })}
      </div>
    </aside>
  );
}

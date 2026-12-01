import React, { useEffect, useMemo, useState } from 'react';
import { AGENT_LIST } from './theme/agentTheme.js';

const DEFAULT_SELECTED = ['value', 'technic', 'risk', 'bull', 'bear', 'evidence'];

export default function AgentPicker({ query, plan, onConfirm, onCancel }) {
  const suggested = useMemo(() => {
    const q = query.toLowerCase();
    if (q.includes('股息') || q.includes('分红')) return ['income', 'value', 'bear', 'evidence'];
    if (q.includes('风险') || q.includes('回撤')) return ['risk', 'macro', 'value', 'evidence'];
    if (q.includes('做t') || q.includes('网格')) return ['technic', 'quant', 'risk', 'evidence'];
    if (q.includes('财报') || q.includes('年报') || q.includes('季报') || q.includes('三大报表')) return ['financial-report', 'value', 'risk', 'evidence'];
    return DEFAULT_SELECTED;
  }, [query]);
  const [selected, setSelected] = useState(suggested);
  useEffect(() => setSelected(suggested), [suggested]);

  const toggle = (id) => setSelected((prev) => (
    prev.includes(id) ? prev.filter((item) => item !== id) : [...prev, id]
  ));

  return (
    <div className="agent-picker" role="dialog" aria-label="选择投研 Agent">
      <div className="agent-picker-head">
        <div><span className="agent-picker-kicker">先选投研视角</span><h2>让哪些分析师参加？</h2></div>
        <button type="button" className="agent-picker-close" onClick={onCancel}>×</button>
      </div>
      <p className="agent-picker-query">“{query}”</p>
      {plan?.action && <div className="agent-picker-plan"><strong>Planner 决策</strong><div><i>→</i><span>{plan.action.name}<small>{plan.reason || plan.action.kind}</small></span></div></div>}
      <div className="agent-picker-grid">
        {AGENT_LIST.filter((agent) => !['host', 'bull', 'bear', 'evidence'].includes(agent.id)).map((agent) => (
          <label key={agent.id} className={`agent-choice ${selected.includes(agent.id) ? 'is-selected' : ''}`} style={{ '--agent-color': agent.color }}>
            <input type="checkbox" checked={selected.includes(agent.id)} onChange={() => toggle(agent.id)} />
            <span className="agent-choice-avatar">{agent.emoji}</span>
            <span className="agent-choice-copy"><strong>{agent.name}</strong><small>{agent.lens}</small></span>
            <span className="agent-choice-check">{selected.includes(agent.id) ? '✓' : ''}</span>
          </label>
        ))}
      </div>
      <div className="agent-picker-foot">
        <span>系统会自动加入多空辩论、查证员和总结分析员</span>
        <button type="button" className="agent-picker-go" disabled={!selected.length} onClick={() => onConfirm(selected)}>开始分析 ↗</button>
      </div>
    </div>
  );
}

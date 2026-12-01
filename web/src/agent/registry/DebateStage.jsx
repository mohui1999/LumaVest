import React from 'react';
import WidgetFrame from './WidgetFrame.jsx';
import { getAgent } from '../theme/agentTheme.js';

/**
 * 辩论舞台：左右双栏，牛熊对照。主持人批注压在底部。
 * 设计要点是"看得见分歧"，而不是给一段和稀泥的结论。
 */
export default function DebateStage({ spec }) {
  const d = spec.data || {};
  const bull = getAgent('bull');
  const bear = getAgent('bear');

  return (
    <WidgetFrame spec={spec}>
      <div className="debate">
        <div className="debate-side is-bull" style={{ '--side-color': bull.color }}>
          <header className="debate-head">
            <span>{bull.emoji} {bull.name}</span>
          </header>
          <ul className="debate-list">
            {(d.bullPoints || []).map((p, i) => (
              <li key={i}>
                {p.text}
                {p.evidence && <span className="debate-ev">{p.evidence}</span>}
              </li>
            ))}
            {(!d.bullPoints || !d.bullPoints.length) && <li className="debate-empty">（本轮无陈述）</li>}
          </ul>
        </div>

        <div className="debate-vs" aria-hidden="true">VS</div>

        <div className="debate-side is-bear" style={{ '--side-color': bear.color }}>
          <header className="debate-head">
            <span>{bear.emoji} {bear.name}</span>
          </header>
          <ul className="debate-list">
            {(d.bearPoints || []).map((p, i) => (
              <li key={i}>
                {p.text}
                {p.evidence && <span className="debate-ev">{p.evidence}</span>}
              </li>
            ))}
            {(!d.bearPoints || !d.bearPoints.length) && <li className="debate-empty">（本轮无陈述）</li>}
          </ul>
        </div>
      </div>

      {d.hostNote && (
        <div className="debate-host">
          <span className="debate-host-tag">🎙 主持人</span>
          {d.hostNote}
        </div>
      )}
    </WidgetFrame>
  );
}

import React, { useState } from 'react';
import WidgetFrame from './WidgetFrame.jsx';
import { AGENT_LIST } from '../theme/agentTheme.js';

const STANCE_ANGLE = { buy: -80, add: -40, hold: 0, trim: 40, sell: 80 };

/**
 * 共识仪表：半环指针 + 12 个 Agent 圆点，一眼看出"谁在反对"。
 * 悬停圆点弹出该 Agent 的一句话理由。
 */
export default function ConsensusGauge({ spec }) {
  const d = spec.data || {};
  const [hover, setHover] = useState(null);
  const score = Math.max(0, Math.min(100, Number(d.finalScore) || 0));
  const agents = (d.agents || []).length ? d.agents : AGENT_LIST.map((a) => ({ id: a.id, name: a.name, color: a.color, stance: 'hold' }));

  const cx = 150;
  const cy = 140;
  const r = 100;
  const toXY = (angleDeg) => {
    const rad = (angleDeg * Math.PI) / 180;
    return [cx + r * Math.sin(rad), cy - r * Math.cos(rad)];
  };
  const needleAngle = -80 + (score / 100) * 160;
  const [nx, ny] = toXY(needleAngle);

  const hist = d.histogram || {};
  const buckets = [
    { key: 'buy', label: '买', color: '#F0544C', n: hist.buy || 0 },
    { key: 'add', label: '加', color: '#E8705F', n: hist.add || 0 },
    { key: 'hold', label: '持', color: '#8A93A6', n: hist.hold || 0 },
    { key: 'trim', label: '减', color: '#4CAF82', n: hist.trim || 0 },
    { key: 'sell', label: '卖', color: '#2E9E6B', n: hist.sell || 0 },
  ];

  return (
    <WidgetFrame spec={spec}>
      <div className="gauge">
        <svg viewBox="0 0 300 175" className="gauge-svg" role="img" aria-label={`共识分 ${score}`}>
          <path d={`M ${cx - r * Math.sin(1.396)} ${cy - r * Math.cos(1.396)} A ${r} ${r} 0 0 1 ${cx + r * Math.sin(1.396)} ${cy - r * Math.cos(1.396)}`}
            fill="none" stroke="rgba(140,130,170,0.16)" strokeWidth="14" strokeLinecap="round" />
          <path d={`M ${cx - r * Math.sin(1.396)} ${cy - r * Math.cos(1.396)} A ${r} ${r} 0 0 1 ${cx + r * Math.sin(1.396)} ${cy - r * Math.cos(1.396)}`}
            fill="none" stroke="var(--agent-color)" strokeWidth="14" strokeLinecap="round"
            strokeDasharray={`${(score / 100) * 349} 999`} />
          {agents.slice(0, 12).map((a, i) => {
            const ang = -80 + (i / 11) * 160;
            const [x, y] = toXY(ang);
            return (
              <circle
                key={a.id}
                cx={x} cy={y} r={hover === a.id ? 9 : 6.5}
                fill={a.color}
                stroke="rgba(255,255,255,0.6)" strokeWidth="1.5"
                onMouseEnter={() => setHover(a.id)}
                onMouseLeave={() => setHover(null)}
                style={{ cursor: 'pointer' }}
              />
            );
          })}
          <line x1={cx} y1={cy} x2={nx} y2={ny} stroke="var(--agent-color)" strokeWidth="3" strokeLinecap="round" />
          <circle cx={cx} cy={cy} r="6" fill="var(--agent-color)" />
          <text x={cx} y={cy - 24} textAnchor="middle" className="gauge-score">{score}</text>
        </svg>

        <div className="gauge-hist">
          {buckets.map((b) => (
            <div key={b.key} className="gauge-bucket">
              <span className="gb-n" style={{ color: b.color }}>{b.n}</span>
              <span className="gb-l">{b.label}</span>
            </div>
          ))}
        </div>

        {hover && (
          <div className="gauge-tip">
            <strong style={{ color: (agents.find((a) => a.id === hover) || {}).color }}>
              {(agents.find((a) => a.id === hover) || {}).name}
            </strong>
            <span>{(agents.find((a) => a.id === hover) || {}).reason || '—'}</span>
          </div>
        )}
      </div>
    </WidgetFrame>
  );
}

export { STANCE_ANGLE };

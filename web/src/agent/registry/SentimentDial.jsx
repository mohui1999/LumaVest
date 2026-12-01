import React from 'react';
import WidgetFrame from './WidgetFrame.jsx';

/**
 * 情绪盘：0 = 极度恐慌，100 = 极度贪婪。
 * 逆向观察者的主武器，用于判断市场是否走到极值。
 */
export default function SentimentDial({ spec }) {
  const d = spec.data || {};
  const score = Math.max(0, Math.min(100, Number(d.score) || 50));
  const angle = -90 + (score / 100) * 180;
  const rad = (angle * Math.PI) / 180;
  const cx = 100;
  const cy = 96;
  const r = 74;
  const nx = cx + r * Math.cos(rad);
  const ny = cy + r * Math.sin(rad);

  const zone = score < 25 ? { t: '极度恐慌', c: '#2E9E6B' } : score < 45 ? { t: '偏冷', c: '#4CAF82' }
    : score <= 55 ? { t: '中性', c: '#8A93A6' } : score <= 75 ? { t: '偏热', c: '#E8B33B' } : { t: '极度贪婪', c: '#F0544C' };

  return (
    <WidgetFrame spec={spec}>
      <div className="dial">
        <svg viewBox="0 0 200 120" className="dial-svg" role="img" aria-label={`情绪值 ${score}，${zone.t}`}>
          <path d={`M ${cx - r} ${cy} A ${r} ${r} 0 0 1 ${cx - r * Math.cos(Math.PI / 3)} ${cy - r * Math.sin(Math.PI / 3)}`}
            fill="none" stroke="#2E9E6B" strokeWidth="10" strokeLinecap="round" opacity="0.5" />
          <path d={`M ${cx - r * Math.cos(Math.PI / 3)} ${cy - r * Math.sin(Math.PI / 3)} A ${r} ${r} 0 0 1 ${cx + r * Math.cos(Math.PI / 3)} ${cy - r * Math.sin(Math.PI / 3)}`}
            fill="none" stroke="#8A93A6" strokeWidth="10" opacity="0.4" />
          <path d={`M ${cx + r * Math.cos(Math.PI / 3)} ${cy - r * Math.sin(Math.PI / 3)} A ${r} ${r} 0 0 1 ${cx + r} ${cy}`}
            fill="none" stroke="#F0544C" strokeWidth="10" strokeLinecap="round" opacity="0.5" />
          <line x1={cx} y1={cy} x2={nx} y2={ny} stroke={zone.c} strokeWidth="3.5" strokeLinecap="round" />
          <circle cx={cx} cy={cy} r="5" fill={zone.c} />
          <text x={cx} y={cy - 26} textAnchor="middle" className="dial-score">{score}</text>
        </svg>
        <div className="dial-zone" style={{ color: zone.c }}>{zone.t}</div>
        {d.note && <p className="dial-note">{d.note}</p>}
      </div>
    </WidgetFrame>
  );
}

import React from 'react';
import WidgetFrame from './WidgetFrame.jsx';
import { getVerdict, divergenceTier } from '../theme/agentTheme.js';

/**
 * 决策卡：一轮分析恰好产出 1 个，落在 hero 区。
 * upsidePct / targetPrice 等一律原样引用后端返回值，前端不做推算。
 */
export default function VerdictCard({ spec }) {
  const d = spec.data || {};
  const v = getVerdict(d.verdict);
  const div = divergenceTier(d.divergenceScore);
  const conf = Math.max(0, Math.min(100, Number(d.confidence) || 0));
  const tally = d.tally || { bull: 0, bear: 0, neutral: 0 };
  const tallyTotal = (tally.bull || 0) + (tally.bear || 0) + (tally.neutral || 0) || 1;
  const hasAxis = [d.currentPrice, d.targetPrice, d.stopLoss].every((n) => Number.isFinite(Number(n)));

  const R = 30;
  const C = 2 * Math.PI * R;

  return (
    <WidgetFrame spec={spec}>
      <div className="verdict">
        <div className="verdict-main">
          <div className="verdict-action" style={{ color: v.color }}>
            {v.label}
          </div>
          <div className="verdict-desc">{v.desc}</div>
          {d.symbol && <div className="verdict-sym">{d.symbol}{d.name ? ` · ${d.name}` : ''}</div>}
        </div>

        <div className="verdict-conf">
          <svg viewBox="0 0 80 80" className="conf-ring" role="img" aria-label={`置信度 ${conf}%`}>
            <circle cx="40" cy="40" r={R} fill="none" stroke="rgba(140,130,170,0.18)" strokeWidth="7" />
            <circle
              cx="40" cy="40" r={R} fill="none" stroke={v.color} strokeWidth="7" strokeLinecap="round"
              strokeDasharray={C} strokeDashoffset={C * (1 - conf / 100)}
              transform="rotate(-90 40 40)"
            />
            <text x="40" y="44" textAnchor="middle" className="conf-num">{conf}%</text>
          </svg>
          <span className="conf-cap">置信度</span>
        </div>
      </div>

      {hasAxis && (
        <div className="verdict-axis">
          <div className="axis-track">
            <span className="axis-pt axis-stop" style={{ left: '0%' }}>
              <em>止损</em>{d.stopLoss}
            </span>
            <span className="axis-pt axis-now" style={{ left: '48%' }}>
              <em>现价</em>{d.currentPrice}
            </span>
            <span className="axis-pt axis-target" style={{ left: '100%' }}>
              <em>目标</em>{d.targetPrice}
            </span>
          </div>
          {Number.isFinite(Number(d.upsidePct)) && (
            <div className="axis-up">空间 {d.upsidePct > 0 ? '+' : ''}{d.upsidePct}%</div>
          )}
        </div>
      )}

      <div className="verdict-tally" title={`看多 ${tally.bull} / 看空 ${tally.bear} / 中性 ${tally.neutral}`}>
        <span className="tl tl-bull" style={{ width: `${(tally.bull / tallyTotal) * 100}%` }} />
        <span className="tl tl-neu" style={{ width: `${(tally.neutral / tallyTotal) * 100}%` }} />
        <span className="tl tl-bear" style={{ width: `${(tally.bear / tallyTotal) * 100}%` }} />
      </div>
      <div className="verdict-legend">
        <span>🐂 多 {tally.bull}</span>
        <span>⚪ 中 {tally.neutral}</span>
        <span>🐻 空 {tally.bear}</span>
        <span className="verdict-div" style={{ color: div.color }}>
          {div.emoji} 分歧度 {d.divergenceScore} · {div.label}
        </span>
      </div>

      {d.veto && (
        <div className="verdict-veto">⚠️ 风控官否决：{d.veto}</div>
      )}
    </WidgetFrame>
  );
}

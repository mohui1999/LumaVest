import React from 'react';
import WidgetFrame from './WidgetFrame.jsx';
import { getVerdict } from '../theme/agentTheme.js';

/**
 * 操作清单：收口组件，必产。
 * 只展示建议，不提供任何一键下单入口 —— 本地助手不做自动交易。
 */
export default function ActionPlan({ spec }) {
  const d = spec.data || {};
  const rows = d.rows || [];

  return (
    <WidgetFrame spec={spec}>
      {rows.length === 0 ? (
        <p className="plan-empty">本轮无操作建议。</p>
      ) : (
        <ol className="plan">
          {rows.map((r, i) => {
            const v = getVerdict(r.action);
            return (
              <li key={r.id || i} className="plan-row">
                <span className="plan-seq">{i + 1}</span>
                <span className="plan-act" style={{ color: v.color, borderColor: v.color }}>{v.label}</span>
                <div className="plan-detail">
                  <div className="plan-line1">
                    <strong>{r.symbol}</strong>
                    {r.name && <span className="plan-name">{r.name}</span>}
                    {Number.isFinite(Number(r.price)) && <span className="plan-price">@{r.price}</span>}
                    {Number.isFinite(Number(r.qty)) && <span className="plan-qty">× {r.qty}</span>}
                  </div>
                  {r.reason && <div className="plan-reason">{r.reason}</div>}
                  {(r.stopLoss || r.takeProfit) && (
                    <div className="plan-risk">
                      {Number.isFinite(Number(r.stopLoss)) && <span>止损 {r.stopLoss}</span>}
                      {Number.isFinite(Number(r.takeProfit)) && <span>止盈 {r.takeProfit}</span>}
                    </div>
                  )}
                </div>
              </li>
            );
          })}
        </ol>
      )}
      <p className="plan-disclaimer">以上为投研建议，非投资指令。LumaVest 不会代为下单。</p>
    </WidgetFrame>
  );
}

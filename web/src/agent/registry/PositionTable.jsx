import React from 'react';
import WidgetFrame from './WidgetFrame.jsx';
import { pnlColor } from '../theme/agentTheme.js';

/**
 * 持仓透视表。所有盈亏 / 均价 / 市值字段原样引用后端返回值，前端不重算。
 * 涨红跌绿。
 */
export default function PositionTable({ spec }) {
  const d = spec.data || {};
  const rows = d.rows || [];

  return (
    <WidgetFrame spec={spec}>
      <div className="ptable-wrap">
        <table className="ptable">
          <thead>
            <tr>
              <th>标的</th>
              {d.showBroker !== false && <th>券商</th>}
              <th className="num">数量</th>
              <th className="num">均价</th>
              <th className="num">现价</th>
              <th className="num">市值</th>
              <th className="num">盈亏</th>
              <th className="num">占比</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r, i) => (
              <tr key={r.symbol + (r.brokerName || '') + i}>
                <td>
                  <strong>{r.symbol}</strong>
                  {r.name && <span className="ptable-name">{r.name}</span>}
                </td>
                {d.showBroker !== false && <td className="muted">{r.brokerName || '—'}</td>}
                <td className="num">{r.qty}</td>
                <td className="num">{r.avgCost}</td>
                <td className="num">{r.currentPrice}</td>
                <td className="num">{r.marketValue}</td>
                <td className="num" style={{ color: pnlColor(r.pnl) }}>
                  {r.pnl}
                  {r.pnlPct !== undefined && <span className="ptable-pct">({r.pnlPct})</span>}
                </td>
                <td className="num">
                  {Number.isFinite(Number(r.weightPct)) && (
                    <span className="wbar">
                      <span className="wbar-fill" style={{ width: `${Math.min(100, Number(r.weightPct))}%` }} />
                      <span className="wbar-txt">{r.weightPct}%</span>
                    </span>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        {rows.length === 0 && <p className="ptable-empty">暂无持仓数据。</p>}
      </div>
    </WidgetFrame>
  );
}

import React from 'react';
import WidgetFrame from './WidgetFrame.jsx';

export default function MarketOverview({ spec }) {
  const rows = spec.data?.rows || [];
  return (
    <WidgetFrame spec={spec}>
      <div className="market-overview-grid">
        {rows.map((row) => (
          <div className="market-overview-item" key={row.symbol}>
            <span className="market-overview-symbol">{row.name || row.symbol}</span>
            <strong>{row.price ?? '—'}</strong>
            <span className={Number(row.changePct) >= 0 ? 'market-up' : 'market-down'}>
              {row.changePct == null ? '—' : `${Number(row.changePct) >= 0 ? '+' : ''}${row.changePct}%`}
            </span>
          </div>
        ))}
      </div>
      {spec.data?.note && <p className="market-overview-note">{spec.data.note}</p>}
    </WidgetFrame>
  );
}

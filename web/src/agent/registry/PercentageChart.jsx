import React from 'react';
import WidgetFrame from './WidgetFrame.jsx';

export default function PercentageChart({ spec }) {
  const items = Array.isArray(spec.data?.items) ? spec.data.items : [];
  const max = Number(spec.data?.max) || Math.max(...items.map((item) => Number(item.value) || 0), 1);
  const unit = spec.data?.unit || '%';
  return <WidgetFrame spec={spec}><div className="percentage-chart">{items.length ? items.map((item, index) => {
    const value = Number(item.value) || 0;
    return <div className="percentage-row" key={`${item.label}-${index}`}><div className="percentage-label"><span>{item.label}</span><strong>{value}{unit}</strong></div><div className="percentage-track"><i style={{ width: `${Math.max(0, Math.min(100, value / max * 100))}%` }} /></div></div>;
  }) : <p className="trend-empty">暂无统计数据。</p>}</div></WidgetFrame>;
}

import React from 'react';
import WidgetFrame from './WidgetFrame.jsx';

export default function MetricTile({ spec }) {
  const metrics = spec.data?.metrics || [];
  return <WidgetFrame spec={spec}><div className="metric-tiles">
    {metrics.map((m) => <div className="metric-tile" key={m.label}>
      <span>{m.label}</span><strong>{m.value ?? '—'}</strong>
      {m.delta != null && <small className={Number(m.delta) >= 0 ? 'metric-up' : 'metric-down'}>{m.delta}</small>}
    </div>)}
  </div></WidgetFrame>;
}

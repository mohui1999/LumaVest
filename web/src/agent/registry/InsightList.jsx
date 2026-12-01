import React from 'react';
import WidgetFrame from './WidgetFrame.jsx';

export default function InsightList({ spec }) {
  const items = spec.data?.items || [];
  return <WidgetFrame spec={spec}><ul className="insight-list">
    {items.map((item, i) => <li key={item.id || i} className={`insight-${item.tone || 'neutral'}`}>
      <span className="insight-mark">{item.icon || '•'}</span><div><strong>{item.title || item.label}</strong><p>{item.text || item.value}</p></div>
    </li>)}
  </ul></WidgetFrame>;
}

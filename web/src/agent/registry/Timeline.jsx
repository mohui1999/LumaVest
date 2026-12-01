import React from 'react';
import WidgetFrame from './WidgetFrame.jsx';

export default function Timeline({ spec }) {
  return <WidgetFrame spec={spec}><ol className="insight-timeline">
    {(spec.data?.items || []).map((item, i) => <li key={item.id || i}><span className="timeline-dot" /><div><small>{item.time || item.date || ''}</small><strong>{item.title}</strong><p>{item.text || item.value || ''}</p></div></li>)}
  </ol></WidgetFrame>;
}

import React from 'react';
import WidgetFrame from './WidgetFrame.jsx';

const fmtTime = (t) => {
  if (!t) return '';
  const d = new Date(t);
  if (Number.isNaN(d.getTime())) return '';
  return d.toLocaleString('zh-CN', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' });
};

/**
 * 论据链 / 溯源。每个数字都能追到出处和时间戳。
 * 同时也是 schema 校验失败时的降级出口。
 */
export default function EvidenceList({ spec }) {
  const d = spec.data || {};
  const items = d.items || spec.evidence || [];

  return (
    <WidgetFrame spec={spec}>
      {items.length === 0 ? (
        <p className="ev-empty">暂无可溯源数据。</p>
      ) : (
        <ul className="evlist">
          {items.map((e, i) => (
            <li key={i}>
              <span className="evlist-label">{e.label}</span>
              <span className="evlist-value">{e.value}</span>
              <span className="evlist-src">{e.source}</span>
              {e.fetchedAt && <span className="evlist-time">{fmtTime(e.fetchedAt)}</span>}
            </li>
          ))}
        </ul>
      )}
    </WidgetFrame>
  );
}

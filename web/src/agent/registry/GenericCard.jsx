import React from 'react';
import WidgetFrame from './WidgetFrame.jsx';

const isPlain = (v) => v === null || ['string', 'number', 'boolean'].includes(typeof v);

/**
 * 兜底卡：未注册的类型、或 schema 校验失败时降级到这里，
 * 把 data 摊平成键值对展示，保证用户永远看得到内容而不是白屏。
 */
export default function GenericCard({ spec }) {
  const d = spec.data || {};
  const entries = Object.entries(d).filter(([, v]) => isPlain(v) || (Array.isArray(v) && v.every(isPlain)));

  return (
    <WidgetFrame spec={spec}>
      {entries.length === 0 ? (
        <p className="gen-empty">该组件暂无可展示的结构化数据。</p>
      ) : (
        <dl className="gen">
          {entries.map(([k, v]) => (
            <div key={k} className="gen-row">
              <dt>{k}</dt>
              <dd>{Array.isArray(v) ? v.join('、') : String(v)}</dd>
            </div>
          ))}
        </dl>
      )}
    </WidgetFrame>
  );
}

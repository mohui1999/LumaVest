import React from 'react';
import WidgetFrame from './WidgetFrame.jsx';
import MarkdownBody from './markdownBody.jsx';

/**
 * 长文概要：卡片内只保留预览，右上角展开 icon 打开大阅读层。
 */
export default function MarkdownDetail({ spec }) {
  const text = String(spec.data?.markdown || spec.data?.text || '').trim();
  const limit = Number(spec.data?.previewLimit) || 240;
  const preview = text.length > limit ? `${text.slice(0, limit)}…` : text;

  return (
    <WidgetFrame
      spec={spec}
      expandLabel="展开全文"
      expandContent={<div className="markdown-summary"><MarkdownBody text={text} /></div>}
    >
      <div className="markdown-summary markdown-detail-preview">
        <MarkdownBody text={preview} />
      </div>
    </WidgetFrame>
  );
}

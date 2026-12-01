import React from 'react';
import WidgetFrame from './WidgetFrame.jsx';
import MarkdownBody from './markdownBody.jsx';

const DEFAULT_LIMIT = 240;

/**
 * 短概要直接内联；一旦超限，降级为「预览 + 右上角展开」与 MarkdownDetail 同交互。
 */
export default function MarkdownSummary({ spec }) {
  const text = String(spec.data?.markdown || spec.data?.text || '').trim();
  const limit = Number(spec.data?.previewLimit) || DEFAULT_LIMIT;
  const tooLong = text.length > limit;
  const preview = tooLong ? `${text.slice(0, limit)}…` : (text || '暂无概要。');

  return (
    <WidgetFrame
      spec={spec}
      expandLabel="展开全文"
      expandContent={tooLong ? <div className="markdown-summary"><MarkdownBody text={text} /></div> : null}
    >
      <div className="markdown-summary">
        <MarkdownBody text={preview} />
      </div>
    </WidgetFrame>
  );
}

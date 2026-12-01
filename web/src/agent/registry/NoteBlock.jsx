import React from 'react';
import WidgetFrame from './WidgetFrame.jsx';

const LIMIT = 200;

/**
 * 纯文本块。卡片内硬限预览；超出时右上角展开阅读层，避免 Agent 灌水把画布变回聊天窗口。
 */
export default function NoteBlock({ spec }) {
  const d = spec.data || {};
  const text = String(d.text || '');
  const tooLong = text.length > LIMIT;
  const shown = tooLong ? `${text.slice(0, LIMIT)}…` : text;

  return (
    <WidgetFrame
      spec={spec}
      expandLabel="展开全文"
      expandContent={tooLong ? <p className="note note-full">{text}</p> : null}
    >
      <p className="note">{shown}</p>
    </WidgetFrame>
  );
}

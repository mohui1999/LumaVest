import React from 'react';

const renderInline = (value) => value.split(/(\*\*.+?\*\*)/g).map((part, index) => (
  part.startsWith('**') && part.endsWith('**')
    ? <strong key={index}>{part.slice(2, -2)}</strong>
    : <React.Fragment key={index}>{part}</React.Fragment>
));

/** Lightweight markdown-ish renderer shared by summary / detail / expand modal. */
export default function MarkdownBody({ text }) {
  const lines = String(text || '暂无概要。').split(/\r?\n/).filter(Boolean);
  const renderLine = (line, index) => {
    if (/^#{1,3}\s/.test(line)) return <h5 key={index}>{renderInline(line.replace(/^#{1,3}\s/, ''))}</h5>;
    if (/^[-*]\s/.test(line)) return <li key={index}>{renderInline(line.replace(/^[-*]\s/, ''))}</li>;
    return <p key={index}>{renderInline(line)}</p>;
  };
  return lines.some((line) => /^[-*]\s/.test(line))
    ? <ul>{lines.map(renderLine)}</ul>
    : <>{lines.map(renderLine)}</>;
}

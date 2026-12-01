import React from 'react';
import WidgetFrame from './WidgetFrame.jsx';

export default function WebSearchResults({ spec }) {
  const data = spec.data || {};
  const results = Array.isArray(data.results) ? data.results : [];
  return (
    <WidgetFrame spec={spec}>
      <div className="web-search-results">
        {results.length === 0 ? <p className="gen-empty">没有找到公开搜索结果。</p> : results.map((item, index) => (
          <article key={`${item.url || item.title || 'result'}-${index}`} className="web-search-result">
            <a href={item.url} target="_blank" rel="noreferrer">{item.title || item.url}</a>
            {item.snippet && <p>{item.snippet}</p>}
          </article>
        ))}
      </div>
    </WidgetFrame>
  );
}

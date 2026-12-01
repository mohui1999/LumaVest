import React, { useEffect, useState } from 'react';

/**
 * 「AI 盯」主动条：最多 1 条本地洞察；无数据 / 无 provenance 时不渲染。
 */
export default function ProactiveBanner({
  onOpen,
  className = '',
  refreshKey = 0,
  pollMs = 5 * 60 * 1000,
}) {
  const [insight, setInsight] = useState(null);

  useEffect(() => {
    const controller = new AbortController();
    const load = async () => {
      try {
        const response = await fetch('/api/agent/insights/today', {
          cache: 'no-store',
          signal: controller.signal,
        });
        if (!response.ok) {
          setInsight(null);
          return;
        }
        const payload = await response.json();
        const next = payload?.insight;
        if (
          next
          && next.title
          && next.deepLinkQuery
          && next.source
          && next.fetchedAt
        ) {
          setInsight(next);
        } else {
          setInsight(null);
        }
      } catch (error) {
        if (error?.name !== 'AbortError') setInsight(null);
      }
    };
    load();
    const timer = pollMs > 0 ? window.setInterval(load, pollMs) : null;
    return () => {
      controller.abort();
      if (timer) window.clearInterval(timer);
    };
  }, [refreshKey, pollMs]);

  if (!insight) return null;

  return (
    <button
      type="button"
      className={`proactive-banner ${className}`.trim()}
      onClick={() => onOpen?.(insight)}
    >
      <span className="proactive-banner-kicker">AI 盯 · 与你相关</span>
      <strong className="proactive-banner-title">{insight.title}</strong>
      <span className="proactive-banner-reason">{insight.reason}</span>
      <span className="proactive-banner-meta">
        {insight.source}
        {insight.fetchedAt ? ` · ${formatFetchedAt(insight.fetchedAt)}` : ''}
      </span>
    </button>
  );
}

function formatFetchedAt(value) {
  try {
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return value;
    return date.toLocaleString('zh-CN', {
      month: 'numeric',
      day: 'numeric',
      hour: '2-digit',
      minute: '2-digit',
    });
  } catch {
    return value;
  }
}

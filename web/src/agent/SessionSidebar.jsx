import React, { useCallback, useEffect, useState } from 'react';
import { Icon } from '../llm/icons';

const relativeTime = (value) => {
  if (!value) return '';
  const date = new Date(`${value.replace(' ', 'T')}Z`);
  const mins = Math.max(0, Math.round((Date.now() - date.getTime()) / 60000));
  if (mins < 1) return '刚刚';
  if (mins < 60) return `${mins} 分钟前`;
  if (mins < 1440) return `${Math.round(mins / 60)} 小时前`;
  return `${Math.round(mins / 1440)} 天前`;
};

const taskStatus = (item) => {
  if (item.progress_label) {
    if (item.running && item.progress_pct != null && item.progress_pct < 100) {
      return `${item.progress_label} ${item.progress_pct}%`;
    }
    return item.progress_label;
  }
  if (item.running) return '分析中…';
  const labels = {
    done: '已完成', completed: '已完成', failed: '失败', cancelled: '已取消',
    interrupted: '已中断', running: '执行中', awaiting_user: '等待补充',
    awaiting_confirmation: '等待确认',
  };
  return labels[item.latest_run_status] || relativeTime(item.updated_at);
};

const isLiveTask = (item) => Boolean(
  item.running
  || ['running', 'awaiting_user', 'awaiting_confirmation', 'awaiting_execution', 'resume_blocked'].includes(item.latest_run_status),
);

export default function SessionSidebar({ open, onToggle, activeSessionId, onNew, onSelect, onRename, onArchive, refreshKey = 0 }) {
  const [sessions, setSessions] = useState([]);
  const [loading, setLoading] = useState(false);
  const [search, setSearch] = useState('');
  const load = useCallback(async () => {
    setLoading(true);
    try {
      const response = await fetch(`/api/agent/sessions?limit=40&q=${encodeURIComponent(search)}`);
      if (response.ok) setSessions((await response.json()).sessions || []);
    } finally { setLoading(false); }
  }, [search]);
  useEffect(() => { load(); }, [load, refreshKey]);
  useEffect(() => {
    const refresh = () => load();
    window.addEventListener('agent-session-changed', refresh);
    const timer = window.setInterval(load, 8000);
    return () => {
      window.removeEventListener('agent-session-changed', refresh);
      window.clearInterval(timer);
    };
  }, [load]);

  return (
    <aside className={`session-sidebar ${open ? 'is-open' : 'is-collapsed'}`} aria-label="投研任务列表">
      <div className="session-sidebar-head">
        {open && <div><div className="session-kicker">LUMAVEST AGENT</div><h2>投研任务</h2></div>}
        <button type="button" className="session-toggle" onClick={onToggle} aria-label={open ? '收起任务栏' : '展开任务栏'}>
          <Icon name={open ? 'chevron-left' : 'chevron-right'} size={17} />
        </button>
      </div>
      {open && <>
        <button type="button" className="session-new" onClick={onNew}><Icon name="plus" size={17} />新建分析任务</button>
        <label className="session-search"><Icon name="search" size={15} /><input value={search} onChange={(event) => setSearch(event.target.value)} placeholder="搜索任务" aria-label="搜索任务" /></label>
        <div className="session-section-title">最近任务 <span>{sessions.length}</span></div>
        <div className="session-list">
          {loading && sessions.length === 0 && <div className="session-empty">加载任务中…</div>}
          {!loading && sessions.length === 0 && <div className="session-empty">还没有任务<br /><small>输入一个问题开始投研</small></div>}
          {sessions.map((item) => (
            <button type="button" key={item.id} className={`session-item ${item.id === activeSessionId ? 'is-active' : ''} ${isLiveTask(item) ? 'is-live' : ''}`} onClick={() => onSelect(item)}>
              <span className={`session-status ${isLiveTask(item) ? 'is-running' : item.status === 'closed' ? 'is-closed' : ''} ${item.latest_run_status === 'awaiting_user' || item.latest_run_status === 'awaiting_confirmation' ? 'is-waiting' : ''}`} />
              <span className="session-item-copy">
                <strong>{item.title || '未命名投研任务'}</strong>
                <small>{taskStatus(item)}</small>
                {isLiveTask(item) && item.progress_pct != null && item.progress_pct < 100 && (
                  <span className="session-progress" aria-hidden="true">
                    <span className="session-progress-bar" style={{ width: `${Math.max(8, Math.min(100, item.progress_pct))}%` }} />
                  </span>
                )}
              </span>
              <span className="session-count">{item.message_count || item.run_count || 0}</span>
              <span className="session-rename" role="button" tabIndex={0} aria-label="重命名任务" onClick={(event) => { event.stopPropagation(); onRename?.(item); }} onKeyDown={(event) => { if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); event.stopPropagation(); onRename?.(item); } }}>改名</span>
              {!isLiveTask(item) && <span className="session-archive" role="button" tabIndex={0} aria-label="归档任务" onClick={(event) => { event.stopPropagation(); onArchive?.(item); }} onKeyDown={(event) => { if (event.key === 'Enter') { event.stopPropagation(); onArchive?.(item); } }}><Icon name="close" size={13} /></span>}
            </button>
          ))}
        </div>
        <div className="session-sidebar-foot"><Icon name="brain" size={15} /><span>会话记忆与全局记忆<br /><small>在主工作区管理</small></span></div>
      </>}
    </aside>
  );
}

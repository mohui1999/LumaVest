import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { Icon } from './icons';

const STATUS_LABEL = {
  running: '运行中',
  done: '已完成',
  completed: '已完成',
  failed: '失败',
  aborted: '已中止',
  cancelled: '已取消',
  timeout: '超时',
  awaiting_confirmation: '待确认',
  paused: '已暂停',
};

const EVENT_LABEL = {
  'run.start': '开始运行',
  'run.end': '结束运行',
  'run.error': '运行错误',
  'run.verdict': '形成结论',
  'agent.spawn': '拉起分析师',
  'agent.status': '分析师状态',
  'planner.action': '规划动作',
  'tool.call': '调用工具',
  'tool.result': '工具结果',
  'approval.request': '请求确认',
  'approval.granted': '确认通过',
  'approval.rejected': '确认拒绝',
  'workflow.node.started': '进入节点',
  'workflow.node.finished': '离开节点',
  'workflow.node.failed': '节点失败',
  'debate.round': '辩论轮次',
  'risk.verdict': '风险裁决',
  'checkpoint.saved': '检查点',
};

function formatTime(value) {
  if (!value) return '—';
  const raw = String(value).includes('T') ? String(value) : String(value).replace(' ', 'T');
  const date = new Date(raw.endsWith('Z') || /[+-]\d{2}:?\d{2}$/.test(raw) ? raw : `${raw}Z`);
  if (Number.isNaN(date.getTime())) return String(value);
  return date.toLocaleString('zh-CN', {
    month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', second: '2-digit',
  });
}

function statusClass(status) {
  const value = String(status || '').toLowerCase();
  if (['done', 'completed', 'ok'].includes(value)) return 'ok';
  if (['failed', 'error', 'aborted', 'cancelled', 'timeout'].includes(value)) return 'err';
  if (['awaiting_confirmation', 'paused', 'running'].includes(value)) return 'warn';
  return '';
}

async function api(path) {
  const response = await fetch(path, { cache: 'no-store' });
  const body = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(body.detail || `请求失败 (${response.status})`);
  return body;
}

function SpanTree({ nodes, depth = 0 }) {
  if (!nodes?.length) return null;
  return (
    <ul className={`diag-span-tree ${depth === 0 ? 'is-root' : ''}`}>
      {nodes.map((node) => (
        <li key={node.spanId || `${node.kind}-${node.name}-${depth}`}>
          <div className="diag-span-row">
            <span className={`diag-span-kind ${node.status === 'error' ? 'err' : ''}`}>
              {node.kind || 'span'}
            </span>
            <span className="diag-span-name">{node.name || '—'}</span>
            <span className="diag-span-meta">
              {STATUS_LABEL[node.status] || node.status || 'ok'}
              {node.durationMs != null ? ` · ${node.durationMs} ms` : ''}
            </span>
          </div>
          <SpanTree nodes={node.children} depth={depth + 1} />
        </li>
      ))}
    </ul>
  );
}

function RunDetail({ detail, loading, error }) {
  if (loading) return <div className="set-empty">正在加载运行轨迹…</div>;
  if (error) return <div className="set-empty">{error}</div>;
  if (!detail) return <div className="set-empty">选择左侧一次运行，查看流程与轨迹。</div>;

  const replay = detail.executionReplay || {};
  const timeline = detail.timeline || [];
  const transitions = replay.transitions || [];
  const toolCalls = replay.tool_calls || replay.toolCalls || [];
  const actions = replay.actions || [];
  const failures = [
    ...(replay.failures || []),
    ...(detail.traceFailures || []),
  ];

  return (
    <div className="diag-detail">
      <div className="diag-detail-head">
        <div>
          <div className="diag-detail-title">{detail.query || '（无提问文本）'}</div>
          <div className="diag-detail-meta">
            <code>{detail.runId}</code>
            {detail.sessionId ? <> · 会话 <code>{detail.sessionId}</code></> : null}
            {detail.activeWorkflow ? <> · 工作流 {detail.activeWorkflow}</> : null}
            {detail.currentNode ? <> · 节点 {detail.currentNode}</> : null}
          </div>
        </div>
        <span className={`diag-status ${statusClass(detail.status)}`}>
          {STATUS_LABEL[detail.status] || detail.status || '未知'}
        </span>
      </div>

      <div className="diag-stats">
        <div className="diag-stat"><span>阶段</span><strong>{detail.phase || '—'}</strong></div>
        <div className="diag-stat"><span>事件</span><strong>{detail.eventCount ?? (detail.items || []).length}</strong></div>
        <div className="diag-stat"><span>Action</span><strong>{actions.length}</strong></div>
        <div className="diag-stat"><span>工具调用</span><strong>{toolCalls.length}</strong></div>
        <div className="diag-stat"><span>节点流转</span><strong>{transitions.length}</strong></div>
      </div>

      {failures.length > 0 && (
        <div className="diag-failures">
          {failures.map((failure, index) => (
            <div key={`fail-${index}`}><Icon name="alert" size={13} /> {failure}</div>
          ))}
        </div>
      )}

      {detail.error && (
        <div className="diag-failures">
          <div><Icon name="alert" size={13} /> {typeof detail.error === 'string' ? detail.error : detail.error.message || JSON.stringify(detail.error)}</div>
        </div>
      )}

      <h3 className="set-h">流程时间线</h3>
      {timeline.length === 0 ? (
        <div className="set-empty">没有可展示的流程事件（可能是极早的历史运行）。</div>
      ) : (
        <ol className="diag-timeline">
          {timeline.map((item, index) => (
            <li key={`${item.sequence}-${item.event}-${index}`}>
              <span className="diag-tl-seq">{item.sequence ?? index + 1}</span>
              <div className="diag-tl-main">
                <div className="diag-tl-event">{EVENT_LABEL[item.event] || item.event}</div>
                {item.summary && <div className="diag-tl-summary">{item.summary}</div>}
              </div>
              <span className="diag-tl-time">{formatTime(item.ts)}</span>
            </li>
          ))}
        </ol>
      )}

      <h3 className="set-h">执行轨迹摘要</h3>
      <div className="diag-flow">
        {actions.map((action, index) => (
          <div key={`action-${index}`} className="diag-flow-row">
            <strong>Action</strong>
            <span>{action.kind}:{action.name}</span>
          </div>
        ))}
        {transitions.map((transition, index) => (
          <div key={`node-${index}`} className="diag-flow-row">
            <strong>Node</strong>
            <span>
              {transition.node}
              {transition.event ? ` · ${String(transition.event).replace('workflow.node.', '')}` : ''}
              {transition.toNode ? ` → ${transition.toNode}` : ''}
            </span>
          </div>
        ))}
        {toolCalls.map((call, index) => (
          <div key={`tool-${index}`} className="diag-flow-row">
            <strong>Tool</strong>
            <span>{call.tool || call.name || '未知工具'} · 参数已摘要</span>
          </div>
        ))}
        {actions.length + transitions.length + toolCalls.length === 0 && (
          <div className="set-empty">暂无结构化执行摘要。</div>
        )}
      </div>

      <h3 className="set-h">Trace 树</h3>
      {(detail.trace || []).length === 0 ? (
        <div className="set-empty">本次运行没有持久化 span（常见于规则引擎降级或极短任务）。</div>
      ) : (
        <SpanTree nodes={detail.trace} />
      )}
    </div>
  );
}

export default function LogsSection() {
  const [tab, setTab] = useState('runs');
  const [runs, setRuns] = useState([]);
  const [logDir, setLogDir] = useState('');
  const [selectedId, setSelectedId] = useState('');
  const [detail, setDetail] = useState(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [detailError, setDetailError] = useState('');
  const [filter, setFilter] = useState('');
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState('');
  const [logSource, setLogSource] = useState('agent');
  const [logTail, setLogTail] = useState(null);

  const loadRuns = useCallback(async () => {
    setBusy(true);
    setMessage('');
    try {
      const body = await api('/api/agent/diagnostics/runs?limit=80');
      const rows = body.rows || [];
      setRuns(rows);
      setLogDir(body.logDir || '');
      setSelectedId((current) => current || rows[0]?.runId || '');
    } catch (error) {
      setMessage(error.message || '加载运行列表失败');
      setRuns([]);
    } finally {
      setBusy(false);
    }
  }, []);

  const loadDetail = useCallback(async (runId) => {
    if (!runId) {
      setDetail(null);
      setDetailError('');
      return;
    }
    setDetailLoading(true);
    setDetailError('');
    try {
      const body = await api(`/api/agent/diagnostics/runs/${encodeURIComponent(runId)}`);
      setDetail(body);
    } catch (error) {
      setDetail(null);
      setDetailError(error.message || '加载运行详情失败');
    } finally {
      setDetailLoading(false);
    }
  }, []);

  const loadLogs = useCallback(async (source = logSource) => {
    setBusy(true);
    setMessage('');
    try {
      const body = await api(`/api/agent/diagnostics/logs?source=${encodeURIComponent(source)}&tail=300`);
      setLogTail(body);
      setLogSource(source);
    } catch (error) {
      setMessage(error.message || '读取日志失败');
      setLogTail(null);
    } finally {
      setBusy(false);
    }
  }, [logSource]);

  useEffect(() => { loadRuns(); }, [loadRuns]);
  useEffect(() => { if (selectedId) loadDetail(selectedId); }, [selectedId, loadDetail]);
  useEffect(() => { if (tab === 'logs') loadLogs(logSource); }, [tab]); // eslint-disable-line react-hooks/exhaustive-deps

  const filtered = useMemo(() => {
    const q = filter.trim().toLowerCase();
    if (!q) return runs;
    return runs.filter((row) => {
      const hay = `${row.query || ''} ${row.runId || ''} ${row.status || ''} ${row.sessionId || ''}`.toLowerCase();
      return hay.includes(q);
    });
  }, [runs, filter]);

  return (
    <div className="set-block diag">
      <div className="set-note" style={{ marginTop: 0 }}>
        <Icon name="history" size={16} className="set-note-ico" />
        <span>
          在这里查看本机投研运行的<strong>流程时间线、执行轨迹与 Trace</strong>，以及
          <code> agent.log / server.log </code>。数据只在本地，不会上传。
        </span>
      </div>

      <div className="set-tabs">
        <button type="button" className={`set-tab ${tab === 'runs' ? 'is-on' : ''}`} onClick={() => setTab('runs')}>
          <Icon name="list" size={15} /> 运行回溯
        </button>
        <button type="button" className={`set-tab ${tab === 'logs' ? 'is-on' : ''}`} onClick={() => setTab('logs')}>
          <Icon name="doc" size={15} /> 本地日志
        </button>
        <button
          type="button"
          className="set-tab set-tab-ghost"
          onClick={() => (tab === 'runs' ? loadRuns() : loadLogs(logSource))}
          disabled={busy}
          title="刷新"
        >
          <Icon name="refresh" size={15} />
        </button>
      </div>

      {message && <div className="set-msg err" style={{ marginBottom: 10 }}>{message}</div>}

      {tab === 'runs' && (
        <>
          <div className="diag-toolbar">
            <input
              className="set-input diag-search"
              value={filter}
              onChange={(e) => setFilter(e.target.value)}
              placeholder="搜索提问 / runId / 状态"
            />
            <span className="diag-count">{filtered.length} / {runs.length} 次运行</span>
          </div>
          <div className="diag-split">
            <div className="diag-list" role="list">
              {filtered.length === 0 ? (
                <div className="set-empty">还没有可回溯的运行。去对话里跑一次投研后再回来。</div>
              ) : filtered.map((row) => (
                <button
                  key={row.runId}
                  type="button"
                  role="listitem"
                  className={`diag-run ${selectedId === row.runId ? 'is-on' : ''}`}
                  onClick={() => setSelectedId(row.runId)}
                >
                  <div className="diag-run-top">
                    <span className={`diag-status ${statusClass(row.status)}`}>
                      {STATUS_LABEL[row.status] || row.status}
                    </span>
                    <span className="diag-run-time">{formatTime(row.createdAt)}</span>
                  </div>
                  <div className="diag-run-query">{row.query || '（无提问）'}</div>
                  <div className="diag-run-id"><code>{row.runId}</code></div>
                </button>
              ))}
            </div>
            <div className="diag-panel">
              <RunDetail detail={detail} loading={detailLoading} error={detailError} />
            </div>
          </div>
        </>
      )}

      {tab === 'logs' && (
        <div className="diag-logs">
          <div className="diag-toolbar">
            <div className="set-tabs" style={{ marginBottom: 0 }}>
              <button
                type="button"
                className={`set-tab ${logSource === 'agent' ? 'is-on' : ''}`}
                onClick={() => loadLogs('agent')}
                disabled={busy}
              >
                Agent
              </button>
              <button
                type="button"
                className={`set-tab ${logSource === 'server' ? 'is-on' : ''}`}
                onClick={() => loadLogs('server')}
                disabled={busy}
              >
                Server
              </button>
            </div>
            {logTail?.path && <span className="diag-count" title={logTail.path}>{logTail.path}</span>}
          </div>

          {!logTail ? (
            <div className="set-empty">正在读取日志…</div>
          ) : !logTail.exists ? (
            <div className="set-empty">
              还没有生成 {logSource}.log。跑过 Agent 或启动本地服务后会出现在
              {logDir ? ` ${logDir}` : ' 本机 logs 目录'}。
            </div>
          ) : (
            <>
              <div className="diag-log-cap">
                显示末尾 {logTail.lines?.length || 0} 行
                {logTail.truncated ? `（共 ${logTail.totalLines} 行，已截断）` : ''}
                {logTail.sizeBytes != null ? ` · ${(logTail.sizeBytes / 1024).toFixed(1)} KB` : ''}
              </div>
              <pre className="diag-log-view">{(logTail.lines || []).join('\n') || '（空文件）'}</pre>
            </>
          )}
        </div>
      )}
    </div>
  );
}

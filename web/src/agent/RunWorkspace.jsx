import React, { useEffect, useState } from 'react';
import { Icon } from '../llm/icons';

async function api(path, options) {
  const response = await fetch(path, options);
  const body = await response.json();
  if (!response.ok) throw new Error(body.detail || '操作失败');
  return body;
}
const json = (method, body) => ({ method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
const holdingFields = { symbol: '证券代码', brokerName: '券商', currency: '币种', quantity: '数量', avgCost: '成本', currentPrice: '现价', marketValue: '市值', pnl: '盈亏', pnlPct: '盈亏%' };
const tradeFields = { symbol: '代码', brokerName: '券商', currency: '币种', tradeDate: '成交日', action: '方向', quantity: '数量', price: '成交价', amount: '成交额', commission: '佣金', name: '名称' };
const dividendFields = { symbol: '代码', currency: '币种', date: '股息日', action: '类型', amount: '净额', grossAmount: '税前', taxAmount: '税额', name: '名称' };
const FIELD_SETS = { holdings: holdingFields, trades: tradeFields, dividends: dividendFields };
const RESOURCE_LABEL = { holdings: '持仓', trades: '成交', dividends: '股息' };
const numeric = new Set(['quantity', 'avgCost', 'currentPrice', 'marketValue', 'pnl', 'pnlPct', 'price', 'amount', 'commission', 'grossAmount', 'taxAmount']);

function Preview({ preview, onResume }) {
  const [payload, setPayload] = useState(preview.payload);
  const [message, setMessage] = useState('');
  const [busy, setBusy] = useState(false);
  const [closed, setClosed] = useState(preview.status !== 'pending');
  const [revision, setRevision] = useState(preview.revision);
  const [securities, setSecurities] = useState([]);
  const resource = payload.resource || 'holdings';
  const previewFields = FIELD_SETS[resource] || holdingFields;
  const label = RESOURCE_LABEL[resource] || '持仓';
  useEffect(() => {
    if (resource !== 'holdings' || !payload.market) return undefined;
    let active = true;
    fetch(`/api/backend/portfolio/${encodeURIComponent(payload.market)}/securities`)
      .then((response) => response.ok ? response.json() : null)
      .then((data) => { if (active) setSecurities(data?.securities || []); })
      .catch(() => { if (active) setSecurities([]); });
    return () => { active = false; };
  }, [payload.market, resource]);
  const securityNameBySymbol = new Map(securities.map((security) => [String(security.symbol || '').toUpperCase(), security.shortName || security.name || '']));
  const update = (index, key, value) => setPayload((p) => ({ ...p, rows: p.rows.map((r, i) => i === index ? { ...r, [key]: numeric.has(key) ? (value === '' ? null : Number(value)) : value } : r) }));
  const confirm = async () => {
    setBusy(true); setMessage('');
    try {
      const saved = await api(`/api/agent/previews/${preview.id}`, json('PUT', { payload, revision }));
      setRevision(saved.revision);
      // Confirmation always uses the exact revision displayed and saved above.
      const confirmed = await api(`/api/agent/previews/${preview.id}/confirm`, json('POST', {
        revision: saved.revision,
        actor: 'user',
      }));
      const audit = confirmed?.financialAudit;
      const auditHint = audit?.mutate?.stepId
        ? `审计已密封（mutate ${String(audit.mutate.stepId).slice(0, 12)}…）。`
        : (audit?.confirm?.stepId ? `确认已密封（${String(audit.confirm.stepId).slice(0, 12)}…）。` : '');
      setClosed(true);
      setMessage(`${label}已写入本地库。${auditHint}`);
      await onResume('', [], { resumeRunId: preview.run_id });
    } catch (e) {
      const detail = String(e.message || '');
      const auditDenied = /financial|audit|confirm|revision|quarantine|职责|阶梯/i.test(detail);
      setMessage((auditDenied ? `安全门控拒绝：${detail}` : detail) + '；如版本已更新，请重新打开历史记录。');
    } finally { setBusy(false); }
  };
  return <section className="run-preview" aria-label={`${label}录入预览`}>
    <h3>核对{label} · 确认后才写入</h3>
    <p>{resource === 'holdings' ? '仅抄录原始数据，不补算缺失数字。请核对日期、券商及币种。' : '仅抄录流水字段，不得填写成本/市值/盈亏。缺失成交额可用成交价×数量恒等式补齐。'}</p>
    {payload.imageRefs?.map((ref) => <a key={ref} href={`/api/agent/attachments/${ref}`} target="_blank" rel="noreferrer">查看原图 </a>)}
    <fieldset disabled={busy || closed}>
      <label>市场 <select value={payload.market || ''} onChange={(e) => setPayload({ ...payload, market: e.target.value })}><option value="">请选择</option><option value="us">美股</option><option value="cn">A股</option><option value="hk">港股</option></select></label>
      {resource === 'holdings' && <label>快照日期 <input type="date" value={payload.snapshotDate || ''} onChange={(e) => setPayload({ ...payload, snapshotDate: e.target.value })} /></label>}
      <div className="run-table-scroll"><table><thead><tr>{Object.values(previewFields).map((heading) => <th key={heading}>{heading}</th>)}{resource === 'holdings' && <th>主数据名称</th>}<th>操作</th></tr></thead><tbody>
        {(payload.rows || []).map((row, i) => <tr key={i}>{Object.entries(previewFields).map(([key, heading]) => <td key={key}><input aria-label={`第${i + 1}行${heading}`} type={numeric.has(key) ? 'number' : 'text'} step="any" value={row[key] ?? ''} onChange={(e) => update(i, key, e.target.value)} /></td>)}{resource === 'holdings' && <td><span className="run-security-name">{securityNameBySymbol.get(String(row.symbol || '').toUpperCase()) || '未在证券主数据中找到'}</span></td>}<td><button onClick={() => setPayload({ ...payload, rows: payload.rows.filter((_, n) => n !== i) })}>移除</button></td></tr>)}
      </tbody></table></div>
      <button onClick={() => setPayload({ ...payload, rows: [...(payload.rows || []), {}] })}>添加一行</button>
      <button onClick={confirm}>确认写入并继续</button>
      <button onClick={async () => { try { await api(`/api/agent/previews/${preview.id}/cancel`, { method: 'POST' }); setClosed(true); setMessage(`已取消，未写入${label}。`); } catch (e) { setMessage(e.message); } }}>取消录入</button>
    </fieldset>
    {Array.isArray(payload.warnings) && payload.warnings.length > 0 && <p>{payload.warnings.map(String).join('；')}</p>}
    {message && <p role="alert">{message}</p>}
  </section>;
}

function ToolRecoveryApproval({ approval, runId, onResume, onSync, onAck, onProtocolRespond }) {
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState('');
  useEffect(() => {
    if (!runId || approval?.kind !== 'tool_execution_unknown') return undefined;
    const timer = window.setInterval(() => onSync(runId), 5000);
    return () => window.clearInterval(timer);
  }, [approval?.kind, onSync, runId]);
  if (approval?.kind !== 'tool_execution_unknown' || !runId) return null;
  const resolve = async (decision) => {
    setBusy(true); setMessage('');
    try {
      if (approval.requestId && onProtocolRespond) {
        const response = await onProtocolRespond(approval.requestId, decision);
        onAck?.(response.ack);
        return;
      }
      const result = await api(`/api/agent/runs/${encodeURIComponent(runId)}/resolve-tool`, json('POST', { decision }));
      onAck?.(result.ack);
      if (result.status !== 'accepted') throw new Error('恢复请求未被接受');
      await onResume('', [], { resumeRunId: runId });
    } catch (error) { setMessage(error.message); }
    finally { setBusy(false); }
  };
  return <section className="run-preview tool-recovery-approval" aria-label="工具执行恢复确认">
    <h3>工具执行状态不确定</h3>
    <p>{approval.tool} 可能已经产生外部副作用，系统不会自动重复执行。</p>
    <div className="tool-recovery-actions">
      <button disabled={busy} onClick={() => resolve('mark_succeeded')}>标记已完成</button>
      <button disabled={busy} onClick={() => resolve('allow_retry')}>允许重试</button>
    </div>
    {message && <p role="alert">{message}</p>}
  </section>;
}

function ToolApproval({ approval, runId, onResume, onSync, onAck, onProtocolRespond }) {
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState('');
  useEffect(() => {
    if (!runId || !approval?.tool || approval.kind === 'tool_execution_unknown') return undefined;
    const timer = window.setInterval(() => onSync(runId), 5000);
    return () => window.clearInterval(timer);
  }, [approval?.kind, approval?.tool, onSync, runId]);
  if (!approval?.tool || approval.kind === 'tool_execution_unknown' || !runId) return null;
  const resolve = async (decision) => {
    setBusy(true); setMessage('');
    try {
      if (approval.requestId && onProtocolRespond) {
        const response = await onProtocolRespond(
          approval.requestId,
          decision === 'approve' ? 'approved' : 'rejected',
          decision === 'approve' ? undefined : '用户拒绝本次工具执行',
        );
        onAck?.(response.ack);
        return;
      }
      const path = decision === 'approve' ? 'approve' : 'reject';
      const body = decision === 'approve'
        ? { toolId: approval.tool }
        : { toolId: approval.tool, reason: '用户拒绝本次工具执行' };
      const result = await api(`/api/agent/runs/${encodeURIComponent(runId)}/${path}`, json('POST', body));
      onAck?.(result.ack);
      if (!result.ack?.accepted) throw new Error('审批请求未被接受');
      if (decision === 'approve') await onResume('', [], { resumeRunId: runId });
      else if (result.status !== 'failed') throw new Error('拒绝请求未被接受');
    } catch (error) { setMessage(error.message); }
    finally { setBusy(false); }
  };
  return <section className="run-preview tool-recovery-approval" aria-label="工具权限审批">
    <h3>需要工具权限确认</h3>
    <p>Agent 请求执行 <strong>{approval.tool}</strong>（权限：{approval.permission || 'write'}）。</p>
    {approval.reason && <p>{approval.reason}</p>}
    {approval.argsDigest && <p className="tool-approval-digest">参数摘要：{approval.argsDigest}</p>}
    <div className="tool-recovery-actions">
      <button disabled={busy} onClick={() => resolve('approve')}>批准执行</button>
      <button disabled={busy} onClick={() => resolve('reject')}>拒绝</button>
    </div>
    {message && <p role="alert">{message}</p>}
  </section>;
}

export default function RunWorkspace({ stream, taskPhase = 'idle', intentHint = '' }) {
  const [history, setHistory] = useState(null);
  const [message, setMessage] = useState('');
  const { meta, status, preview, ask, replay, refreshRunStatus, recordCommandAck, respondApproval } = stream;
  const safe = async (fn) => { setMessage(''); try { await fn(); } catch (e) { setMessage(e.message); } };
  return <div className="run-workspace">
    <div className="run-tools">
      {taskPhase === 'recognizing' && <span className="task-phase-indicator"><i />{intentHint || '正在识别意图…'}</span>}
      {taskPhase === 'awaiting_agent_selection' && <span className="task-phase-indicator is-ready">{intentHint}</span>}
      {['running', 'planning'].includes(taskPhase) && <span className="task-phase-indicator"><i />{taskPhase === 'planning' ? '正在生成执行计划…' : '任务执行中…'}</span>}
      {meta?.workflow && <span role="status">{meta.phase === 'completed' ? '已完成' : '正在执行'}：{meta.currentNode || meta.workflow}</span>}
    {meta?.resumable && status !== 'running' && <button onClick={() => ask('', [], { resumeRunId: meta.runId })}>恢复运行</button>}
    </div>
    <ToolRecoveryApproval approval={meta?.approval} runId={meta?.runId} onResume={ask} onSync={refreshRunStatus} onAck={recordCommandAck} onProtocolRespond={respondApproval} />
    <ToolApproval approval={meta?.approval} runId={meta?.runId} onResume={ask} onSync={refreshRunStatus} onAck={recordCommandAck} onProtocolRespond={respondApproval} />
    {message && <p role="alert">{message}</p>}
    {meta?.question && status === 'clarify' && <p role="status">需要你补充：{meta.question}（在下方输入即可）</p>}
    {history && <section aria-label="历史运行" className="run-history">{history.length ? history.map((r) => <button key={r.run_id} onClick={() => safe(async () => { await replay(r.run_id); setHistory(null); })}>{r.query || '图片录入'} · {r.status}</button>) : '暂无历史记录'}</section>}
    {preview && <Preview key={`${preview.id}-${preview.revision}`} preview={preview} onResume={ask} />}
  </div>;
}

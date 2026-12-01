import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { Icon } from './icons';

const TYPES = [
  { value: 'user_pref', label: '投资偏好' },
  { value: 'feedback', label: '反馈纠正' },
  { value: 'decision', label: '决策记录' },
  { value: 'watchlist', label: '关注标的' },
];
const CATEGORIES = [
  { value: 'semantic', label: '长期语义' },
  { value: 'episodic', label: '情景决策' },
  { value: 'working', label: '短期工作' },
  { value: 'procedural', label: '流程规则' },
];
const RESOLUTIONS = [
  { value: 'keep_first', label: '保留左侧' },
  { value: 'keep_second', label: '保留右侧' },
  { value: 'keep_both', label: '都保留' },
  { value: 'merge', label: '合并为一条' },
  { value: 'dismiss', label: '忽略冲突' },
];

async function api(path, options) {
  const response = await fetch(path, options);
  const body = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(body.detail || '操作失败');
  return body;
}

const typeInfo = (type) => TYPES.find((item) => item.value === type) || { label: '其他记忆' };
const formatDate = (value) => (value
  ? new Date(`${String(value).replace(' ', 'T')}Z`).toLocaleDateString('zh-CN', { month: 'short', day: 'numeric' })
  : '');

export default function MemorySection() {
  const [rows, setRows] = useState([]);
  const [conflicts, setConflicts] = useState([]);
  const [value, setValue] = useState('');
  const [type, setType] = useState('user_pref');
  const [category, setCategory] = useState('semantic');
  const [showArchived, setShowArchived] = useState(false);
  const [message, setMessage] = useState('');
  const [busy, setBusy] = useState(false);
  const [mergeDraft, setMergeDraft] = useState({});

  const load = useCallback(async () => {
    try {
      const params = showArchived ? '?includeArchived=true&status=all' : '';
      const [memoryBody, conflictBody] = await Promise.all([
        api(`/api/agent/memories${params}`),
        api('/api/agent/memory-conflicts?scan=true'),
      ]);
      setRows(memoryBody.rows || []);
      setConflicts(conflictBody.rows || []);
    } catch (error) {
      setMessage(error.message);
    }
  }, [showArchived]);

  useEffect(() => { load(); }, [load]);

  const activeRows = useMemo(
    () => rows.filter((row) => row.status === 'active' || !row.status),
    [rows],
  );
  const archivedRows = useMemo(
    () => rows.filter((row) => row.status === 'archived'),
    [rows],
  );
  const counts = useMemo(
    () => activeRows.reduce((out, row) => ({ ...out, [row.type]: (out[row.type] || 0) + 1 }), {}),
    [activeRows],
  );

  const save = async (event) => {
    event.preventDefault();
    setBusy(true);
    setMessage('');
    try {
      await api('/api/agent/memories', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ value, type, category }),
      });
      setValue('');
      setMessage('记忆已保存');
      await load();
    } catch (error) {
      setMessage(error.message);
    } finally {
      setBusy(false);
    }
  };

  const archive = async (key) => {
    if (!window.confirm('归档这条记忆？可在「已归档」中恢复。')) return;
    try {
      await api(`/api/agent/memories/${encodeURIComponent(key)}`, { method: 'DELETE' });
      setMessage('记忆已归档');
      await load();
    } catch (error) {
      setMessage(error.message);
    }
  };

  const restore = async (key) => {
    try {
      await api(`/api/agent/memories/${encodeURIComponent(key)}/restore`, { method: 'POST' });
      setMessage('记忆已恢复');
      await load();
    } catch (error) {
      setMessage(error.message);
    }
  };

  const hardDelete = async (key) => {
    if (!window.confirm('永久删除这条记忆？此操作不可恢复。')) return;
    try {
      await api(`/api/agent/memories/${encodeURIComponent(key)}?hard=true`, { method: 'DELETE' });
      setMessage('记忆已永久删除');
      await load();
    } catch (error) {
      setMessage(error.message);
    }
  };

  const resolve = async (conflict, resolution) => {
    setBusy(true);
    setMessage('');
    try {
      const body = { resolution };
      if (resolution === 'merge') {
        body.mergeValue = mergeDraft[conflict.id]
          || `${conflict.values?.[0] || ''}；${conflict.values?.[1] || ''}`;
      }
      await api(`/api/agent/memory-conflicts/${conflict.id}/resolve`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      });
      setMessage('冲突已处理');
      await load();
    } catch (error) {
      setMessage(error.message);
    } finally {
      setBusy(false);
    }
  };

  const reindex = async () => {
    setBusy(true);
    try {
      const body = await api('/api/agent/memories/reindex', { method: 'POST' });
      setMessage(`向量索引已重建（${body.indexed || 0} 条）`);
    } catch (error) {
      setMessage(error.message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className="memory-section" aria-label="记忆管理">
      <div className="memory-hero">
        <div className="memory-hero-icon"><Icon name="brain" size={22} /></div>
        <div>
          <h3>我的记忆</h3>
          <p>LumaVest 只会使用你明确要求保存或审核通过的内容，让每次投研更贴合你的习惯。</p>
        </div>
        <div className="memory-total">
          <strong>{activeRows.length}</strong>
          <span>条有效记忆</span>
        </div>
      </div>

      <div className="memory-types">
        {TYPES.map((item) => (
          <div className="memory-type" key={item.value}>
            <span>{item.label}</span>
            <strong>{counts[item.value] || 0}</strong>
          </div>
        ))}
      </div>

      {conflicts.length > 0 && (
        <div className="memory-conflicts" aria-label="待处理记忆冲突">
          <div className="memory-list-head">
            <div>
              <h4>待审核冲突</h4>
              <p>语义相近但未合并的记忆对，需要你决定保留哪一条。系统不会自动覆盖。</p>
            </div>
            <span className="memory-conflict-count">{conflicts.length}</span>
          </div>
          <div className="memory-conflict-list">
            {conflicts.map((conflict) => (
              <article className="memory-conflict-card" key={conflict.id}>
                <div className="memory-conflict-meta">
                  相似度 {(Number(conflict.similarity) * 100).toFixed(0)}%
                </div>
                <div className="memory-conflict-pair">
                  <p>{conflict.values?.[0]}</p>
                  <p>{conflict.values?.[1]}</p>
                </div>
                <label className="memory-merge-field">
                  <span>合并文案（可选）</span>
                  <textarea
                    value={mergeDraft[conflict.id] || ''}
                    onChange={(event) => setMergeDraft((prev) => ({
                      ...prev,
                      [conflict.id]: event.target.value,
                    }))}
                    placeholder={`${conflict.values?.[0] || ''}；${conflict.values?.[1] || ''}`}
                    maxLength={1000}
                  />
                </label>
                <div className="memory-conflict-actions">
                  {RESOLUTIONS.map((item) => (
                    <button
                      key={item.value}
                      type="button"
                      disabled={busy}
                      onClick={() => resolve(conflict, item.value)}
                    >
                      {item.label}
                    </button>
                  ))}
                </div>
              </article>
            ))}
          </div>
        </div>
      )}

      <form className="memory-compose" onSubmit={save}>
        <div className="memory-compose-head">
          <span>添加一条记忆</span>
          <span className="memory-compose-hint">仅保存明确、有长期价值的信息</span>
        </div>
        <textarea
          value={value}
          maxLength={1000}
          onChange={(event) => setValue(event.target.value)}
          placeholder="例如：偏好低波动、现金流稳定的公司，避免高杠杆"
          required
        />
        <div className="memory-compose-foot">
          <select aria-label="记忆类型" value={type} onChange={(event) => setType(event.target.value)}>
            {TYPES.map((item) => <option value={item.value} key={item.value}>{item.label}</option>)}
          </select>
          <select aria-label="记忆分类" value={category} onChange={(event) => setCategory(event.target.value)}>
            {CATEGORIES.map((item) => <option value={item.value} key={item.value}>{item.label}</option>)}
          </select>
          <span>{value.length}/1000</span>
          <button type="submit" disabled={busy || !value.trim()}>
            {busy ? '保存中…' : '保存记忆'}
          </button>
        </div>
      </form>

      {message && <p role="status" className="memory-message">{message}</p>}

      <div className="memory-list-head">
        <div>
          <h4>已保存的记忆</h4>
          <p>这些内容会在相关投研任务中作为偏好参考，不会覆盖持仓事实。</p>
        </div>
        <div className="memory-list-actions">
          <label className="memory-toggle">
            <input
              type="checkbox"
              checked={showArchived}
              onChange={(event) => setShowArchived(event.target.checked)}
            />
            显示已归档
          </label>
          <button type="button" className="memory-secondary" disabled={busy} onClick={reindex}>
            重建索引
          </button>
        </div>
      </div>

      <div className="memory-list">
        {activeRows.map((row) => (
          <article className="memory-card" key={row.key}>
            <div className="memory-card-top">
              <span className="memory-tag">{typeInfo(row.type).label}</span>
              {row.category && <span className="memory-tag memory-tag-muted">{row.category}</span>}
              <span className="memory-meta">
                {row.source === 'user' ? '你添加' : row.source}
                {' · '}
                {formatDate(row.created_at)}
              </span>
              <button type="button" className="memory-delete" onClick={() => archive(row.key)} aria-label="归档记忆">
                归档
              </button>
            </div>
            <p>{row.value}</p>
          </article>
        ))}
        {activeRows.length === 0 && (
          <div className="memory-empty">
            <Icon name="brain" size={26} />
            <strong>还没有保存的记忆</strong>
            <span>把稳定的投资偏好告诉 LumaVest，它会在后续投研中记住。</span>
          </div>
        )}
      </div>

      {showArchived && archivedRows.length > 0 && (
        <div className="memory-archived">
          <div className="memory-list-head">
            <div>
              <h4>已归档</h4>
              <p>归档记忆不再参与召回，可恢复或永久删除。</p>
            </div>
          </div>
          <div className="memory-list">
            {archivedRows.map((row) => (
              <article className="memory-card memory-card-archived" key={row.key}>
                <div className="memory-card-top">
                  <span className="memory-tag">{typeInfo(row.type).label}</span>
                  <span className="memory-meta">已归档 · {formatDate(row.updated_at || row.created_at)}</span>
                  <button type="button" className="memory-secondary" onClick={() => restore(row.key)}>恢复</button>
                  <button type="button" className="memory-delete" onClick={() => hardDelete(row.key)}>永久删除</button>
                </div>
                <p>{row.value}</p>
              </article>
            ))}
          </div>
        </div>
      )}
    </section>
  );
}

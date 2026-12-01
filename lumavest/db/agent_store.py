"""Durable runtime state, previews, and explicit user memories."""
import json
import re
import hashlib
import math
import sqlite3
import uuid
from lumavest.db import store
from lumavest.agent_logging import write_agent_event

_VECTOR_SIZE = 256
_VECTOR_MODEL = 'hash-char-ngram-v1'
_DUPLICATE_THRESHOLD = 0.94
_CONFLICT_THRESHOLD = 0.82

def _vector(text):
    """Small dependency-free multilingual embedding for offline/local-first recall."""
    text = re.sub(r'\s+', ' ', text.lower().strip())
    grams = list(text) + [text[i:i + 2] for i in range(max(0, len(text) - 1))]
    out = [0.0] * _VECTOR_SIZE
    for gram in grams:
        digest = hashlib.blake2b(gram.encode('utf-8'), digest_size=8).digest()
        idx = int.from_bytes(digest[:4], 'big') % _VECTOR_SIZE
        out[idx] += 1.0 if digest[4] & 1 else -1.0
    norm = math.sqrt(sum(x * x for x in out)) or 1.0
    return [round(x / norm, 6) for x in out]

def _cosine(a, b):
    """Cosine for equal-length unit vectors. Mismatched dims are incomparable → 0."""
    if not a or not b or len(a) != len(b):
        return 0.0
    return sum(x * y for x, y in zip(a, b, strict=True))

def _embedding(text):
    """Prefer configured remote embeddings, but never make memory persistence depend on it."""
    try:
        from lumavest import config
        cfg = config.load(reload=True)
        if cfg.llm.embedding_enabled and (cfg.llm.api_key or any(p.api_key for p in cfg.llm.providers)):
            from lumavest.llm import LLMGateway
            vector = LLMGateway(cfg).embed(text)
            norm = math.sqrt(sum(x * x for x in vector)) or 1.0
            return [round(x / norm, 6) for x in vector], 'remote:' + cfg.llm.embedding_model
    except Exception:  # noqa: BLE001 - local fallback is the reliability boundary
        pass
    return _vector(text), _VECTOR_MODEL

def _semantic_similarity(query_text, query_vector, query_model, memory_value, memory_vector, memory_model):
    """Score only inside one embedding space; never mix remote and hash vectors."""
    memory_model = memory_model or _VECTOR_MODEL
    if memory_vector and query_model == memory_model and len(query_vector) == len(memory_vector):
        return _cosine(query_vector, memory_vector)
    # Cross-model rows stay searchable via the local hash space, which is always available.
    return _cosine(_vector(query_text), _vector(memory_value or ''))

# Lightweight LSH ANN — no FAISS/hnswlib dependency; local-first SQLite buckets.
_LSH_BANDS = 16
_ANN_CANDIDATE_LIMIT = 80
_ANN_FALLBACK_LIMIT = 100
_MEMORY_STATUSES = frozenset({'active', 'superseded', 'archived'})
_CONFLICT_RESOLUTIONS = frozenset({
    'keep_first', 'keep_second', 'keep_both', 'merge', 'dismiss',
})


def _lsh_buckets(vector, model):
    """Map a unit vector into banded LSH buckets (dependency-free ANN)."""
    if not vector:
        return []
    signs = [1 if x >= 0 else 0 for x in vector]
    chunk = max(1, len(signs) // _LSH_BANDS)
    out = []
    for band in range(_LSH_BANDS):
        start = band * chunk
        piece = signs[start:start + chunk] or signs[:8]
        bits = ''.join(str(bit) for bit in piece)
        digest = hashlib.blake2b(
            f'{model}:{band}:{bits}'.encode('utf-8'), digest_size=4,
        ).hexdigest()
        out.append((band, digest))
    return out


def _write_lsh(conn, key, vector, model):
    conn.execute(
        'DELETE FROM memory_lsh_buckets WHERE memory_key=? AND embedding_model=?',
        (key, model),
    )
    for band, bucket in _lsh_buckets(vector, model):
        conn.execute(
            'INSERT OR REPLACE INTO memory_lsh_buckets(memory_key,embedding_model,band,bucket) '
            'VALUES(?,?,?,?)',
            (key, model, band, bucket),
        )


def _index_memory_vectors(conn, key, value, embedding, embedding_model):
    """Index the stored vector and always mirror into the local hash space."""
    try:
        _write_lsh(conn, key, embedding, embedding_model)
        if embedding_model != _VECTOR_MODEL:
            _write_lsh(conn, key, _vector(value), _VECTOR_MODEL)
    except sqlite3.OperationalError:
        # Pre-migration databases still accept writes; recall falls back to linear scan.
        pass


def _ann_candidate_keys(query_vector, query_model, session_id=None, *, limit=_ANN_CANDIDATE_LIMIT):
    """Return memory keys that share at least one LSH bucket with the query."""
    try:
        buckets = _lsh_buckets(query_vector, query_model)
        if not buckets:
            return []
        clauses = []
        params = [query_model]
        for band, bucket in buckets:
            clauses.append('(band=? AND bucket=?)')
            params.extend([band, bucket])
        sql = (
            "SELECT DISTINCT b.memory_key FROM memory_lsh_buckets b "
            "JOIN memories m ON m.key=b.memory_key "
            "WHERE b.embedding_model=? AND (" + ' OR '.join(clauses) + ") "
            "AND m.status='active' "
            "AND (m.expires_at IS NULL OR datetime(m.expires_at)>datetime('now')) "
            "AND (m.scope='global' OR (m.scope='session' AND m.session_id=?)) "
            "LIMIT ?"
        )
        params.extend([session_id, int(limit)])
        return [row['memory_key'] for row in store.query_rows(sql, tuple(params))]
    except (sqlite3.OperationalError, KeyError):
        return []


def rebuild_memory_index(*, limit=5000):
    """Reindex active memories into LSH buckets (hygiene / post-migration)."""
    rows = store.query_rows(
        "SELECT key,value,embedding_json,embedding_model FROM memories "
        "WHERE status='active' ORDER BY id DESC LIMIT ?",
        (int(limit),),
    )
    indexed = 0
    with store.connect() as conn:
        try:
            conn.execute('DELETE FROM memory_lsh_buckets')
        except sqlite3.OperationalError:
            return 0
        for row in rows:
            try:
                vector = json.loads(row['embedding_json']) if row['embedding_json'] else None
            except (TypeError, json.JSONDecodeError):
                vector = None
            if not vector:
                vector = _vector(row['value'])
                model = _VECTOR_MODEL
            else:
                model = row['embedding_model'] or _VECTOR_MODEL
            _index_memory_vectors(conn, row['key'], row['value'], vector, model)
            indexed += 1
    return indexed

def checkpoint(run_id, state, step='running'):
    # RuntimeState calls this terminal status ``completed``; SQLite/API use
    # ``done`` as the single durable terminal name.
    if step == 'completed':
        step = 'done'
    phase = {
        'running': 'executing',
        'clarify': 'clarifying',
        'awaiting_confirmation': 'awaiting_confirmation',
        'config_required': 'blocked',
        'failed': 'failed',
        'done': 'completed',
    }.get(step, step)
    state['phase'] = phase
    with store.connect() as conn:
        conn.execute('INSERT INTO run_checkpoints(run_id,step,state_json) VALUES(?,?,?) '
                     "ON CONFLICT(run_id) DO UPDATE SET step=excluded.step,state_json=excluded.state_json,updated_at=datetime('now')",
                     (run_id, step, json.dumps(state, ensure_ascii=False)))
        conn.execute('UPDATE agent_runs SET status=? WHERE run_id=?', (step, run_id))

def load_checkpoint(run_id):
    rows = store.query_rows('SELECT * FROM run_checkpoints WHERE run_id=?', (run_id,))
    if not rows: raise ValueError('运行记录不存在')
    return json.loads(rows[0]['state_json']), rows[0]['step']


def _ensure_run_input_table(conn):
    conn.execute('''
        CREATE TABLE IF NOT EXISTS agent_run_inputs (
            run_id TEXT NOT NULL,
            input_id TEXT NOT NULL,
            kind TEXT NOT NULL,
            payload_json TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending',
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            applied_at TEXT,
            PRIMARY KEY (run_id, input_id)
        )
    ''')


_RUN_INPUT_KINDS = frozenset({'user_steering', 'user_message', 'widget_feedback'})


def enqueue_run_input(run_id, input_id, kind, payload):
    if kind not in _RUN_INPUT_KINDS:
        raise ValueError('无效的运行输入类型')
    if not isinstance(input_id, str) or not 1 <= len(input_id) <= 128:
        raise ValueError('运行输入 inputId 必须为 1–128 个字符')
    if not isinstance(payload, dict):
        raise ValueError('运行输入必须是对象')
    with store.connect() as conn:
        _ensure_run_input_table(conn)
        conn.execute(
            'INSERT OR IGNORE INTO agent_run_inputs(run_id,input_id,kind,payload_json) '
            'VALUES(?,?,?,?)',
            (run_id, input_id, kind, json.dumps(payload, ensure_ascii=False)),
        )


def consume_run_inputs(run_id):
    """Atomically claim pending inputs; abandoned claims become reclaimable."""
    claim_token = uuid.uuid4().hex
    with store.connect() as conn:
        try:
            rows = conn.execute(
                "SELECT input_id,kind,payload_json FROM agent_run_inputs "
                "WHERE run_id=? AND (status='pending' OR "
                "(status='claimed' AND claimed_at <= datetime('now', '-120 seconds'))) "
                "ORDER BY created_at,input_id",
                (run_id,),
            ).fetchall()
        except sqlite3.OperationalError as error:
            if 'no such table' in str(error):
                return []
            raise
        if rows:
            conn.executemany(
                "UPDATE agent_run_inputs SET status='claimed', claim_token=?, claimed_at=datetime('now') "
                "WHERE run_id=? AND input_id=? AND "
                "(status='pending' OR (status='claimed' AND claimed_at <= datetime('now', '-120 seconds')))" ,
                [(claim_token, run_id, row['input_id']) for row in rows],
            )
    return [{"inputId": row['input_id'], "kind": row['kind'], "claimToken": claim_token,
             "payload": json.loads(row['payload_json'])} for row in rows]


def finalize_run_inputs(run_id, claim_token, input_ids, status='applied'):
    """Commit or fail a claimed batch; foreign claims cannot be finalized."""
    if status not in {'applied', 'failed'}:
        raise ValueError('无效的运行输入最终状态')
    ids = [item for item in input_ids if isinstance(item, str)]
    if not ids:
        return 0
    with store.connect() as conn:
        placeholders = ','.join('?' for _ in ids)
        cur = conn.execute(
            f"UPDATE agent_run_inputs SET status=?, applied_at=datetime('now') "
            f"WHERE run_id=? AND claim_token=? AND input_id IN ({placeholders}) AND status='claimed'",
            [status, run_id, claim_token, *ids],
        )
        return cur.rowcount


def claim_tool_execution(run_id, idempotency_key, call_id, tool, permission='read'):
    """Claim a tool execution and never silently replay an unknown side effect."""
    with store.connect() as conn:
        token = uuid.uuid4().hex
        conn.execute(
            'INSERT INTO agent_tool_execution_records '
            '(run_id,idempotency_key,call_id,tool,permission,claim_token,status) '
            "VALUES(?,?,?,?,?,?, 'claimed') ON CONFLICT(run_id,idempotency_key) DO NOTHING",
            (run_id, idempotency_key, call_id, tool, permission, token),
        )
        row = conn.execute(
            'SELECT * FROM agent_tool_execution_records WHERE run_id=? AND idempotency_key=?',
            (run_id, idempotency_key),
        ).fetchone()
        if row is None:  # pragma: no cover - protected by the unique key
            raise RuntimeError('工具 claim 写入后记录丢失')
        if row['status'] == 'succeeded':
            return {'status': 'succeeded', 'result': json.loads(row['result_json'])}
        if row['claim_token'] == token:
            return {'status': 'claimed', 'claimToken': token}
        return {'status': 'unknown', 'permission': row['permission'], 'callId': row['call_id']}


def complete_tool_execution(run_id, idempotency_key, claim_token, result):
    """Commit one claimed tool result; a foreign token cannot overwrite it."""
    if not isinstance(result, dict):
        raise ValueError('工具结果必须是对象')
    with store.connect() as conn:
        cur = conn.execute(
            "UPDATE agent_tool_execution_records SET status=?, result_json=?, completed_at=datetime('now') "
            "WHERE run_id=? AND idempotency_key=? AND claim_token=? AND status='claimed'",
            ('succeeded' if result.get('ok') else 'failed', json.dumps(result, ensure_ascii=False),
             run_id, idempotency_key, claim_token),
        )
        return cur.rowcount


def _ensure_node_execution_table(conn):
    conn.execute('''
        CREATE TABLE IF NOT EXISTS agent_node_execution_records (
            run_id TEXT NOT NULL,
            node_key TEXT NOT NULL,
            attempt INTEGER NOT NULL,
            claim_token TEXT NOT NULL,
            status TEXT NOT NULL,
            result_json TEXT,
            completed_at TEXT,
            PRIMARY KEY (run_id, node_key, attempt)
        )
    ''')


def claim_node_execution(run_id, node_key, attempt):
    """Claim one node attempt; completed attempts are safely replayable."""
    if not run_id or not node_key or int(attempt) < 1:
        raise ValueError('节点 claim 参数无效')
    attempt = int(attempt)
    token = uuid.uuid4().hex
    with store.connect() as conn:
        _ensure_node_execution_table(conn)
        conn.execute(
            "INSERT INTO agent_node_execution_records "
            "(run_id,node_key,attempt,claim_token,status) VALUES(?,?,?,?, 'claimed') "
            "ON CONFLICT(run_id,node_key,attempt) DO UPDATE SET "
            "claim_token=excluded.claim_token,status='claimed',result_json=NULL,completed_at=NULL "
            "WHERE agent_node_execution_records.status='failed'",
            (run_id, node_key, attempt, token),
        )
        row = conn.execute(
            'SELECT * FROM agent_node_execution_records WHERE run_id=? AND node_key=? AND attempt=?',
            (run_id, node_key, attempt),
        ).fetchone()
        if row is None:  # pragma: no cover - protected by the unique key
            raise RuntimeError('节点 claim 写入后记录丢失')
        if row['status'] == 'succeeded':
            return {'status': 'succeeded', 'result': json.loads(row['result_json'])}
        if row['claim_token'] == token:
            return {'status': 'claimed', 'claimToken': token}
        return {'status': 'unknown'}


def complete_node_execution(run_id, node_key, attempt, claim_token, result):
    """Persist a node result; only the current claim may complete it."""
    if not isinstance(result, dict):
        raise ValueError('节点结果必须是对象')
    with store.connect() as conn:
        cur = conn.execute(
            "UPDATE agent_node_execution_records SET status='succeeded', result_json=?, "
            "completed_at=datetime('now') WHERE run_id=? AND node_key=? AND attempt=? "
            "AND claim_token=? AND status='claimed'",
            (json.dumps(result, ensure_ascii=False), run_id, node_key, int(attempt), claim_token),
        )
        return cur.rowcount


def fail_node_execution(run_id, node_key, attempt, claim_token):
    """Release a failed claim so a later attempt can be claimed explicitly."""
    with store.connect() as conn:
        cur = conn.execute(
            "UPDATE agent_node_execution_records SET status='failed', completed_at=datetime('now') "
            "WHERE run_id=? AND node_key=? AND attempt=? AND claim_token=? AND status='claimed'",
            (run_id, node_key, int(attempt), claim_token),
        )
        return cur.rowcount


def _ensure_approval_table(conn):
    conn.execute('''
        CREATE TABLE IF NOT EXISTS agent_approval_records (
            run_id TEXT NOT NULL,
            approval_id TEXT NOT NULL,
            action_id TEXT NOT NULL,
            tool TEXT NOT NULL,
            status TEXT NOT NULL,
            claim_token TEXT,
            decision_reason TEXT,
            updated_at TEXT NOT NULL DEFAULT (datetime('now')),
            PRIMARY KEY (run_id, approval_id)
        )
    ''')


def claim_approval(run_id, approval_id, action_id, tool):
    """Atomically claim an approval decision; resolved decisions are replayable."""
    if not run_id or not approval_id or not action_id or not tool:
        raise ValueError('审批 claim 参数无效')
    token = uuid.uuid4().hex
    with store.connect() as conn:
        _ensure_approval_table(conn)
        conn.execute(
            "INSERT INTO agent_approval_records "
            "(run_id,approval_id,action_id,tool,status) VALUES(?,?,?,?, 'requested') "
            "ON CONFLICT(run_id,approval_id) DO NOTHING",
            (run_id, approval_id, action_id, tool),
        )
        conn.execute(
            "UPDATE agent_approval_records SET status='claimed', claim_token=?, updated_at=datetime('now') "
            "WHERE run_id=? AND approval_id=? AND status='requested'",
            (token, run_id, approval_id),
        )
        row = conn.execute(
            'SELECT * FROM agent_approval_records WHERE run_id=? AND approval_id=?',
            (run_id, approval_id),
        ).fetchone()
        if row is None:  # pragma: no cover - protected by the unique key
            raise RuntimeError('审批 claim 写入后记录丢失')
        if row['status'] in {'approved', 'rejected', 'expired'}:
            return {'status': row['status'], 'reason': row['decision_reason'] or ''}
        if row['claim_token'] == token:
            return {'status': 'claimed', 'claimToken': token}
        return {'status': 'unknown'}


def complete_approval(run_id, approval_id, claim_token, decision, reason=''):
    """Commit one approval decision; foreign claims cannot overwrite it."""
    if decision not in {'approved', 'rejected', 'expired'}:
        raise ValueError('无效的审批决定')
    with store.connect() as conn:
        cur = conn.execute(
            "UPDATE agent_approval_records SET status=?, decision_reason=?, updated_at=datetime('now') "
            "WHERE run_id=? AND approval_id=? AND claim_token=? AND status='claimed'",
            (decision, str(reason or ''), run_id, approval_id, claim_token),
        )
        return cur.rowcount


def _ensure_transition_table(conn):
    conn.execute('''
        CREATE TABLE IF NOT EXISTS agent_transition_records (
            run_id TEXT NOT NULL,
            transition_id TEXT NOT NULL,
            claim_token TEXT NOT NULL,
            status TEXT NOT NULL,
            result_json TEXT,
            updated_at TEXT NOT NULL DEFAULT (datetime('now')),
            PRIMARY KEY (run_id, transition_id)
        )
    ''')


def claim_transition(run_id, transition_key):
    """Claim a logical transition; a committed transition is replayable."""
    if not run_id or not transition_key:
        raise ValueError('transition claim 参数无效')
    token = uuid.uuid4().hex
    with store.connect() as conn:
        _ensure_transition_table(conn)
        conn.execute(
            "INSERT INTO agent_transition_records "
            "(run_id,transition_id,claim_token,status) VALUES(?,?,?,'claimed') "
            "ON CONFLICT(run_id,transition_id) DO NOTHING",
            (run_id, transition_key, token),
        )
        row = conn.execute(
            'SELECT * FROM agent_transition_records WHERE run_id=? AND transition_id=?',
            (run_id, transition_key),
        ).fetchone()
        if row is None:  # pragma: no cover - protected by the unique key
            raise RuntimeError('transition claim 写入后记录丢失')
        if row['status'] == 'succeeded':
            return {'status': 'succeeded', 'result': json.loads(row['result_json'])}
        if row['claim_token'] == token:
            return {'status': 'claimed', 'claimToken': token}
        return {'status': 'unknown'}


def complete_transition(run_id, transition_key, claim_token, result):
    """Commit a transition intent and its state patch exactly once."""
    if not isinstance(result, dict):
        raise ValueError('transition 结果必须是对象')
    with store.connect() as conn:
        cur = conn.execute(
            "UPDATE agent_transition_records SET status='succeeded', result_json=?, updated_at=datetime('now') "
            "WHERE run_id=? AND transition_id=? AND claim_token=? AND status='claimed'",
            (json.dumps(result, ensure_ascii=False), run_id, transition_key, claim_token),
        )
        return cur.rowcount


def fork_run(parent_run_id, *, reason='manual'):
    """Create an isolated branch from a durable checkpoint without copying claims."""
    child_run_id = store.new_id('run_')
    with store.connect() as conn:
        parent = conn.execute(
            'SELECT query,intent,scope,session_id FROM agent_runs WHERE run_id=?',
            (parent_run_id,),
        ).fetchone()
        if parent is None:
            raise ValueError('父运行不存在')
        checkpoint_row = conn.execute(
            'SELECT step,state_json FROM run_checkpoints WHERE run_id=?', (parent_run_id,),
        ).fetchone()
        if checkpoint_row is None:
            raise ValueError('父运行没有可分支的 checkpoint')
        envelope = json.loads(checkpoint_row['state_json'])
        if not isinstance(envelope, dict) or not isinstance(envelope.get('state'), dict):
            raise ValueError('父运行 checkpoint 不是 canonical envelope')
        envelope['run_id'] = child_run_id
        envelope['status'] = 'running'
        envelope['state']['run_id'] = child_run_id
        envelope['state']['status'] = 'running'
        envelope['state']['forked_from'] = parent_run_id
        envelope['state']['fork_reason'] = str(reason or 'manual')[:500]
        for key in ('execution_task', 'approval_request', 'pending_approval',
                    'approved_action', 'tool_execution_recovery'):
            envelope.pop(key, None)
            envelope['state'].pop(key, None)
        envelope['last_action'] = None
        envelope['last_action_id'] = None
        envelope['last_action_status'] = None
        envelope['transition_id'] = None
        envelope['last_transition'] = None
        conn.execute(
            'INSERT INTO agent_runs(run_id,query,intent,scope,status,session_id) VALUES(?,?,?,?,?,?)',
            (child_run_id, parent['query'], parent['intent'], parent['scope'], 'running', parent['session_id']),
        )
        conn.execute(
            'INSERT INTO run_checkpoints(run_id,step,state_json) VALUES(?,?,?)',
            (child_run_id, 'running', json.dumps(envelope, ensure_ascii=False)),
        )
        conn.execute(
            'INSERT INTO run_events(run_id,event,payload_json) VALUES(?,?,?)',
            (child_run_id, 'run.forked', json.dumps({
                'runId': child_run_id, 'parentRunId': parent_run_id,
                'reason': str(reason or 'manual')[:500],
            }, ensure_ascii=False)),
        )
    write_agent_event(child_run_id, 'run.forked', {
        'runId': child_run_id, 'parentRunId': parent_run_id,
        'reason': str(reason or 'manual')[:500],
    }, session_id=parent['session_id'])
    return child_run_id


def resolve_tool_execution(run_id, idempotency_key, decision, result=None):
    """Resolve an interrupted external action explicitly; retry deletes its old claim."""
    if decision not in {'mark_succeeded', 'allow_retry'}:
        raise ValueError('无效的工具恢复决策')
    with store.connect() as conn:
        if decision == 'allow_retry':
            cur = conn.execute(
                'DELETE FROM agent_tool_execution_records WHERE run_id=? AND idempotency_key=? AND status=?',
                (run_id, idempotency_key, 'claimed'),
            )
            return cur.rowcount
        payload = result if isinstance(result, dict) else {'ok': True, 'data': None}
        cur = conn.execute(
            "UPDATE agent_tool_execution_records SET status='succeeded', result_json=?, completed_at=datetime('now') "
            "WHERE run_id=? AND idempotency_key=? AND status='claimed'",
            (json.dumps(payload, ensure_ascii=False), run_id, idempotency_key),
        )
        return cur.rowcount

def event(run_id, name, payload):
    with store.connect() as conn:
        session = conn.execute('SELECT session_id FROM agent_runs WHERE run_id=?', (run_id,)).fetchone()
        cur = conn.execute('INSERT INTO run_events(run_id,event,payload_json) VALUES(?,?,?)',
                     (run_id, name, json.dumps(payload, ensure_ascii=False)))
        sequence = cur.lastrowid
    write_agent_event(run_id, name, payload, session_id=session[0] if session else None, sequence=sequence)
    return int(sequence)

def replay(run_id):
    return [{'sequence': r['id'], 'event': r['event'], 'data': json.loads(r['payload_json'])} for r in
            store.query_rows('SELECT id,event,payload_json FROM run_events WHERE run_id=? ORDER BY id', (run_id,))]

def preview(preview_id):
    rows = store.query_rows('SELECT * FROM agent_previews WHERE id=?', (preview_id,))
    if not rows: raise ValueError('预览不存在')
    r = dict(rows[0])
    r['payload'] = json.loads(r.pop('payload_json'))
    r['result'] = json.loads(r.pop('result_json') or 'null')
    return r

def remember(value, source, kind='user_pref', key=None, session_id=None, *, category='semantic',
             importance=0.5, confidence=1.0, source_ref=None, supersedes_key=None,
             workspace_id=None, project_id=None, task_id=None, agent_id=None):
    if kind not in {'user_pref', 'feedback', 'decision', 'watchlist'}: raise ValueError('无效的记忆类型')
    value = value.strip()
    if not value or len(value) > 1000: raise ValueError('记忆需要 1–1000 字')
    if category not in {'working', 'episodic', 'semantic', 'procedural'}:
        raise ValueError('无效的记忆分类')
    importance = max(0.0, min(1.0, float(importance)))
    confidence = max(0.0, min(1.0, float(confidence)))
    key = key or store.new_id('memory_')
    embedding, embedding_model = _embedding(value)
    with store.connect() as conn:
        scope = 'session' if session_id else 'global'
        expires_sql = "datetime('now', '+7 days')" if category == 'working' else 'NULL'
        conn.execute('INSERT INTO memories(type,key,value,source,scope,session_id,category,importance,confidence,source_ref,supersedes_key,embedding_json,embedding_model,workspace_id,project_id,task_id,agent_id) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) '
                     "ON CONFLICT(key) DO UPDATE SET value=excluded.value,source=excluded.source,"
                     "scope=excluded.scope,session_id=excluded.session_id,category=excluded.category,"
                     "importance=excluded.importance,confidence=excluded.confidence,source_ref=excluded.source_ref,"
                     "supersedes_key=excluded.supersedes_key,embedding_json=excluded.embedding_json,embedding_model=excluded.embedding_model,"
                     "workspace_id=excluded.workspace_id,project_id=excluded.project_id,task_id=excluded.task_id,agent_id=excluded.agent_id,status='active',updated_at=datetime('now')",
                     (kind, key, value, source, scope, session_id, category, importance, confidence, source_ref, supersedes_key, json.dumps(embedding), embedding_model, workspace_id, project_id, task_id, agent_id))
        if category == 'working':
            conn.execute("UPDATE memories SET expires_at=" + expires_sql + " WHERE key=?", (key,))
        if supersedes_key:
            conn.execute("UPDATE memories SET status='superseded',updated_at=datetime('now') WHERE key=?", (supersedes_key,))
        _index_memory_vectors(conn, key, value, embedding, embedding_model)
    return key


def list_memories(session_id=None, *, status='active', include_archived=False, limit=200):
    """List memories for Settings UI. Default hides archived/superseded."""
    limit = max(1, min(int(limit or 200), 500))
    if include_archived or status == 'all':
        status_sql = "status IN ('active','archived','superseded')"
        params = [session_id]
    elif status in _MEMORY_STATUSES:
        status_sql = "status=?"
        params = [status, session_id]
    else:
        raise ValueError('无效的记忆状态')
    rows = store.query_rows(
        f"SELECT * FROM memories WHERE {status_sql} "
        "AND (scope='global' OR (scope='session' AND session_id=?)) "
        "ORDER BY id DESC LIMIT ?",
        (*params, limit),
    )
    return [dict(row) for row in rows]


def forget(key, *, hard=False):
    """Archive by default; hard delete only when explicitly requested."""
    if not key:
        raise ValueError('记忆 key 不能为空')
    with store.connect() as conn:
        row = conn.execute('SELECT key FROM memories WHERE key=?', (key,)).fetchone()
        if row is None:
            raise ValueError('记忆不存在')
        if hard:
            conn.execute('DELETE FROM memories WHERE key=?', (key,))
            return {'ok': True, 'key': key, 'status': 'deleted'}
        conn.execute(
            "UPDATE memories SET status='archived',updated_at=datetime('now') WHERE key=?",
            (key,),
        )
        return {'ok': True, 'key': key, 'status': 'archived'}


def restore_memory(key):
    """Bring an archived memory back to active recall."""
    if not key:
        raise ValueError('记忆 key 不能为空')
    with store.connect() as conn:
        cur = conn.execute(
            "UPDATE memories SET status='active',updated_at=datetime('now') "
            "WHERE key=? AND status='archived'",
            (key,),
        )
        if cur.rowcount == 0:
            raise ValueError('只能恢复已归档的记忆')
    return {'ok': True, 'key': key, 'status': 'active'}


def recall(query, session_id=None, *, workspace_id=None, project_id=None, task_id=None, agent_id=None):
    terms = set(re.findall(r'[A-Za-z]+|[\u4e00-\u9fff]{2}', query.lower()))
    # Query embedding must use the same _embedding() path as remember(); mixing
    # hash-query vs remote-memory vectors previously collapsed semantic ranking.
    query_vector, query_model = _embedding(query)
    hash_vector = _vector(query)
    candidate_keys = set(_ann_candidate_keys(query_vector, query_model, session_id))
    if query_model != _VECTOR_MODEL:
        candidate_keys.update(_ann_candidate_keys(hash_vector, _VECTOR_MODEL, session_id))
    if len(candidate_keys) < 8:
        # Cold index / tiny corpus → fall back to recent active rows.
        fallback = store.query_rows(
            "SELECT key FROM memories WHERE (scope='global' OR (scope='session' AND session_id=?)) "
            "AND status='active' AND (expires_at IS NULL OR datetime(expires_at)>datetime('now')) "
            "ORDER BY id DESC LIMIT ?",
            (session_id, _ANN_FALLBACK_LIMIT),
        )
        candidate_keys.update(row['key'] for row in fallback)
    if candidate_keys:
        placeholders = ','.join('?' for _ in candidate_keys)
        rows = store.query_rows(
            f"SELECT *, julianday('now')-julianday(created_at) age FROM memories "
            f"WHERE key IN ({placeholders}) "
            "AND (scope='global' OR (scope='session' AND session_id=?)) "
            "AND (? IS NULL OR workspace_id IS NULL OR workspace_id=?) "
            "AND (? IS NULL OR project_id IS NULL OR project_id=?) "
            "AND (? IS NULL OR task_id IS NULL OR task_id=?) "
            "AND (? IS NULL OR agent_id IS NULL OR agent_id=?) "
            "AND status='active' "
            "AND (expires_at IS NULL OR datetime(expires_at)>datetime('now'))",
            (*candidate_keys, session_id, workspace_id, workspace_id, project_id, project_id,
             task_id, task_id, agent_id, agent_id),
        )
    else:
        rows = []
    seen = []
    def score_parts(r):
        try:
            memory_vector = json.loads(r['embedding_json']) if r['embedding_json'] else None
        except (TypeError, json.JSONDecodeError):
            memory_vector = None
        memory_model = dict(r).get('embedding_model')
        semantic = _semantic_similarity(
            query, query_vector, query_model,
            r['value'], memory_vector, memory_model,
        ) if memory_vector else 0.0
        lexical = 0.25 * sum(t in r['value'].lower() for t in terms)
        freshness = 1 / (1 + max(0, r['age']) / 90)
        parts = {
            'semantic': round(semantic, 4),
            'keyword': round(min(1.0, lexical), 4),
            'importance': round(r['importance'], 4),
            'confidence': round(r['confidence'], 4),
            'freshness': round(freshness, 4),
            'embedding_model': memory_model,
            'query_model': query_model,
            'ann': True,
        }
        return 0.65 * semantic + 0.15 * min(1.0, lexical) + 0.10 * r['importance'] + 0.10 * r['confidence'] * freshness, parts
    ranked = sorted(rows, key=lambda row: score_parts(row)[0], reverse=True)
    selected = []
    for row in ranked:
        try:
            vector = json.loads(row['embedding_json']) if row['embedding_json'] else None
        except (TypeError, json.JSONDecodeError):
            vector = None
        if vector and any(
            _cosine(vector, old) >= _DUPLICATE_THRESHOLD
            for old in seen if len(old) == len(vector)
        ):
            continue
        selected.append(row)
        if vector:
            seen.append(vector)
        if len(selected) == 5:
            break
    if selected:
        with store.connect() as conn:
            conn.executemany("UPDATE memories SET last_accessed_at=datetime('now'), access_count=access_count+1 WHERE id=?",
                             [(r['id'],) for r in selected])
    fields = ('id','key','type','value','source','scope','session_id','category','importance','confidence','status','created_at','updated_at','last_accessed_at','access_count','source_ref','supersedes_key','expires_at','workspace_id','project_id','task_id','agent_id')
    result = []
    for row in selected:
        total, parts = score_parts(row)
        item = {k: row[k] for k in fields}
        item['recall_score'] = round(total, 4)
        item['recall_reasons'] = parts
        result.append(item)
    return result


def detect_conflicts(*, session_id=None, project_id=None, limit=50):
    """Record high-similarity memory pairs for human review; never auto-resolve."""
    rows = store.query_rows("SELECT key,value,embedding_json,type,category FROM memories "
                            "WHERE status='active' AND (? IS NULL OR session_id=? OR scope='global') "
                            "AND (? IS NULL OR project_id IS NULL OR project_id=?) ORDER BY id DESC LIMIT 200",
                            (session_id, session_id, project_id, project_id))
    pairs = []
    with store.connect() as conn:
        for i, left in enumerate(rows):
            if not left['embedding_json']:
                continue
            try:
                lv = json.loads(left['embedding_json'])
            except (TypeError, json.JSONDecodeError):
                continue
            for right in rows[i + 1:]:
                if left['type'] != right['type'] or left['category'] != right['category'] or not right['embedding_json']:
                    continue
                try:
                    rv = json.loads(right['embedding_json'])
                    if len(lv) != len(rv):
                        continue
                    similarity = _cosine(lv, rv)
                except (TypeError, json.JSONDecodeError):
                    continue
                if _CONFLICT_THRESHOLD <= similarity < _DUPLICATE_THRESHOLD:
                    first, second = sorted((left['key'], right['key']))
                    conn.execute("INSERT OR IGNORE INTO memory_conflicts(memory_key,candidate_key,similarity) VALUES(?,?,?)",
                                 (first, second, similarity))
                    pairs.append({'memoryKey': first, 'candidateKey': second, 'similarity': round(similarity, 4),
                                  'values': [left['value'], right['value']]})
                    if len(pairs) >= limit:
                        return pairs
    return pairs


def list_conflicts(*, session_id=None, project_id=None, status='pending', limit=50, scan=True):
    """Return stored conflict rows (optionally refresh candidates first)."""
    if scan:
        detect_conflicts(session_id=session_id, project_id=project_id, limit=limit)
    limit = max(1, min(int(limit or 50), 200))
    status = status or 'pending'
    rows = store.query_rows(
        "SELECT c.id,c.memory_key,c.candidate_key,c.similarity,c.status,c.created_at,"
        "c.resolved_at,c.resolution,"
        "a.value AS memory_value,a.type AS memory_type,a.category AS memory_category,"
        "b.value AS candidate_value,b.type AS candidate_type,b.category AS candidate_category "
        "FROM memory_conflicts c "
        "JOIN memories a ON a.key=c.memory_key "
        "JOIN memories b ON b.key=c.candidate_key "
        "WHERE c.status=? "
        "AND (? IS NULL OR a.session_id=? OR a.scope='global' OR b.session_id=? OR b.scope='global') "
        "AND (? IS NULL OR a.project_id IS NULL OR a.project_id=? OR b.project_id IS NULL OR b.project_id=?) "
        "ORDER BY c.similarity DESC, c.id DESC LIMIT ?",
        (status, session_id, session_id, session_id, project_id, project_id, project_id, limit),
    )
    return [{
        'id': row['id'],
        'memoryKey': row['memory_key'],
        'candidateKey': row['candidate_key'],
        'similarity': round(float(row['similarity']), 4),
        'status': row['status'],
        'createdAt': row['created_at'],
        'resolvedAt': row['resolved_at'],
        'resolution': row['resolution'],
        'values': [row['memory_value'], row['candidate_value']],
        'types': [row['memory_type'], row['candidate_type']],
        'categories': [row['memory_category'], row['candidate_category']],
    } for row in rows]


def resolve_conflict(conflict_id=None, *, memory_key=None, candidate_key=None,
                     resolution='keep_both', merge_value=None):
    """Human-only conflict resolution; never auto-merge without an explicit choice."""
    if resolution not in _CONFLICT_RESOLUTIONS:
        raise ValueError('无效的冲突解决方式')
    with store.connect() as conn:
        if conflict_id is not None:
            row = conn.execute(
                'SELECT * FROM memory_conflicts WHERE id=?', (int(conflict_id),),
            ).fetchone()
        elif memory_key and candidate_key:
            first, second = sorted((memory_key, candidate_key))
            row = conn.execute(
                'SELECT * FROM memory_conflicts WHERE memory_key=? AND candidate_key=?',
                (first, second),
            ).fetchone()
        else:
            raise ValueError('需要 conflictId 或 memoryKey+candidateKey')
        if row is None:
            raise ValueError('冲突记录不存在')
        if row['status'] != 'pending':
            raise ValueError('冲突已处理')
        left, right = row['memory_key'], row['candidate_key']
        if resolution == 'keep_first':
            conn.execute(
                "UPDATE memories SET status='archived',updated_at=datetime('now') WHERE key=?",
                (right,),
            )
        elif resolution == 'keep_second':
            conn.execute(
                "UPDATE memories SET status='archived',updated_at=datetime('now') WHERE key=?",
                (left,),
            )
        elif resolution == 'merge':
            text = (merge_value or '').strip()
            if not text:
                a = conn.execute('SELECT value FROM memories WHERE key=?', (left,)).fetchone()
                b = conn.execute('SELECT value FROM memories WHERE key=?', (right,)).fetchone()
                text = '；'.join(
                    part for part in ((a['value'] if a else ''), (b['value'] if b else '')) if part
                )[:1000]
            if not text:
                raise ValueError('合并内容不能为空')
            merged_key = store.new_id('memory_')
            # remember() opens its own connection; do a minimal inline write here then index.
            embedding, embedding_model = _embedding(text)
            conn.execute(
                'INSERT INTO memories(type,key,value,source,scope,session_id,category,importance,confidence,'
                'source_ref,supersedes_key,embedding_json,embedding_model,status) '
                "VALUES('user_pref',?,?,?,'global',NULL,'semantic',0.6,1.0,?,?,?,?,'active')",
                (merged_key, text, 'conflict-merge', f'conflict:{row["id"]}', left,
                 json.dumps(embedding), embedding_model),
            )
            conn.execute(
                "UPDATE memories SET status='superseded',updated_at=datetime('now') WHERE key IN (?,?)",
                (left, right),
            )
            _index_memory_vectors(conn, merged_key, text, embedding, embedding_model)
        # keep_both / dismiss: leave memories untouched, only close the conflict row.
        conn.execute(
            "UPDATE memory_conflicts SET status='resolved', resolution=?, "
            "resolved_at=datetime('now') WHERE id=?",
            (resolution, row['id']),
        )
    return {'ok': True, 'id': row['id'], 'resolution': resolution}

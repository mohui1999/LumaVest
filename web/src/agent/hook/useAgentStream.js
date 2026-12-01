import { useState, useCallback, useRef, useEffect } from 'react';
import { applyRunEvent, applyRunEvents, createRunView } from './runView.js';
import { LaspClient } from '../laspClient.js';

function laspWebSocketUrl() {
  const configured = import.meta.env.VITE_LASP_WS_URL;
  if (configured) return configured;
  const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
  return `${protocol}//${window.location.host}/api/agent/ws`;
}

/**
 * Agent stream controller.
 *
 * ``runView`` is the only client-side source of truth for the current run.
 * Live LASP events and persisted replay events are reduced through the same
 * canonical projection before being passed to the canvas.
 */
export function useAgentStream() {
  const [runView, setRunView] = useState(createRunView);
  const [turns, setTurns] = useState([]);
  const { widgets, runs, currentQuery, activity, status, error, meta, preview, phase } = runView;
  const sessionRef = useRef(null);
  const runRef = useRef(null);
  const generation = useRef(0);
  const lastRequestRef = useRef(null);
  const sequenceRef = useRef({ runId: null, sequence: 0 });
  const statusChannelRef = useRef(null);
  const laspClientRef = useRef(null);
  const laspTaskRef = useRef(null);
  const reconnectTimerRef = useRef(null);
  const reconnectAttemptRef = useRef(0);
  const mountedRef = useRef(true);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      if (reconnectTimerRef.current) window.clearTimeout(reconnectTimerRef.current);
    };
  }, []);

  const setPhase = useCallback((value) => {
    setRunView((view) => ({ ...view, phase: typeof value === 'function' ? value(view.phase) : value }));
  }, []);

  const recordCommandAck = useCallback((ack) => {
    if (!ack) return;
    setRunView((view) => ({
      ...view,
      meta: { ...(view.meta || {}), commandAck: ack },
    }));
  }, []);

  useEffect(() => {
    if (typeof window === 'undefined' || typeof window.BroadcastChannel === 'undefined') return undefined;
    const channel = new window.BroadcastChannel('lumavest-agent-runs');
    statusChannelRef.current = channel;
    channel.onmessage = ({ data }) => {
      if (!data?.runId || data.runId !== runRef.current) return;
      setRunView((view) => ({
        ...view,
        status: data.status || 'interrupted',
        phase: data.phase || data.status || 'idle',
        meta: { ...(view.meta || {}), runId: data.runId, approval: data.approval || null, resumable: data.resumable },
      }));
    };
    return () => { channel.close(); statusChannelRef.current = null; };
  }, []);

  const startTurn = useCallback((query) => {
    const nextQuery = String(query || '').trim();
    if (!nextQuery) return;
    generation.current += 1;
    if (runRef.current && laspTaskRef.current && laspClientRef.current) {
      laspClientRef.current.interrupt(laspTaskRef.current).catch(() => {});
    }
    runRef.current = null;
    if (runView.currentQuery) {
      setTurns((prev) => [...prev, {
        id: `turn-${Date.now()}-${prev.length}`,
        query: runView.currentQuery,
        widgets: runView.widgets,
        runs: runView.runs,
        activity: runView.activity,
        status: runView.status,
        phase: runView.phase,
        error: runView.error,
        meta: runView.meta,
      }]);
    }
    setRunView(createRunView({
      currentQuery: nextQuery,
      meta: sessionRef.current ? { sessionId: sessionRef.current } : null,
    }));
  }, [runView]);

  const reset = useCallback(() => {
    if (sessionRef.current && laspClientRef.current) {
      laspClientRef.current.command('session.close', {}, { sessionId: sessionRef.current }).catch(() => {});
    }
    generation.current += 1;
    laspTaskRef.current = null;
    sessionRef.current = null;
    runRef.current = null;
    setRunView(createRunView());
    setTurns([]);
  }, []);

  const abort = useCallback(({ cancel = true } = {}) => {
    if (cancel && laspClientRef.current && laspTaskRef.current) {
      laspClientRef.current.interrupt(laspTaskRef.current).catch(() => {});
    }
    generation.current += 1;
    laspTaskRef.current = null;
    setRunView((view) => ({
      ...view,
      status: view.status === 'running' ? 'cancelled' : view.status,
      phase: 'cancelled',
    }));
  }, []);

  const selectSession = useCallback((sessionId) => {
    sessionRef.current = sessionId || null;
    runRef.current = null;
    setRunView(createRunView({ meta: sessionId ? { sessionId } : null }));
    setTurns([]);
  }, []);

  const bindSession = useCallback((sessionId) => {
    sessionRef.current = sessionId || null;
    setRunView((view) => ({ ...view, meta: { ...(view.meta || {}), sessionId: sessionId || null } }));
  }, []);

  const recordCompletedTurn = useCallback(({ query, reply, capability = 'chat', runId = null, sessionId = null }) => {
    const text = String(reply || '').trim();
    if (!text) return;
    const resolvedSessionId = sessionId || sessionRef.current;
    if (resolvedSessionId) sessionRef.current = resolvedSessionId;
    const turnId = `${runId || 'turn'}-${Date.now()}`;
    const widget = {
      id: 'conversation-reply', type: 'NoteBlock', version: '1.0', agent: 'host',
      topicKey: 'conversation-reply', title: '助手',
      layout: { zone: 'hero', span: 12, order: 0 }, state: 'ready',
      data: { text, capability },
    };
    setTurns((prev) => [...prev, {
      id: turnId, query, widgets: [widget], runs: [],
      activity: [{ id: `${turnId}-finalized`, event: 'run.finalized', text: '结果已就绪', state: 'run.finalized', phase: 'completed', status: 'completed' }],
      status: 'done', phase: 'completed', error: null,
      meta: { sessionId: resolvedSessionId, runId, capability, finalized: true },
    }]);
    setRunView(createRunView({
      meta: { sessionId: resolvedSessionId, runId, capability, finalized: true },
      status: 'done', phase: 'completed',
    }));
  }, []);

  const handleEvent = useCallback((event, data, streamSession = null) => {
    if (streamSession && streamSession !== sessionRef.current) return;

    const eventRunId = data.runId || null;
    const sequence = Number(data.sequence);
    if (Number.isInteger(sequence) && sequence > 0) {
      if (sequenceRef.current.runId !== eventRunId) sequenceRef.current = { runId: eventRunId, sequence: 0 };
      if (sequence <= sequenceRef.current.sequence) return;
      sequenceRef.current.sequence = sequence;
    }
    setRunView((view) => applyRunEvent(view, event, data, sequence));
    // Ingest: LLM recognition pauses with a previewId. If the event only carried
    // the id, load the full preview so the confirm UI can call the write path.
    const previewId = data.previewId || data.preview?.id;
    if (
      previewId
      && !data.preview
      && (event === 'workflow.node.paused' || event === 'ingest.preview.ready')
    ) {
      fetch(`/api/agent/previews/${encodeURIComponent(previewId)}`)
        .then((response) => (response.ok ? response.json() : null))
        .then((loaded) => {
          if (!loaded || !mountedRef.current) return;
          setRunView((view) => (
            view.meta?.previewId === previewId || !view.preview
              ? { ...view, preview: loaded, meta: { ...(view.meta || {}), previewId } }
              : view
          ));
        })
        .catch(() => {});
    }
    if (event === 'session.start' || event === 'run.end' || event === 'run.finalized') {
      window.dispatchEvent(new CustomEvent('agent-session-changed'));
    }
    if (event === 'session.start') sessionRef.current = data.sessionId;
    if (event === 'run.start') runRef.current = data.runId;
  }, []);

  const handleLaspMessage = useCallback((message) => {
    const taskId = message?.taskId || message?.payload?.taskId;
    if (laspTaskRef.current && taskId && taskId !== laspTaskRef.current) return;
    let event = message?.eventType
      || (message?.messageType === 'server_request' && message?.requestType === 'approval'
        ? 'approval.request' : null);
    const data = {
      ...(message?.payload || {}),
      ...(message?.item?.payload || {}),
      sequence: message?.sequence || message?.payload?.sequence,
      taskId,
      sessionId: message?.sessionId || message?.payload?.sessionId,
      requestId: message?.requestId || message?.payload?.requestId,
      itemId: message?.itemId || message?.item_id || message?.payload?.itemId
        || message?.payload?.item_id || message?.item?.itemId || message?.item?.item_id,
      runId: message?.runId || message?.payload?.runId || message?.item?.runId,
    };
    if (event === 'approval.requested') event = 'approval.request';
    if (event) handleEvent(event, data, sessionRef.current);
  }, [handleEvent]);

  useEffect(() => {
    if (typeof window === 'undefined') return undefined;
    const client = new LaspClient({ url: laspWebSocketUrl() });
    laspClientRef.current = client;
    const removeEventListener = client.on('event', handleLaspMessage);
    const removeRequestListener = client.on('server_request', handleLaspMessage);
    const scheduleReconnect = () => {
      if (!mountedRef.current || !laspTaskRef.current || reconnectTimerRef.current) return;
      const attempt = reconnectAttemptRef.current;
      const delay = Math.min(1000 * (2 ** Math.min(attempt, 4)), 15000);
      reconnectTimerRef.current = window.setTimeout(async () => {
        reconnectTimerRef.current = null;
        reconnectAttemptRef.current += 1;
        try {
          await client.connect();
          await recover({ taskId: laspTaskRef.current });
          reconnectAttemptRef.current = 0;
        } catch {
          scheduleReconnect();
        }
      }, delay);
    };
    const removeStateListener = client.on('state', (state) => {
      if (state === 'open') reconnectAttemptRef.current = 0;
      if (state === 'closed') {
        setRunView((view) => ({
          ...view,
          meta: { ...(view.meta || {}), connection: 'closed', reconnecting: Boolean(laspTaskRef.current) },
        }));
        scheduleReconnect();
      }
    });
    const recover = async ({ taskId }) => {
      if (!taskId || !mountedRef.current) return;
      setRunView((view) => ({
        ...view,
        status: 'resyncing',
        phase: 'resyncing',
        meta: { ...(view.meta || {}), taskId, resyncing: true, connection: 'resyncing' },
      }));
      try {
        const response = await client.resyncTask(taskId);
        await client.subscribe(taskId);
        const task = response.task;
        if (task) {
          handleEvent('task.status_changed', {
            ...task, taskId: task.taskId || taskId,
          }, sessionRef.current);
        }
        setRunView((view) => ({
          ...view,
          meta: { ...(view.meta || {}), taskId, resyncing: false, connection: 'open' },
        }));
      } catch (nextError) {
        setRunView((view) => ({
          ...view,
          status: 'error',
          phase: 'failed',
          error: { stage: 'resync', message: nextError.message || '事件恢复失败', recoverable: true },
          meta: { ...(view.meta || {}), taskId, resyncing: false, connection: 'error' },
        }));
      }
    };
    const removeGapListener = client.on('gap', recover);
    const removeErrorListener = client.on('error', (nextError) => {
      setRunView((view) => ({
        ...view,
        error: { stage: 'protocol', message: nextError.message || 'LASP 连接失败', recoverable: true },
      }));
    });
    return () => {
      removeEventListener();
      removeRequestListener();
      removeStateListener();
      removeGapListener();
      removeErrorListener();
      if (reconnectTimerRef.current) window.clearTimeout(reconnectTimerRef.current);
      reconnectTimerRef.current = null;
      client.close();
      laspClientRef.current = null;
    };
  }, [handleEvent, handleLaspMessage]);

  const ask = useCallback(async (query, selectedAgents = [], options = {}) => {
    if (!query && !options.images?.length && !options.resumeRunId) return;
    const streamSession = sessionRef.current;
    sequenceRef.current = { runId: null, sequence: 0 };
    lastRequestRef.current = { query, selectedAgents, options };
    setRunView((view) => ({ ...view, status: 'running', phase: 'executing', error: null, preview: null }));
    try {
      const client = laspClientRef.current;
      if (!client) throw new Error('LASP 客户端尚未初始化');
      await client.initialize({
        events: true, serverRequests: true, resume: true, transport: 'websocket',
      });
      const session = await client.openSession({
        sessionId: sessionRef.current || undefined,
        title: String(query || '新投研任务').split('\n')[0].slice(0, 120),
      });
      sessionRef.current = session.ack.payload.session.sessionId;
      const response = await client.submit({
        query,
        selectedAgents,
        images: options.images || [],
        ...options,
      });
      const task = response.ack.payload.task;
      laspTaskRef.current = task.taskId;
      runRef.current = task.runId || task.taskId;
      if (task.sessionId) sessionRef.current = task.sessionId;
      await client.subscribe(task.taskId);
    } catch (e) {
      if ((!streamSession || streamSession === sessionRef.current)) {
        setRunView((view) => ({ ...view, status: 'error', error: { stage: 'stream', message: e.message || '无法连接本地服务', recoverable: true } }));
      }
    }
  }, []);

  const respondApproval = useCallback(async (requestId, decision, reason) => {
    if (!laspClientRef.current || !laspTaskRef.current) {
      throw new Error('当前运行没有可用的 LASP 审批上下文');
    }
    return laspClientRef.current.respondApproval(
      requestId,
      decision,
      { reason, taskId: laspTaskRef.current },
    );
  }, []);

  const retry = useCallback(() => {
    const request = lastRequestRef.current;
    if (!request) return;
    setPhase('executing');
    return ask(request.query, request.selectedAgents, request.options);
  }, [ask, setPhase]);

  const replay = useCallback(async (id) => {
    abort({ cancel: false });
    const ticket = generation.current;
    const response = await fetch(`/api/agent/runs/${encodeURIComponent(id)}/replay`);
    if (!response.ok) throw new Error('读取历史失败');
    const record = await response.json();
    if (ticket !== generation.current) return;
    sessionRef.current = record.sessionId;
    const replayView = applyRunEvents(createRunView({ currentQuery: record.query || '历史运行' }), record.items || []);
    setRunView({
      ...replayView,
      currentQuery: record.query || '历史运行',
      phase: record.phase || replayView.phase,
      status: record.status || replayView.status,
      meta: {
        ...(replayView.meta || {}), runId: id, sessionId: record.sessionId,
        resumable: record.resumable, executionReplay: record.executionReplay,
      },
    });
    setTurns([]);
    runRef.current = id;
  }, [abort]);

  const refreshRunStatus = useCallback(async (id) => {
    if (!id) return;
    const response = await fetch(`/api/agent/runs/${encodeURIComponent(id)}/replay`, { cache: 'no-store' });
    if (!response.ok || runRef.current !== id) return;
    const record = await response.json();
    setRunView((view) => ({
      ...view,
      status: record.status || 'interrupted',
      phase: record.phase || record.status || 'idle',
      meta: { ...(view.meta || {}), runId: id, approval: record.approval || null, resumable: record.resumable },
    }));
    statusChannelRef.current?.postMessage({
      runId: id, status: record.status, phase: record.phase,
      approval: record.approval || null, resumable: record.resumable,
    });
  }, []);

  const replaySession = useCallback(async (sessionId) => {
    abort({ cancel: false });
    const response = await fetch(`/api/agent/sessions/${encodeURIComponent(sessionId)}/replay`);
    if (!response.ok) throw new Error('读取会话历史失败');
    const payload = await response.json();
    const history = (payload.runs || []).map((record, index) => {
      const uniqueEvents = [];
      const seenSequences = new Set();
      for (const item of record.items || []) {
        const sequence = Number(item.sequence);
        if (Number.isInteger(sequence) && sequence > 0) {
          if (seenSequences.has(sequence)) continue;
          seenSequences.add(sequence);
        }
        uniqueEvents.push(item);
      }
      const projected = applyRunEvents(createRunView(), uniqueEvents);
      return {
        id: `${record.runId}-${index}`, query: record.query, widgets: record.widgets || projected.widgets,
        runs: projected.runs.map((run) => ({ ...run, status: run.status === 'pending' ? 'done' : run.status })),
        activity: projected.activity, status: record.status, phase: record.phase,
        error: record.error ? { message: record.error, recoverable: true } : projected.error,
        meta: {
          sessionId, runId: record.runId, resumable: record.resumable,
          finalized: uniqueEvents.some((item) => (item.payload?.event || item.event) === 'run.finalized'),
          executionReplay: record.executionReplay,
        },
      };
    });
    sessionRef.current = sessionId;
    runRef.current = null;
    setTurns(history);
    setRunView(createRunView({ meta: { sessionId } }));
  }, [abort]);

  return {
    widgets, runs, turns, currentQuery, activity, status, phase, error, meta, preview,
    ask, retry, reset, abort, replay, replaySession, refreshRunStatus, respondApproval,
    selectSession, bindSession, recordCompletedTurn, startTurn, setPhase, recordCommandAck,
  };
}

/**
 * Canonical client projection of one Agent run.
 *
 * SSE and replay both pass through this reducer. Components consume the
 * resulting snapshot; they do not infer lifecycle state from individual
 * events themselves.
 */

export const createRunView = (overrides = {}) => ({
  widgets: [],
  runs: [],
  currentQuery: '',
  activity: [],
  status: 'idle',
  error: null,
  meta: null,
  preview: null,
  phase: 'idle',
  ...overrides,
});

const setByPath = (obj, path, value) => {
  if (!path) return value;
  const keys = String(path).split('.');
  const root = Array.isArray(obj) ? [...obj] : { ...obj };
  let cur = root;
  for (let i = 0; i < keys.length - 1; i += 1) {
    const key = keys[i];
    cur[key] = cur[key] && typeof cur[key] === 'object' ? { ...cur[key] } : {};
    cur = cur[key];
  }
  cur[keys[keys.length - 1]] = value;
  return root;
};

export const eventItemStatus = (event) => {
  if (event.endsWith('.failed') || event === 'run.error' || event === 'run.timeout') return 'failed';
  if (event.endsWith('.completed') || event === 'run.end' || event === 'run.finalized' || event === 'tool.result') return 'completed';
  if (event.endsWith('.started') || event.endsWith('.start') || event === 'tool.call') return 'started';
  return 'updated';
};

const activityText = (event, data) => ({
  'session.start': '已建立本地会话',
  'intent.start': '正在识别任务意图',
  'intent.end': data.capability ? `意图识别完成：${data.capability}` : '意图识别完成',
  'route.decide': '已确定任务路由',
  'clarify.request': '需要补充信息',
  'run.start': 'Agent 任务已启动',
  'agent.spawn': data.name ? `已启动：${data.name}` : '已启动分析 Agent',
  'agent.status': data.name ? `${data.name}：${data.status || '状态更新'}` : 'Agent 状态更新',
  'debate.round': `第 ${data.round || ''} 轮多空辩论`,
  'risk.verdict': '风险判断已更新',
  'run.verdict': '分析结论已形成',
  'run.end': '本轮任务结束',
  'run.finalized': '结果已就绪',
  'run.cancelled': '任务已停止',
  'run.timeout': '任务执行超时',
  'run.error': '任务执行失败',
  'connection.resync_required': '事件缺口，正在恢复最新状态',
  'task.resumed': '任务已恢复执行',
  'approval.resolved': '审批状态已更新',
  'planner.action': data.name ? `Planner 选择：${data.name}` : 'Planner 已选择执行动作',
  'workflow.node.completed': data.node ? `完成节点：${data.node}` : 'workflow 节点完成',
  'workflow.node.paused': data.node ? `等待节点确认：${data.node}` : 'workflow 等待确认',
  'workflow.node.failed': data.node ? `节点失败：${data.node}` : 'workflow 节点失败',
  'ingest.preview.ready': 'LLM 已识别录入预览，请核对后确认写入',
  'tool.call': data.tool ? `调用工具：${data.tool}` : '开始调用工具',
  'tool.result': data.ok === false ? '工具调用失败' : '工具调用完成',
  'approval.request': '等待用户确认',
}[event]);

const noticeWidget = (id, title, text, state = 'ready') => ({
  id, type: 'NoteBlock', version: '1.0', agent: 'host', topicKey: id, title,
  layout: { zone: 'hero', span: 12, order: 0 }, state,
  data: { text: String(text || '') },
});

const withNotice = (widgets, id, title, text, state) => [
  noticeWidget(id, title, text, state),
  ...widgets.filter((item) => item.id !== id),
];

/** Apply one normalized event to the canonical RunView snapshot. */
export function applyRunEvent(view, event, data = {}, sequence = null) {
  const activityLabel = activityText(event, data);
  const itemId = data.itemId || data.item_id || data.item?.itemId || data.item?.item_id || null;
  const eventSequence = sequence || data.sequence || data.eventSeq || data.event_seq || null;
  let next = {
    ...view,
    meta: view.meta ? { ...view.meta } : null,
    activity: activityLabel ? [...view.activity, {
      id: `${event}-${eventSequence || itemId || Date.now()}-${view.activity.length}`,
      event, text: activityLabel, state: event.startsWith('run.') ? event : 'ready',
      phase: data.phase, itemType: data.itemType, itemId, sequence: eventSequence,
      status: eventItemStatus(event),
    }] : view.activity,
  };
  next.meta = {
    ...(next.meta || {}),
    ...(eventSequence !== null ? { last_event_seq: eventSequence } : {}),
    ...(itemId ? { last_item_id: itemId } : {}),
    ...(data.runId ? { runId: data.runId } : {}),
    ...(data.taskId ? { taskId: data.taskId } : {}),
  };

  switch (event) {
    case 'session.start':
      next.meta = { ...(next.meta || {}), sessionId: data.sessionId };
      break;
    case 'route.decide':
      next.meta = { ...(next.meta || {}), route: data };
      break;
    case 'intent.start':
      next.phase = 'recognizing';
      next.meta = { ...(next.meta || {}), phase: 'recognizing' };
      break;
    case 'intent.end':
      next.phase = data.capability === 'analyze' ? 'planning' : data.capability;
      next.meta = { ...(next.meta || {}), phase: next.phase };
      break;
    case 'agent.selection':
      next.phase = 'executing';
      next.meta = { ...(next.meta || {}), phase: 'executing', selectedAgents: data.agents || [] };
      break;
    case 'round.start':
      next.meta = { ...(next.meta || {}), phase: 'round', activeRound: data };
      break;
    case 'round.end':
      next.meta = { ...(next.meta || {}), phase: 'executing', lastRound: data };
      break;
    case 'finalize.start':
      next.phase = 'finalizing';
      next.meta = { ...(next.meta || {}), phase: 'finalizing' };
      break;
    case 'finalize.end':
      next.phase = 'completed';
      next.meta = { ...(next.meta || {}), phase: 'completed' };
      break;
    case 'clarify.request':
      next.phase = 'clarifying';
      next.status = 'clarify';
      next.meta = { ...(next.meta || {}), question: data.question };
      next.widgets = withNotice(next.widgets, 'runtime-notice', '需要补充信息', data.question, 'waiting');
      break;
    case 'workflow.node.paused':
      next.phase = 'awaiting_confirmation';
      next.status = 'awaiting_confirmation';
      next.meta = {
        ...(next.meta || {}),
        workflow: data.workflow,
        currentNode: data.node,
        previewId: data.previewId || data.preview?.id || next.meta?.previewId,
      };
      if (data.preview && typeof data.preview === 'object') {
        next.preview = data.preview;
      }
      break;
    case 'ingest.preview.ready':
      next.phase = 'awaiting_confirmation';
      next.status = 'awaiting_confirmation';
      next.meta = {
        ...(next.meta || {}),
        previewId: data.previewId || data.preview?.id || next.meta?.previewId,
      };
      if (data.preview && typeof data.preview === 'object') {
        next.preview = data.preview;
      }
      break;
    case 'workflow.node.completed':
      next.meta = { ...(next.meta || {}), workflow: data.workflow, currentNode: data.node };
      break;
    case 'workflow.node.failed':
      next.phase = 'failed';
      next.status = 'error';
      next.error = data;
      next.widgets = withNotice(next.widgets, 'runtime-notice', '节点执行失败', data.message, 'error');
      break;
    case 'planner.action':
      next.phase = 'executing';
      next.meta = { ...(next.meta || {}), phase: 'executing', action: data, lastAction: data };
      break;
    case 'tool.call':
      next.meta = { ...(next.meta || {}), lastToolEvent: data };
      break;
    case 'tool.result':
      next.meta = { ...(next.meta || {}), lastToolEvent: data };
      if (data.tool === 'builtin:web.search' && data.data) {
        next.widgets = [{
          id: 'web-search-results', type: 'WebSearchResults', version: '1.0', agent: 'host',
          topicKey: 'web-search-results', title: `互联网搜索：${data.data.query || ''}`,
          layout: { zone: 'hero', span: 12, order: 0 }, state: 'ready', data: data.data,
        }, ...next.widgets.filter((item) => item.id !== 'web-search-results')];
      }
      if (data.tool === 'builtin:market.quote' && data.data?.rows) {
        next.widgets = [{
          id: 'global-market', type: 'MarketOverview', version: '1.0', agent: 'macro',
          topicKey: 'global-market', title: '实时行情',
          layout: { zone: 'hero', span: 12, order: 0 }, state: 'ready',
          data: { rows: data.data.rows, requested: data.data.requested, note: data.data.note },
        }, ...next.widgets.filter((item) => item.id !== 'global-market')];
      }
      break;
    case 'approval.request':
      next.phase = 'awaiting_confirmation';
      next.status = 'awaiting_user';
      next.meta = { ...(next.meta || {}), approval: data };
      next.widgets = withNotice(next.widgets, 'runtime-notice', '需要确认', data.question, 'waiting');
      break;
    case 'approval.resolved':
      next.meta = { ...(next.meta || {}), approval: null, approvalResolution: data };
      if (data.status === 'rejected' || data.decision === 'rejected') {
        next.status = 'error';
        next.phase = 'failed';
      } else if (data.status === 'approved' || data.decision === 'approved') {
        next.status = 'running';
        next.phase = 'executing';
      }
      break;
    case 'task.resumed':
      next.status = 'running';
      next.phase = 'executing';
      next.meta = { ...(next.meta || {}), resumable: false, resumed: true };
      break;
    case 'connection.resync_required':
      next.widgets = [];
      next.runs = [];
      next.activity = [];
      next.status = 'resyncing';
      next.phase = 'resyncing';
      next.meta = { ...(next.meta || {}), resyncing: true, resyncReason: data.reason || 'event_cursor_gap' };
      break;
    case 'task.status_changed':
      next.status = data.status || next.status;
      if (data.status === 'cancelled') next.phase = 'cancelled';
      else if (data.status === 'failed' || data.status === 'error') next.phase = 'failed';
      else if (data.status === 'completed' || data.status === 'done') next.phase = 'completed';
      else if (data.status === 'awaiting_confirmation' || data.status === 'awaiting_user') next.phase = 'awaiting_confirmation';
      else if (data.status === 'resume_blocked') next.phase = 'blocked';
      else if (data.status === 'running') next.phase = 'executing';
      break;
    case 'run.start':
      next.phase = 'executing';
      next.status = 'running';
      next.error = null;
      next.meta = { ...(next.meta || {}), runId: data.runId, intent: data.intent, scope: data.scope };
      next.runs = [];
      break;
    case 'agent.spawn':
      next.runs = [
        ...next.runs.filter((run) => run.agentId !== data.agentId),
        { agentId: data.agentId, name: data.name, color: data.color, order: data.order, status: 'pending', elapsedMs: 0 },
      ];
      break;
    case 'agent.status':
      next.runs = next.runs.map((run) => (run.agentId === data.agentId
        ? { ...run, status: data.status, elapsedMs: data.elapsedMs ?? run.elapsedMs }
        : run));
      break;
    case 'widget.emit': {
      const widget = data.widget;
      if (!widget?.id) break;
      const index = next.widgets.findIndex((item) => item.id === widget.id);
      if (index < 0) next.widgets = [...next.widgets, widget];
      else next.widgets = next.widgets.map((item, itemIndex) => itemIndex === index ? { ...item, ...widget } : item);
      break;
    }
    case 'widget.patch':
      next.widgets = next.widgets.map((widget) => widget.id !== data.id ? widget : {
        ...widget,
        data: setByPath(widget.data || {}, data.dataPath, data.value),
        state: data.state || widget.state,
      });
      break;
    case 'debate.round': {
      const widget = {
        id: `debate-${data.round}`, type: 'DebateStage', version: '1.0', agent: 'host', topicKey: 'debate',
        title: `第 ${data.round} 轮辩论`, layout: { zone: 'main', span: 12, order: 50, collapsible: true }, state: 'ready',
        data: { round: data.round, bullPoints: data.bull, bearPoints: data.bear, hostNote: data.hostNote },
      };
      const index = next.widgets.findIndex((item) => item.id === widget.id);
      next.widgets = index < 0 ? [...next.widgets, widget] : next.widgets.map((item, itemIndex) => itemIndex === index ? widget : item);
      break;
    }
    case 'risk.verdict':
      next.meta = { ...(next.meta || {}), risk: [...(next.meta?.risk || []), data] };
      break;
    case 'run.verdict':
      next.phase = 'completed';
      next.meta = { ...(next.meta || {}), verdict: data };
      break;
    case 'run.end':
      next.status = data.status || 'done';
      if (next.status === 'done') next.phase = 'completed';
      next.meta = { ...(next.meta || {}), cost: data };
      next.meta.resyncing = false;
      break;
    case 'run.finalized':
      if (data.resultReady !== false) next.phase = 'completed';
      next.meta = {
        ...(next.meta || {}),
        finalized: true,
        resultReady: data.resultReady !== false,
        followups: Array.isArray(data.followups) ? data.followups : (next.meta?.followups || []),
        capability: data.capability || next.meta?.capability || '',
        symbols: Array.isArray(data.symbols) ? data.symbols : (next.meta?.symbols || []),
      };
      next.meta.resyncing = false;
      break;
    case 'run.cancelled':
      next.phase = 'cancelled';
      next.status = data.status || 'cancelled';
      next.error = data;
      next.widgets = withNotice(next.widgets, 'runtime-notice', '任务已停止', data.message, 'error');
      break;
    case 'run.timeout':
      next.phase = 'failed';
      next.status = data.status || 'error';
      next.error = data;
      next.widgets = withNotice(next.widgets, 'runtime-notice', '任务超时', data.message, 'error');
      break;
    case 'run.error':
      next.phase = 'failed';
      next.status = data.status || 'error';
      next.error = data;
      next.widgets = withNotice(next.widgets, 'runtime-notice', '任务执行失败', data.message, 'error');
      break;
    default:
      break;
  }
  return next;
}

export function applyRunEvents(view, events = []) {
  return events.reduce((current, item) => {
    const payload = item?.payload || item?.data || {};
    const event = payload.event || item?.event || item?.eventType || 'message';
    const normalized = {
      ...payload,
      ...(item?.taskId ? { taskId: item.taskId } : {}),
      ...(item?.sessionId ? { sessionId: item.sessionId } : {}),
      ...(item?.runId ? { runId: item.runId } : {}),
      ...(item?.itemId || item?.item_id ? { itemId: item.itemId || item.item_id } : {}),
    };
    return applyRunEvent(
      current,
      event,
      normalized,
      item?.sequence || item?.eventSeq || item?.event_seq || payload.sequence,
    );
  }, view);
}

/**
 * Browser client for the LumaVest Agent Session Protocol (LASP).
 *
 * The client deliberately has no React dependency.  It owns WebSocket
 * framing, command response batches and task cursors; UI code can subscribe
 * to the emitted protocol messages without reimplementing the wire contract.
 */

export const LASP_VERSION = 'lasp/1';

function createId(prefix) {
  const uuid = globalThis.crypto?.randomUUID?.();
  if (uuid) return `${prefix}-${uuid}`;
  return `${prefix}-${Date.now().toString(36)}-${Math.random().toString(36).slice(2)}`;
}

function asObject(value, label) {
  if (!value || typeof value !== 'object' || Array.isArray(value)) {
    throw new LaspProtocolError(`${label} must be an object`);
  }
  return value;
}

function parseMessage(value) {
  if (typeof value !== 'string') {
    throw new LaspProtocolError('LASP WebSocket message must be text');
  }
  let message;
  try {
    message = JSON.parse(value);
  } catch (error) {
    throw new LaspProtocolError(`invalid LASP JSON: ${error.message}`);
  }
  asObject(message, 'LASP message');
  if (!['command', 'ack', 'event', 'server_request'].includes(message.messageType)) {
    throw new LaspProtocolError('unsupported LASP messageType');
  }
  if (!message.messageId || !message.protocolVersion) {
    throw new LaspProtocolError('LASP messageId and protocolVersion are required');
  }
  if (!message.payload || typeof message.payload !== 'object' || Array.isArray(message.payload)) {
    throw new LaspProtocolError('LASP payload must be an object');
  }
  return message;
}

function makeCommand(command, payload, { sessionId, taskId, commandId } = {}) {
  const message = {
    messageType: 'command',
    messageId: createId('msg'),
    protocolVersion: LASP_VERSION,
    commandId: commandId || createId('cmd'),
    command,
    payload: payload || {},
  };
  if (sessionId) message.sessionId = sessionId;
  if (taskId) message.taskId = taskId;
  return message;
}

function responseCount(message) {
  const count = message.payload?.responseCount ?? 1;
  if (!Number.isInteger(count) || count < 1) {
    throw new LaspProtocolError('LASP ack responseCount must be a positive integer');
  }
  return count;
}

function integerOrNull(value) {
  return Number.isInteger(value) && value >= 0 ? value : null;
}

function itemIdOf(message) {
  const item = message?.item || message?.payload?.item;
  return message?.itemId
    || message?.item_id
    || message?.payload?.itemId
    || message?.payload?.item_id
    || item?.itemId
    || item?.item_id
    || item?.id
    || null;
}

function eventSequenceOf(message) {
  return integerOrNull(message?.sequence)
    ?? integerOrNull(message?.eventSeq)
    ?? integerOrNull(message?.event_seq)
    ?? integerOrNull(message?.payload?.sequence)
    ?? integerOrNull(message?.payload?.eventSeq)
    ?? integerOrNull(message?.payload?.event_seq)
    ?? integerOrNull(message?.item?.sequence)
    ?? integerOrNull(message?.payload?.item?.sequence);
}

function runIdOf(message) {
  return message?.runId
    || message?.payload?.runId
    || message?.item?.runId
    || message?.payload?.item?.runId
    || null;
}

function cursorFromTask(task = {}, previous = {}) {
  return {
    last_event_seq: integerOrNull(task.eventCursor ?? task.lastEventSeq ?? task.last_event_seq)
      ?? previous.last_event_seq
      ?? 0,
    last_item_id: task.lastItemId || task.last_item_id || previous.last_item_id || null,
    run_id: task.runId || previous.run_id || null,
  };
}

export class LaspProtocolError extends Error {
  constructor(message) {
    super(message);
    this.name = 'LaspProtocolError';
  }
}

export class LaspClientError extends Error {
  constructor(message, response) {
    super(message);
    this.name = 'LaspClientError';
    this.response = response;
    this.ack = response?.ack || null;
    this.code = response?.ack?.error?.code || 'command_rejected';
  }
}

export class LaspResyncRequired extends LaspClientError {
  constructor(message, response) {
    super(message, response);
    this.name = 'LaspResyncRequired';
  }
}

/**
 * A small evented WebSocket client.  `webSocketFactory` is injectable so the
 * same class works with the browser WebSocket and deterministic tests.
 */
export class LaspClient {
  constructor({
    url,
    protocols,
    webSocketFactory = (address, selectedProtocols) => (
      new globalThis.WebSocket(address, selectedProtocols)
    ),
  } = {}) {
    if (!url) throw new LaspProtocolError('WebSocket URL is required');
    this.url = url;
    this.protocols = protocols;
    this.webSocketFactory = webSocketFactory;
    this.socket = null;
    this.connectPromise = null;
    this.pending = new Map();
    this.batchOwner = null;
    this.listeners = new Map();
    this.sessionId = null;
    this.taskCursors = new Map();
    this.blockedTasks = new Set();
    this.silentDelivery = 0;
    this.serverCapabilities = {};
  }

  on(type, listener) {
    if (typeof listener !== 'function') throw new LaspProtocolError('listener must be a function');
    const listeners = this.listeners.get(type) || new Set();
    listeners.add(listener);
    this.listeners.set(type, listeners);
    return () => listeners.delete(listener);
  }

  _emit(type, value) {
    for (const listener of this.listeners.get(type) || []) listener(value);
    if (type !== 'message') {
      for (const listener of this.listeners.get('message') || []) listener(value);
    }
  }

  connect() {
    if (this.socket?.readyState === 1) return Promise.resolve(this);
    if (this.connectPromise) return this.connectPromise;
    this.connectPromise = new Promise((resolve, reject) => {
      let socket;
      try {
        socket = this.webSocketFactory(this.url, this.protocols);
      } catch (error) {
        this.connectPromise = null;
        reject(error);
        return;
      }
      this.socket = socket;
      const on = (event, handler) => {
        if (typeof socket.addEventListener === 'function') socket.addEventListener(event, handler);
        else socket[`on${event}`] = handler;
      };
      on('open', () => {
        this.connectPromise = null;
        this._emit('state', 'open');
        resolve(this);
      });
      on('message', (event) => {
        this._handleMessage(event?.data ?? event);
      });
      on('error', (event) => {
        const error = event instanceof Error ? event : new LaspProtocolError('LASP WebSocket error');
        this._emit('error', error);
        if (this.connectPromise) {
          this.connectPromise = null;
          reject(error);
        }
      });
      on('close', () => {
        this.connectPromise = null;
        this.socket = null;
        const error = new LaspProtocolError('LASP WebSocket closed');
        for (const pending of this.pending.values()) pending.reject(error);
        this.pending.clear();
        this.batchOwner = null;
        this._emit('state', 'closed');
      });
    });
    return this.connectPromise;
  }

  close(code, reason) {
    this.socket?.close(code, reason);
  }

  async command(command, payload = {}, options = {}) {
    await this.connect();
    if (!this.socket || this.socket.readyState !== 1) {
      throw new LaspProtocolError('LASP WebSocket is not open');
    }
    const envelope = makeCommand(command, payload, {
      ...options,
      sessionId: options.sessionId || this.sessionId,
    });
    const responsePromise = new Promise((resolve, reject) => {
      this.pending.set(envelope.commandId, {
        resolve, reject, messages: [], silentDelivery: options.silentDelivery === true,
      });
    });
    try {
      this.socket.send(JSON.stringify(envelope));
    } catch (error) {
      this.pending.delete(envelope.commandId);
      throw error;
    }
    const messages = await responsePromise;
    const response = { command: envelope, messages, get ack() {
      return messages.find((message) => message.messageType === 'ack');
    }, get events() {
      return messages.filter((message) => message.messageType === 'event');
    }, get serverRequests() {
      return messages.filter((message) => message.messageType === 'server_request');
    } };
    if (response.ack?.payload?.status === 'rejected' || response.ack?.error) {
      throw new LaspClientError(
        response.ack.error?.message || 'App Server command rejected',
        response,
      );
    }
    return response;
  }

  async initialize(capabilities = {}) {
    const response = await this.command('initialize', { capabilities });
    this.serverCapabilities = response.ack?.payload?.capabilities || {};
    return response;
  }

  async openSession({ sessionId, title = '', workspaceId = '', metadata = {} } = {}) {
    const response = await this.command('session.open', {
      sessionId, title, workspaceId, metadata,
    }, { sessionId });
    this.sessionId = response.ack.payload.session.sessionId;
    return response;
  }

  async resumeSession(sessionId = this.sessionId) {
    const response = await this.command('session.resume', {}, { sessionId });
    this.sessionId = response.ack.payload.session.sessionId;
    return response;
  }

  async archiveSession(sessionId = this.sessionId) {
    return this.command('session.archive', {}, { sessionId });
  }

  async cloneSession({ sessionId = this.sessionId, title = '', metadata = {}, useClone = false } = {}) {
    const response = await this.command('session.clone', { title, metadata }, { sessionId });
    if (useClone) this.sessionId = response.ack.payload.session.sessionId;
    return response;
  }

  async submit(payload) {
    const response = await this.command('task.submit', payload);
    const task = response.ack.payload.task;
    this.taskCursors.set(task.taskId, cursorFromTask(task, this.taskCursors.get(task.taskId)));
    return response;
  }

  cursor(taskId) {
    const cursor = this.taskCursors.get(taskId) || {};
    return {
      last_event_seq: cursor.last_event_seq || 0,
      last_item_id: cursor.last_item_id || null,
      run_id: cursor.run_id || null,
    };
  }

  async getTask(taskId) {
    const response = await this.command('task.get', {}, { taskId });
    const task = response.ack?.payload?.task || {};
    if (taskId) this.taskCursors.set(taskId, cursorFromTask(task, this.taskCursors.get(taskId)));
    return response;
  }

  async resumeTask(taskId, reason = 'client_resume') {
    const response = await this.command('task.resume', { reason }, { taskId });
    const task = response.ack?.payload?.task || {};
    if (taskId) this.taskCursors.set(taskId, cursorFromTask(task, this.taskCursors.get(taskId)));
    return response;
  }

  async findTask(sessionId, identity) {
    const response = await this.resumeSession(sessionId);
    const tasks = response.ack?.payload?.tasks || [];
    return tasks.find((task) => task.taskId === identity || task.runId === identity) || null;
  }

  async steer(taskId, message) {
    return this.command('task.steer', { message }, { taskId });
  }

  async interrupt(taskId, reason = 'user_request') {
    return this.command('task.interrupt', { reason }, { taskId });
  }

  async respondApproval(requestId, decision, { reason, taskId } = {}) {
    return this.command('approval.respond', {
      requestId, decision, ...(reason === undefined ? {} : { reason }),
    }, { taskId });
  }

  async subscribe(taskId, afterSequenceOrOptions = undefined) {
    const cursor = this.cursor(taskId);
    const options = typeof afterSequenceOrOptions === 'object'
      ? afterSequenceOrOptions || {} : { afterSequence: afterSequenceOrOptions };
    const afterSequence = Number.isInteger(options.afterSequence)
      ? options.afterSequence : cursor.last_event_seq;
    const response = await this.command(
      'task.events.subscribe', {
        afterSequence,
        lastEventSeq: cursor.last_event_seq,
        lastItemId: cursor.last_item_id,
        runId: cursor.run_id,
      }, { taskId },
    );
    if (response.ack?.payload?.resyncRequired) {
      throw new LaspResyncRequired('event cursor requires resync', response);
    }
    this._advanceCursor(taskId, response.ack?.payload?.nextSequence, cursor.run_id);
    return response;
  }

  async replayTask(taskId, { afterSequence, silent = false } = {}) {
    const cursor = this.cursor(taskId);
    const start = Number.isInteger(afterSequence) ? afterSequence : cursor.last_event_seq;
    const response = await this.command(
      'task.events.replay', {
        afterSequence: start,
        lastEventSeq: cursor.last_event_seq,
        lastItemId: cursor.last_item_id,
        runId: cursor.run_id,
      }, { taskId, silentDelivery: silent },
    );
    if (response.ack?.payload?.resyncRequired) {
      throw new LaspResyncRequired('event cursor requires resync', response);
    }
    this._advanceCursor(taskId, response.ack?.payload?.nextSequence, cursor.run_id);
    return response;
  }

  async resyncTask(taskId) {
    const cursor = this.cursor(taskId);
    this.blockedTasks.add(taskId);
    try {
      this.blockedTasks.delete(taskId);
      let response;
      try {
        response = await this.replayTask(taskId, { afterSequence: cursor.last_event_seq });
      } catch (error) {
        if (!(error instanceof LaspResyncRequired)) throw error;
        const earliest = Number(error.response?.ack?.payload?.earliestSequence);
        if (!Number.isInteger(earliest) || earliest < 1) throw error;
        this.taskCursors.set(taskId, {
          ...cursor,
          last_event_seq: earliest - 1,
        });
        this.blockedTasks.delete(taskId);
        response = await this.replayTask(taskId, { afterSequence: earliest - 1 });
      }
      const taskResponse = await this.getTask(taskId).catch(() => null);
      return { ...response, task: taskResponse?.ack?.payload?.task || null };
    } finally {
      this.blockedTasks.delete(taskId);
    }
  }

  _advanceCursor(taskId, nextSequence, runId = null) {
    if (!taskId) return;
    const cursor = this.cursor(taskId);
    const sequence = integerOrNull(nextSequence);
    this.taskCursors.set(taskId, {
      ...cursor,
      last_event_seq: sequence === null ? cursor.last_event_seq : Math.max(cursor.last_event_seq, sequence),
      run_id: runId || cursor.run_id,
    });
  }

  _acceptEvent(message) {
    const taskId = message.taskId || message.payload?.taskId;
    if (!taskId) return { accepted: true, taskId: null, sequence: eventSequenceOf(message), itemId: itemIdOf(message) };
    const cursor = this.cursor(taskId);
    const sequence = eventSequenceOf(message);
    const itemId = itemIdOf(message);
    if (itemId && itemId === cursor.last_item_id) return { accepted: false, taskId, sequence, itemId };
    if (sequence !== null && sequence <= cursor.last_event_seq) return { accepted: false, taskId, sequence, itemId };
    if (sequence !== null && cursor.last_event_seq > 0 && sequence > cursor.last_event_seq + 1) {
      this.blockedTasks.add(taskId);
      this._emit('gap', { taskId, cursor, incoming: { sequence, itemId, runId: runIdOf(message) } });
      return { accepted: false, gap: true, taskId, sequence, itemId };
    }
    this.taskCursors.set(taskId, {
      last_event_seq: sequence === null ? cursor.last_event_seq : Math.max(cursor.last_event_seq, sequence),
      last_item_id: itemId || cursor.last_item_id,
      run_id: runIdOf(message) || cursor.run_id,
    });
    return { accepted: true, taskId, sequence, itemId };
  }

  _dispatchEvent(message) {
    const taskId = message.taskId || message.payload?.taskId;
    if (taskId && this.blockedTasks.has(taskId)) return false;
    if (message.eventType === 'connection.resync_required' && taskId) {
      this.blockedTasks.add(taskId);
      this._emit('gap', { taskId, cursor: this.cursor(taskId), incoming: { reason: 'event_cursor_gap' } });
      this._emit(message.eventType, message);
      this._emit('event', message);
      return false;
    }
    const accepted = this._acceptEvent(message);
    if (!accepted.accepted) return false;
    this._emit(message.eventType, message);
    this._emit('event', message);
    return true;
  }

  _handleMessage(raw) {
    let message;
    try {
      message = parseMessage(raw);
    } catch (error) {
      this._emit('error', error);
      return;
    }
    const pending = message.commandId ? this.pending.get(message.commandId) : null;
    const batchPending = pending || (message.messageType !== 'ack' && this.batchOwner
      ? this.pending.get(this.batchOwner) : null);
    if (message.messageType === 'event' && message.taskId) {
      if (!batchPending?.silentDelivery && this.silentDelivery === 0) this._dispatchEvent(message);
    } else if (message.messageType === 'server_request') {
      if (!batchPending?.silentDelivery && this.silentDelivery === 0) {
        this._emit(message.requestType, message);
        this._emit('server_request', message);
      }
    }
    if (!batchPending) return;
    batchPending.messages.push(message);
    const expected = batchPending.messages[0].messageType === 'ack'
      ? responseCount(batchPending.messages[0]) : 1;
    if (batchPending.messages.length === 1 && expected > 1) {
      for (const [commandId, candidate] of this.pending.entries()) {
        if (candidate === batchPending) this.batchOwner = commandId;
      }
    }
    if (batchPending.messages.length >= expected) {
      for (const [commandId, candidate] of this.pending.entries()) {
        if (candidate === batchPending) this.pending.delete(commandId);
      }
      if (this.batchOwner && !this.pending.has(this.batchOwner)) this.batchOwner = null;
      batchPending.resolve(batchPending.messages);
    }
  }

  async withSilentDelivery(callback) {
    this.silentDelivery += 1;
    try { return await callback(); } finally { this.silentDelivery -= 1; }
  }
}

export default LaspClient;

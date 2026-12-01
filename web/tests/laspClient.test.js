import assert from 'node:assert/strict';
import test from 'node:test';
import { LaspClient, LaspResyncRequired } from '../src/agent/laspClient.js';

function envelope(messageType, fields) {
  return { messageType, messageId: `msg-${Math.random()}`, protocolVersion: 'lasp/1', payload: {}, ...fields };
}

class FakeSocket {
  static OPEN = 1;

  constructor() {
    this.readyState = 0;
    this.listeners = new Map();
    this.sent = [];
    queueMicrotask(() => {
      this.readyState = FakeSocket.OPEN;
      this.emit('open', {});
    });
  }

  addEventListener(type, listener) {
    const listeners = this.listeners.get(type) || [];
    listeners.push(listener);
    this.listeners.set(type, listeners);
  }

  send(raw) {
    const command = JSON.parse(raw);
    this.sent.push(command);
    const ack = envelope('ack', {
      commandId: command.commandId,
      command: command.command,
      sessionId: command.sessionId,
      taskId: command.taskId,
      payload: { status: command.command === 'task.events.subscribe' ? 'accepted' : 'ready', responseCount: command.command === 'task.events.subscribe' ? 2 : 1 },
    });
    if (command.command === 'task.events.subscribe') {
      queueMicrotask(() => this.emit('message', { data: JSON.stringify(ack) }));
      queueMicrotask(() => this.emit('message', { data: JSON.stringify(envelope('event', {
        eventType: 'task.status_changed', taskId: command.taskId, sequence: 1,
      })) }));
      return;
    }
    if (command.command === 'task.submit') ack.payload.task = { taskId: 'task-1', eventCursor: 0 };
    if (command.command === 'initialize') ack.payload.capabilities = { commands: ['initialize'] };
    queueMicrotask(() => this.emit('message', { data: JSON.stringify(ack) }));
  }

  emit(type, event) {
    for (const listener of this.listeners.get(type) || []) listener(event);
  }

  push(message) {
    this.emit('message', { data: JSON.stringify(message) });
  }

  close() {
    this.readyState = 3;
    this.emit('close', {});
  }
}

test('browser client handles response batches and advances task cursor', async () => {
  let socket;
  const client = new LaspClient({ url: 'ws://test', webSocketFactory: () => {
    socket = new FakeSocket();
    return socket;
  } });
  await client.connect();
  await client.initialize();
  const submitted = await client.submit({ query: '分析市场' });
  assert.equal(submitted.ack.payload.task.taskId, 'task-1');
  const subscription = await client.subscribe('task-1');
  assert.equal(subscription.events[0].sequence, 1);
  assert.deepEqual(client.taskCursors.get('task-1'), {
    last_event_seq: 1,
    last_item_id: null,
    run_id: null,
  });
  assert.equal(socket.sent.at(-1).command, 'task.events.subscribe');
});

test('browser client exposes unsolicited events and resync errors', async () => {
  let socket;
  const received = [];
  const client = new LaspClient({ url: 'ws://test', webSocketFactory: () => {
    socket = new FakeSocket();
    return socket;
  } });
  client.on('event', (event) => received.push(event));
  await client.connect();
  socket.push(envelope('event', { eventType: 'task.accepted', taskId: 'task-2', sequence: 4 }));
  assert.equal(received[0].eventType, 'task.accepted');
  assert.equal(client.taskCursors.get('task-2').last_event_seq, 4);

  socket.send = (raw) => {
    const command = JSON.parse(raw);
    socket.emit('message', { data: JSON.stringify(envelope('ack', {
      commandId: command.commandId,
      command: command.command,
      payload: { status: 'accepted', responseCount: 1, resyncRequired: true },
    })) });
  };
  await assert.rejects(() => client.subscribe('task-2'), LaspResyncRequired);
});

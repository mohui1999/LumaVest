"""Cross-platform worker isolation: cancel closes in-flight model connections."""
import asyncio
import multiprocessing as mp
import os
import queue
import threading
import time
import traceback
import uuid
from lumavest.db import store, agent_store
from lumavest import paths
from lumavest.agent_logging import write_agent_event

ACTIVE = {}
MAX_BACKGROUND_RESUMES = 3
BACKGROUND_RETRY_BASE_SEC = 1.0
BACKGROUND_LOCK_SEC = 3600.0
WORKER_ERROR_EVENT = '__lumavest_worker_error__'


def _worker_error_payload(error):
    """Build a bounded, pickle-safe diagnostic for the parent process."""
    return {
        'errorType': type(error).__name__,
        'message': str(error)[:1000] or repr(error)[:1000],
        'traceback': traceback.format_exc(limit=30)[:12000],
    }


def _record_worker_event(run_id, event, payload):
    """Best-effort child/parent diagnostics; never mask the original failure."""
    try:
        agent_store.event(run_id, event, payload)
    except Exception:  # noqa: BLE001 - diagnostics must not break recovery
        try:
            write_agent_event(run_id, event, payload)
        except Exception:  # noqa: BLE001 - last observability boundary
            pass


def _record_background_failure(run_id, error):
    message = f'后台恢复失败: {error}'
    try:
        payload, _status = agent_store.load_checkpoint(run_id)
        state = payload.get('state') if isinstance(payload, dict) else None
        if not isinstance(state, dict):
            state = payload if isinstance(payload, dict) else {}
        state['node_error'] = {'type': 'BackgroundResumeError', 'message': message}
        agent_store.checkpoint(run_id, {
            **(payload if isinstance(payload, dict) else {}), 'state': state,
            'status': 'failed',
        }, 'failed')
    except Exception:  # noqa: BLE001 - event is the last recovery boundary
        pass
    agent_store.event(run_id, 'run.error', {
        'runId': run_id, 'message': message, 'recoverable': True,
    })


def _ensure_resume_lock_schema():
    with store.connect() as conn:
        conn.execute('''
            CREATE TABLE IF NOT EXISTS agent_resume_locks (
                run_id TEXT PRIMARY KEY,
                owner_id TEXT NOT NULL,
                lease_expires_at REAL NOT NULL,
                updated_at TEXT NOT NULL DEFAULT (datetime('now'))
            )
        ''')


def _acquire_resume_lock(run_id, owner_id, lease_sec=BACKGROUND_LOCK_SEC):
    _ensure_resume_lock_schema()
    now = time.time()
    with store.connect() as conn:
        result = conn.execute('''
            INSERT INTO agent_resume_locks(run_id, owner_id, lease_expires_at)
            VALUES (?, ?, ?)
            ON CONFLICT(run_id) DO UPDATE SET
                owner_id=excluded.owner_id,
                lease_expires_at=excluded.lease_expires_at,
                updated_at=datetime('now')
            WHERE agent_resume_locks.owner_id=?
               OR agent_resume_locks.lease_expires_at <= ?
        ''', (run_id, owner_id, now + max(1.0, lease_sec), owner_id, now))
        return result.rowcount == 1


def _release_resume_lock(run_id, owner_id):
    with store.connect() as conn:
        conn.execute('DELETE FROM agent_resume_locks WHERE run_id=? AND owner_id=?',
                     (run_id, owner_id))


def _renew_resume_lock(run_id, owner_id, lease_sec=BACKGROUND_LOCK_SEC):
    now = time.time()
    with store.connect() as conn:
        result = conn.execute('''
            UPDATE agent_resume_locks
               SET lease_expires_at=?, updated_at=datetime('now')
             WHERE run_id=? AND owner_id=?
        ''', (now + max(1.0, lease_sec), run_id, owner_id))
        return result.rowcount == 1


def _resume_lock_heartbeat(run_id, owner_id, stop_event, cancel_event, lost_event):
    interval = max(1.0, BACKGROUND_LOCK_SEC / 3)
    while not stop_event.wait(interval):
        try:
            if not _renew_resume_lock(run_id, owner_id):
                lost_event.set()
                cancel_event.set()
                return
        except Exception:  # noqa: BLE001 - lease expiry is the safe fallback
            continue


def _prepare_background_retry(run_id):
    """Move a background-only failure back to a resumable checkpoint once."""
    try:
        payload, _status = agent_store.load_checkpoint(run_id)
    except ValueError:
        return None
    state = payload.get('state') if isinstance(payload, dict) else None
    error = state.get('node_error') if isinstance(state, dict) else None
    if not isinstance(error, dict) or error.get('type') != 'BackgroundResumeError':
        return None
    attempt = int(payload.get('background_resume_attempt') or 0)
    if attempt >= MAX_BACKGROUND_RESUMES:
        agent_store.event(run_id, 'run.retry_exhausted', {
            'runId': run_id, 'scope': 'background_resume', 'attempt': attempt,
        })
        return None
    next_attempt = attempt + 1
    agent_store.checkpoint(run_id, {
        **payload, 'background_resume_attempt': next_attempt,
    }, 'awaiting_execution')
    delay = BACKGROUND_RETRY_BASE_SEC * (2 ** attempt)
    agent_store.event(run_id, 'run.retry_scheduled', {
        'runId': run_id, 'scope': 'background_resume',
        'attempt': next_attempt, 'delaySec': delay,
    })
    return delay


def _retry_background_resume(run_id, delay):
    threading.Event().wait(delay)
    resume_async_run(run_id)


def _background_resume_worker(run_id, cancel_event, worker_db_path=None):
    """Resume a persisted run after an external worker reaches a terminal task state."""
    if worker_db_path:
        os.environ['LUMAVEST_DB_PATH'] = str(worker_db_path)
    from lumavest.orchestrator.runtime import stream_run

    timeout_triggered = threading.Event()
    try:
        state, status = agent_store.load_checkpoint(run_id)
        if status not in {'awaiting_execution', 'failed'}:
            return
        from lumavest import config
        timeout_sec = max(1, int(config.load(reload=True).context.run_timeout_sec))
        timer = threading.Timer(timeout_sec, lambda: (timeout_triggered.set(), cancel_event.set()))
        timer.daemon = True
        timer.start()
        for _event in stream_run(
            query=str(state.get('query') or ''),
            run_id=run_id,
            resume_run_id=run_id,
            session_id=state.get('session_id'),
            selected_agents=state.get('selected_agents') or [],
            cancel_event=cancel_event,
        ):
            pass
        if timeout_triggered.is_set():
            agent_store.event(run_id, 'run.timeout', {
                'runId': run_id, 'message': '后台恢复达到运行总时限。', 'recoverable': True,
            })
    except Exception as error:  # noqa: BLE001 - persist worker failure for recovery UI
        _record_background_failure(run_id, error)
    finally:
        if 'timer' in locals():
            timer.cancel()


def resume_async_run(run_id):
    """Start one detached resume process for a durable async execution."""
    if not run_id or run_id in ACTIVE:
        return False
    try:
        state, status = agent_store.load_checkpoint(run_id)
    except ValueError:
        return False
    if status not in {'awaiting_execution', 'failed'}:
        return False
    owner_id = f'{mp.current_process().pid}:{uuid.uuid4().hex}'
    if not _acquire_resume_lock(run_id, owner_id):
        return False
    ctx = mp.get_context('spawn')
    cancel_event = ctx.Event()
    process = ctx.Process(target=_background_resume_worker,
                          args=(run_id, cancel_event, str(paths.db_path())), daemon=True)
    lock_stop = threading.Event()
    lock_lost = threading.Event()
    ACTIVE[run_id] = {
        'cancelled': False, 'background': True, 'process': process,
        'cancel_event': cancel_event, 'session_id': state.get('session_id'),
        'resume_owner': owner_id, 'resume_lock_stop': lock_stop,
        'resume_lock_lost': lock_lost,
    }
    threading.Thread(
        target=_resume_lock_heartbeat,
        args=(run_id, owner_id, lock_stop, cancel_event, lock_lost),
        name=f'agent-lock-{run_id[:8]}', daemon=True,
    ).start()
    try:
        process.start()
    except Exception:
        lock_stop.set()
        try:
            _release_resume_lock(run_id, owner_id)
        except Exception:  # noqa: BLE001 - lock lease expiry is the fallback
            pass
        ACTIVE.pop(run_id, None)
        raise

    try:
        agent_store.event(run_id, 'run.resume_started', {
            'runId': run_id, 'ownerId': owner_id, 'background': True,
            'attempt': int(state.get('background_resume_attempt') or 0) + 1,
        })
    except Exception:  # noqa: BLE001 - observability cannot block execution
        pass

    def cleanup():
        process.join()
        exitcode = process.exitcode
        if exitcode not in (0, None):
            _record_background_failure(
                run_id, f'后台恢复进程退出，exitcode={exitcode}'
            )
        if lock_lost.is_set():
            _record_background_failure(run_id, '后台恢复锁已被其他 owner 接管')
        lock_stop.set()
        try:
            _release_resume_lock(run_id, owner_id)
        except Exception:  # noqa: BLE001 - lease expiry is the safe fallback
            pass
        try:
            agent_store.event(run_id, 'run.resume_finished', {
                'runId': run_id, 'ownerId': owner_id,
                'exitCode': exitcode, 'lockLost': lock_lost.is_set(),
            })
        except Exception:  # noqa: BLE001 - observability cannot block cleanup
            pass
        ACTIVE.pop(run_id, None)
        delay = _prepare_background_retry(run_id)
        if delay is not None:
            threading.Thread(
                target=_retry_background_resume, args=(run_id, delay),
                name=f'agent-retry-{run_id[:8]}', daemon=True,
            ).start()

    threading.Thread(target=cleanup, name=f'agent-resume-{run_id[:8]}', daemon=True).start()
    return True

def _worker(output, kwargs):
    worker_db_path = kwargs.pop('_db_path', None)
    if worker_db_path:
        os.environ['LUMAVEST_DB_PATH'] = str(worker_db_path)
    run_id = kwargs.get('resume_run_id') or kwargs.get('run_id') or ''
    started_at = time.monotonic()
    _record_worker_event(run_id, 'run.worker_started', {
        'runId': run_id, 'phase': 'worker_start', 'pid': mp.current_process().pid,
    })
    try:
        from lumavest.orchestrator.runtime import stream_run
        for item in stream_run(**kwargs):
            output.put(item)
    except Exception as error:  # noqa: BLE001 - forward exact child failure
        diagnostic = _worker_error_payload(error)
        _record_worker_event(run_id, 'run.worker_error', {
            'runId': run_id, 'phase': 'worker_runtime', 'pid': mp.current_process().pid,
            'errorType': diagnostic['errorType'], 'message': diagnostic['message'],
            'traceback': diagnostic['traceback'],
        })
        output.put((WORKER_ERROR_EVENT, {
            'runId': run_id, 'errorType': diagnostic['errorType'],
            'message': diagnostic['message'], 'pid': mp.current_process().pid,
            'elapsedMs': round((time.monotonic() - started_at) * 1000),
        }))
        raise
    finally:
        output.put(None)


def _watch_detached_worker(run_id, process, output, started_at, prior_elapsed):
    """Reap a worker after its SSE consumer detached without cancelling it."""
    try:
        # Keep draining the bounded multiprocessing queue while the worker
        # continues. Otherwise a detached long run can block on output.put().
        while process.is_alive():
            try:
                output.get(timeout=0.1)
            except (queue.Empty, EOFError, OSError):
                pass
        process.join()
        while True:
            try:
                item = output.get_nowait()
                if item is None:
                    break
            except (queue.Empty, EOFError, OSError):
                break
        if process.exitcode not in (0, None):
            _record_background_failure(run_id, f'detached worker exitcode={process.exitcode}')
        try:
            state, status = agent_store.load_checkpoint(run_id)
            if status in {'running', 'awaiting_confirmation', 'awaiting_user'}:
                state['elapsed_seconds'] = prior_elapsed + time.monotonic() - started_at
                agent_store.checkpoint(run_id, state, status)
        except (ValueError, OSError):
            pass
        agent_store.event(run_id, 'run.detached_finished', {
            'runId': run_id, 'exitCode': process.exitcode,
        })
        try:
            from lumavest.app_server.runtime_sync import sync_run_events_to_lasp
            sync_run_events_to_lasp(run_id)
        except Exception:  # noqa: BLE001 - protocol mirror must not mask worker cleanup
            pass
    except Exception as error:  # noqa: BLE001 - watcher is a recovery boundary
        _record_background_failure(run_id, error)
    finally:
        output.close()
        if ACTIVE.get(run_id, {}).get('process') is process:
            ACTIVE.pop(run_id, None)

def cancel(run_id):
    item=ACTIVE.get(run_id)
    if item:
        item['cancelled']=True
        if item.get('cancel_event') is not None:
            item['cancel_event'].set()
    return item is not None

async def events(request, kwargs, timeout):
    rid=kwargs.get('resume_run_id') or kwargs['run_id']
    ctx=mp.get_context('spawn')
    output=ctx.Queue(maxsize=256)
    cancel_event=ctx.Event()
    kwargs = {**kwargs, 'cancel_event': cancel_event}
    kwargs = {**kwargs, '_db_path': str(paths.db_path())}
    process=ctx.Process(target=_worker,args=(output,kwargs),daemon=True)
    item=ACTIVE[rid]
    item['cancel_event'] = cancel_event
    start=time.monotonic()
    reason=None
    complete=False
    started=False
    worker_error=None
    last_event=None
    detached=False
    handed_off=False
    try: prior_elapsed=agent_store.load_checkpoint(rid)[0].get('elapsed_seconds',0)
    except ValueError: prior_elapsed=0
    try:
        process.start()
        started=True
        _record_worker_event(rid, 'run.worker_process_started', {
            'runId': rid, 'pid': process.pid, 'timeoutSec': timeout,
        })
        while True:
            if item['cancelled']:
                reason='cancelled'; cancel_event.set(); break
            if await request.is_disconnected():
                detached=True; reason='detached'; break
            if prior_elapsed+time.monotonic()-start>=timeout:
                reason='timeout'; cancel_event.set(); break
            try: ev=output.get_nowait()
            except queue.Empty:
                if not process.is_alive():
                    # Queue feeder may finish just after the process exits.
                    await asyncio.sleep(.05)
                    try: ev=output.get_nowait()
                    except queue.Empty:
                        reason='failed'
                        _record_worker_event(rid, 'run.worker_exit', {
                            'runId': rid, 'exitCode': process.exitcode,
                            'phase': 'worker_exit', 'lastEvent': last_event,
                        })
                        break
                else:
                    await asyncio.sleep(.05); continue
            if ev is None:
                complete=True; break
            if isinstance(ev, tuple) and ev and ev[0] == WORKER_ERROR_EVENT:
                worker_error = ev[1] if len(ev) > 1 and isinstance(ev[1], dict) else {}
                reason='failed'
                _record_worker_event(rid, 'run.worker_exit', {
                    'runId': rid, 'exitCode': process.exitcode,
                    'phase': 'worker_error', 'lastEvent': last_event,
                    'errorType': worker_error.get('errorType'),
                    'message': worker_error.get('message'),
                })
                break
            if isinstance(ev, tuple) and ev:
                last_event = {
                    'event': str(ev[0]),
                    'phase': (ev[1] or {}).get('phase') if len(ev) > 1 and isinstance(ev[1], dict) else None,
                    'node': (ev[1] or {}).get('node') if len(ev) > 1 and isinstance(ev[1], dict) else None,
                }
            yield ev
    finally:
        if detached and started and process.is_alive():
            handed_off=True
            item['background'] = True
            item['detached'] = True
            agent_store.event(rid, 'run.detached', {'runId': rid})
            threading.Thread(
                target=_watch_detached_worker,
                args=(rid, process, output, start, prior_elapsed),
                name=f'agent-detached-{rid[:8]}', daemon=True,
            ).start()
        if not handed_off:
            if not complete and not reason: reason='cancelled'
            if started and process.is_alive(): process.terminate()
            if started: await asyncio.to_thread(process.join,2)
            if started and process.is_alive():
                process.kill()
                await asyncio.to_thread(process.join,2)
            output.close()
            ACTIVE.pop(rid,None)
            try:
                state,status=agent_store.load_checkpoint(rid)
                state['elapsed_seconds']=prior_elapsed+time.monotonic()-start
                agent_store.checkpoint(rid,state,reason or status)
            except ValueError: pass
            if reason:
                with store.connect() as conn:
                    conn.execute('UPDATE agent_runs SET status=?,error=?,finished_at=? WHERE run_id=?',
                                 (reason,reason,store.now_iso(),rid))
    if handed_off:
        return
    if reason:
        name='run.error' if reason=='failed' else 'run.'+reason
        payload={'runId':rid,'message':{'timeout':'运行总时限已用尽；可新建运行，或提高运行时限后恢复。','cancelled':'运行已停止。','failed':'运行进程中断，可从历史恢复。'}[reason], 'recoverable':True}
        if worker_error:
            payload.update({
                'errorType': worker_error.get('errorType'),
                'workerMessage': worker_error.get('message'),
                'phase': 'worker_runtime',
            })
        agent_store.event(rid,name,payload)
        yield name,payload

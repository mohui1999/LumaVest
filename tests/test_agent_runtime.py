"""Offline regression tests. Never use the user's DB or model credentials."""
import json
import tempfile
import unittest
import asyncio
import time
import queue
from pathlib import Path
from unittest.mock import patch
from lumavest.db import store, agent_store
from lumavest.agent_runtime import (
    make_planner_decider, validate_payload, edit_preview, commit_preview,
)
from lumavest.tools import ToolContext, ToolError, default_registry, args_digest

def slow_worker(output, kwargs):
    time.sleep(20)


class RuntimeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        p = patch('lumavest.paths.db_path', return_value=Path(self.tmp.name) / 'test.db')
        p.start(); self.addCleanup(p.stop)
        store.init_db()
        self.sid = store.create_session('test')
        self.rid = store.create_run('test', '', {})
        self.payload = {'market': 'us', 'snapshotDate': '2026-09-13', 'rows': [
            {'symbol': 'AAPL', 'brokerName': 'Test Broker', 'quantity': 3,
             'avgCost': 100, 'currentPrice': 120, 'marketValue': 360,
             'currency': 'USD', 'pnl': 60, 'pnlPct': 20}]}
        with store.connect() as conn:
            conn.execute('INSERT INTO agent_previews(id,run_id,session_id,payload_json) VALUES(?,?,?,?)',
                         ('preview_test', self.rid, self.sid, json.dumps(self.payload)))

    def test_migration_idempotence(self):
        store.init_db()
        self.assertEqual(agent_store.preview('preview_test')['revision'], 1)

    def test_preview_revision_and_no_implicit_write(self):
        self.assertEqual(len(store.latest_holdings('us')), 0)
        changed = edit_preview('preview_test', self.payload, 1)
        self.assertEqual(changed['revision'], 2)
        with self.assertRaises(ValueError): edit_preview('preview_test', self.payload, 1)
        self.assertEqual(len(store.latest_holdings('us')), 0)

    def test_portfolio_snapshot_token_changes_after_import(self):
        before = store.portfolio_snapshot_token('us')
        store.save_holdings(self.payload['rows'], market='us', source='test', snapshot_date='2026-09-13')
        after = store.portfolio_snapshot_token('us')
        self.assertNotEqual(before, after)

    def test_confirm_is_idempotent(self):
        ctx = ToolContext(run_id=self.rid)
        first = commit_preview(
            {'previewId': 'preview_test', 'revision': 1, 'financial_gate_passed': True}, ctx,
        )
        second = commit_preview(
            {'previewId': 'preview_test', 'revision': 1, 'financial_gate_passed': True}, ctx,
        )
        self.assertEqual(first, second)
        self.assertEqual(len(store.latest_holdings('us')), 1)

    def test_wrong_run_cannot_write(self):
        with self.assertRaises(ToolError):
            commit_preview(
                {'previewId': 'preview_test', 'revision': 1, 'financial_gate_passed': True},
                ToolContext(run_id='other'),
            )
        self.assertEqual(len(store.latest_holdings('us')), 0)

    def test_tool_requires_confirmation(self):
        reg = default_registry(max_permission='write')
        result = reg.invoke_by_id('builtin:ingest.holdings', {'previewId': 'preview_test', 'revision': 1},
                                  ctx=ToolContext(run_id=self.rid, max_permission='write'))
        self.assertFalse(result['ok'])
        self.assertEqual(len(store.latest_holdings('us')), 0)

    def test_run_input_queue_is_idempotent_and_consumed_once(self):
        agent_store.enqueue_run_input(
            self.rid, 'input-1', 'user_steering', {'message': '补充港股可比公司'},
        )
        agent_store.enqueue_run_input(
            self.rid, 'input-1', 'user_steering', {'message': '不应重复'},
        )
        first = agent_store.consume_run_inputs(self.rid)
        second = agent_store.consume_run_inputs(self.rid)
        self.assertEqual(first[0]['inputId'], 'input-1')
        self.assertEqual(first[0]['payload']['message'], '补充港股可比公司')
        self.assertEqual(second, [])
        token = first[0]['claimToken']
        self.assertEqual(agent_store.finalize_run_inputs(self.rid, token, ['input-1']), 1)
        self.assertEqual(agent_store.consume_run_inputs(self.rid), [])

    def test_tool_execution_record_is_idempotent(self):
        first = agent_store.claim_tool_execution(
            self.rid, 'key-1', 'call-1', 'portfolio.write', 'write',
        )
        self.assertEqual(first['status'], 'claimed')
        self.assertEqual(agent_store.complete_tool_execution(
            self.rid, 'key-1', first['claimToken'], {'ok': True, 'data': {'written': True}},
        ), 1)
        replay = agent_store.claim_tool_execution(
            self.rid, 'key-1', 'call-2', 'portfolio.write', 'write',
        )
        self.assertEqual(replay['status'], 'succeeded')
        self.assertEqual(replay['result']['data']['written'], True)

    def test_unknown_tool_execution_requires_explicit_resolution(self):
        claimed = agent_store.claim_tool_execution(self.rid, 'key-unknown', 'call-1', 'portfolio.write', 'write')
        self.assertEqual(claimed['status'], 'claimed')
        self.assertEqual(agent_store.resolve_tool_execution(self.rid, 'key-unknown', 'allow_retry'), 1)
        retried = agent_store.claim_tool_execution(self.rid, 'key-unknown', 'call-2', 'portfolio.write', 'write')
        self.assertEqual(retried['status'], 'claimed')

    def test_approval_claim_is_single_writer_and_replayable(self):
        first = agent_store.claim_approval(self.rid, 'approval-1', 'action-1', 'portfolio.write')
        self.assertEqual(first['status'], 'claimed')
        second = agent_store.claim_approval(self.rid, 'approval-1', 'action-1', 'portfolio.write')
        self.assertEqual(second['status'], 'unknown')
        self.assertEqual(agent_store.complete_approval(
            self.rid, 'approval-1', first['claimToken'], 'approved',
        ), 1)
        replay = agent_store.claim_approval(self.rid, 'approval-1', 'action-1', 'portfolio.write')
        self.assertEqual(replay['status'], 'approved')

    def test_fork_run_copies_checkpoint_without_transient_claims(self):
        agent_store.checkpoint(self.rid, {
            'run_id': self.rid, 'graph_id': 'lumavest', 'graph_version': '1',
            'current_node': 'evidence', 'status': 'awaiting_confirmation',
            'state': {
                'run_id': self.rid, 'query': 'AAPL', 'execution_task': {'task_id': 't1'},
                'approval_request': {'approvalId': 'a1'}, 'last_action': {'kind': 'tool'},
            },
        }, 'awaiting_confirmation')
        child = agent_store.fork_run(self.rid, reason='try alternative evidence')
        state, status = agent_store.load_checkpoint(child)
        self.assertEqual(status, 'running')
        self.assertEqual(state['run_id'], child)
        self.assertEqual(state['state']['forked_from'], self.rid)
        self.assertNotIn('execution_task', state)
        self.assertNotIn('approval_request', state['state'])
        self.assertIsNone(state['last_action_id'])
        self.assertEqual(agent_store.replay(child)[0]['event'], 'run.forked')

    def test_node_execution_claim_replays_completed_result(self):
        from lumavest.agent_runtime import NodeResult, RunState, Workflow, WorkflowNode, WorkflowRuntime
        calls = []
        workflow = Workflow('research', 'evidence', terminal_nodes={'evidence'})
        workflow.add_node(WorkflowNode(
            'evidence', lambda _state: calls.append('executed') or NodeResult({'evidence': True}),
        ))
        callbacks = {
            'run_id': self.rid,
            'claim_node_execution': agent_store.claim_node_execution,
            'complete_node_execution': agent_store.complete_node_execution,
            'fail_node_execution': agent_store.fail_node_execution,
            'claim_transition': agent_store.claim_transition,
            'complete_transition': agent_store.complete_transition,
        }
        first = RunState(values=dict(callbacks), current_node='evidence')
        WorkflowRuntime().start(workflow, first)
        self.assertEqual(calls, ['executed'])
        replay = RunState(values=dict(callbacks), current_node='evidence')
        WorkflowRuntime().start(workflow, replay)
        self.assertEqual(calls, ['executed'])
        self.assertTrue(replay.values['evidence'])

    def test_steer_api_queues_deduplicated_input(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from lumavest.agent_api import router
        from lumavest.config import Config
        app = FastAPI(); app.include_router(router)
        agent_store.checkpoint(self.rid, {'state': {'query': '分析 AAPL'}, 'graph_version': '1'}, 'running')
        with TestClient(app) as client:
            response = client.post(
                f'/api/agent/runs/{self.rid}/steer',
                json={'inputId': 'input-api', 'message': '补充风险分析'},
            )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()['status'], 'accepted')
        queued = agent_store.consume_run_inputs(self.rid)
        self.assertEqual(queued[0]['inputId'], 'input-api')
        self.assertEqual(queued[0]['payload']['message'], '补充风险分析')

    def test_invalid_numbers_and_duplicates(self):
        for value in (float('nan'), float('inf'), True, -1, None):
            with self.subTest(value=value):
                self.payload['rows'][0]['quantity'] = value
                with self.assertRaises(ValueError): validate_payload(self.payload)
        self.payload['rows'][0]['quantity'] = 3
        self.payload['rows'] *= 2
        with self.assertRaises(ValueError): validate_payload(self.payload)

    def test_atomic_rollback(self):
        with self.assertRaises(RuntimeError):
            with store.atomic():
                agent_store.remember('temporary', 'test')
                raise RuntimeError('rollback')
        self.assertEqual(agent_store.recall('temporary'), [])

    def test_checkpoint_and_replay_order(self):
        state = {'session_id': self.sid, 'next_step': 1}
        agent_store.checkpoint(self.rid, state, 'awaiting_confirmation')
        self.assertEqual(agent_store.load_checkpoint(self.rid), (state, 'awaiting_confirmation'))
        self.assertEqual(state['phase'], 'awaiting_confirmation')
        for name in ('run.start', 'planner.action', 'approval.request'):
            agent_store.event(self.rid, name, {'runId': self.rid})
        self.assertEqual([e['event'] for e in agent_store.replay(self.rid)], ['run.start', 'planner.action', 'approval.request'])

    def test_plan_action_contract(self):
        result = make_planner_decider()({'state': {
            'query': '分析 AAPL',
            'intent_decision': {'capability': 'analyze', 'intent': 'STOCK_DEEPDIVE'},
        }})
        self.assertEqual(result['action']['name'], 'builtin:market.quote')

    def test_context_cost_baseline(self):
        from lumavest.config import Config
        from lumavest.orchestrator.context import assemble_session_context
        from lumavest.llm import estimate_tokens
        for i in range(20):
            store.add_message(self.sid, 'user', f'持仓金额123456.78。关注风险。第{i}轮。' * 30)
            store.add_message(self.sid, 'assistant', '市值123456.78。需要核对来源。' * 30)
        result = assemble_session_context(self.sid, Config(), max_tokens=2000)
        actual = estimate_tokens(json.dumps({'messages':result['messages'], 'digest':result['digest']}, ensure_ascii=False))
        self.assertEqual(actual, result['token_est'])
        self.assertLessEqual(actual, 1400)
        self.assertNotIn('123456.78', json.dumps(result['digest']))

    def test_daily_and_run_token_guards(self):
        from lumavest.config import Config
        from lumavest.llm import LLMGateway, LLMError
        cfg = Config(); cfg.context.daily_token_budget = 100
        gateway = LLMGateway(cfg)
        with patch('lumavest.db.store.llm_usage_summary', return_value={'today':{'total':100,'cost':0}}):
            self.assertFalse(gateway.budget_ok())
            with self.assertRaises(LLMError): gateway._with_history([{'role':'user','content':'x'}])
        cfg.context.daily_token_budget = 0
        gateway.max_run_tokens = 10; gateway.total_usage.prompt_tokens = 10
        with self.assertRaises(LLMError): gateway._with_history([{'role':'user','content':'x'}])

    def test_image_content_array_and_path_boundary(self):
        from lumavest import attachments
        from lumavest.llm import LLMGateway
        from lumavest.config import Config
        with patch('lumavest.paths.attachment_dir', return_value=Path(self.tmp.name)):
            item = attachments.save(b'\x89PNG\r\n\x1a\nfixture')
            with self.assertRaises(ValueError): attachments.resolve('../../secret')
            gw = LLMGateway(Config())
            with patch.object(gw, 'chat', return_value='ok') as chat:
                gw.chat_multimodal('识别', [item['imageRef']])
                parts = chat.call_args.args[0][0]['content']
                self.assertEqual(parts[0]['type'], 'text')
                self.assertTrue(parts[1]['image_url']['url'].startswith('data:image/png;base64,'))

    def test_retention_removes_only_old_orphan_attachments(self):
        from lumavest import attachments
        with patch('lumavest.paths.attachment_dir', return_value=Path(self.tmp.name)):
            old = attachments.save(b'\x89PNG\r\n\x1a\nold')['imageRef']
            kept = attachments.save(b'\x89PNG\r\n\x1a\nkept')['imageRef']
            import os
            os.utime(Path(self.tmp.name)/old, (0, 0)); os.utime(Path(self.tmp.name)/kept, (0, 0))
            self.assertEqual(attachments.purge_orphans({kept}, 1), 1)
            self.assertFalse((Path(self.tmp.name)/old).exists())
            self.assertTrue((Path(self.tmp.name)/kept).exists())

    def test_api_validation_and_confirmation(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from lumavest.agent_api import router
        from lumavest.config import Config
        app = FastAPI(); app.include_router(router)
        cfg = Config(); cfg.llm.api_key = 'offline-fixture'

        def _intent_json(messages, **_kwargs):
            text = str(messages[0]['content'])
            if '你好' in text:
                return {'capability': 'chat', 'reply': '你好', 'confidence': 99, 'symbols': [], 'reason': '问候'}
            if 'AAPL' in text and '现价' in text:
                return {'capability': 'query', 'symbols': ['AAPL'], 'confidence': 98, 'reason': '查价', 'reply': ''}
            return {'capability': 'clarify', 'reply': '请补充', 'confidence': 50, 'symbols': [], 'reason': '不明'}

        with patch('lumavest.agent_api.config.load', return_value=cfg), \
             patch('lumavest.agent_api.LLMGateway.chat_json', side_effect=_intent_json):
            with TestClient(app) as client:
                self.assertEqual(client.post('/api/agent/stream', json={'query':'test'}).status_code, 404)
                intent_hello = client.post('/api/agent/intent', json={'query': '你好'})
                self.assertEqual(intent_hello.status_code, 200, intent_hello.text)
                self.assertEqual(intent_hello.json()['capability'], 'chat')
                intent_quote = client.post('/api/agent/intent', json={'query': '查一下 AAPL 现价'})
                self.assertEqual(intent_quote.status_code, 200, intent_quote.text)
                self.assertEqual(intent_quote.json()['capability'], 'query')
                planned = client.post('/api/agent/plan', json={'query': '分析 AAPL', 'intentDecision': {'capability': 'analyze'}})
                self.assertEqual(planned.status_code, 200)
                self.assertEqual(planned.json()['action']['name'], 'builtin:market.quote')
                self.assertIn('planDecision', planned.json())
                replayed = client.get(f'/api/agent/runs/{self.rid}/replay')
                self.assertEqual(replayed.status_code, 200)
                self.assertIn('executionReplay', replayed.json())
                self.assertIn('items', replayed.json())
                self.assertEqual(client.post('/api/agent/memories', json={'value':'evil'}, headers={'Origin':'https://evil.example'}).status_code, 403)
                response = client.post('/api/agent/previews/preview_test/confirm', json={'revision':1})
                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(len(store.latest_holdings('us')), 1)

    def test_analysis_preflight_is_preview_only_and_does_not_create_legacy_run(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from lumavest.agent_api import router
        from lumavest.config import Config

        app = FastAPI(); app.include_router(router)
        cfg = Config(); cfg.llm.api_key = 'offline-fixture'
        with patch('lumavest.agent_api.config.load', return_value=cfg), \
             patch('lumavest.agent_api.LLMGateway.chat_json', return_value={
                 'capability': 'analyze', 'intent': 'STOCK_DEEPDIVE', 'symbols': ['AAPL'],
                 'confidence': 96, 'reason': '个股分析', 'reply': '',
             }), \
             patch('lumavest.agent_api.agent_store.checkpoint') as save_checkpoint, \
             patch('lumavest.agent_api.agent_store.event') as save_event:
            with TestClient(app) as client:
                intent = client.post('/api/agent/intent', json={'query': '分析 AAPL'})
                self.assertEqual(intent.status_code, 200, intent.text)
                intent_payload = intent.json()
                self.assertEqual(intent_payload['capability'], 'analyze')
                self.assertNotIn('preflightRunId', intent_payload)
                session_id = intent_payload['sessionId']

                plan = client.post('/api/agent/plan', json={
                    'query': '分析 AAPL',
                    'intentDecision': {'capability': 'analyze'},
                })
                self.assertEqual(plan.status_code, 200, plan.text)
                self.assertNotIn('preflightRunId', plan.json())
                self.assertEqual(plan.json()['action']['name'], 'builtin:market.quote')

                cancelled = client.post('/api/agent/runs/preflight-preview/cancel')
                self.assertEqual(cancelled.status_code, 200, cancelled.text)
                self.assertFalse(cancelled.json()['cancelled'])
                save_checkpoint.assert_not_called()
                save_event.assert_not_called()

                messages = store.recent_messages(session_id)
                self.assertEqual([row['role'] for row in messages], ['user'])
                self.assertEqual(messages[0]['content_json'], '"分析 AAPL"')

    def test_intent_preview_classifies_analyze_without_planner(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from lumavest.agent_api import router
        from lumavest.config import Config

        app = FastAPI(); app.include_router(router)
        cfg = Config(); cfg.llm.api_key = 'offline-fixture'
        with patch('lumavest.agent_api.config.load', return_value=cfg), \
             patch('lumavest.agent_api.LLMGateway.chat_json', return_value={
                 'capability': 'analyze', 'intent': 'RISK_AUDIT', 'symbols': [],
                 'confidence': 94, 'reason': '持仓风险', 'reply': '',
             }):
            with TestClient(app) as client:
                response = client.post('/api/agent/intent', json={'query': '根据我的持仓做风险判断'})
                self.assertEqual(response.status_code, 200, response.text)
                payload = response.json()
                self.assertEqual(payload['capability'], 'analyze')
                self.assertEqual(payload['semanticEnvelope']['capability'], 'analyze')
                self.assertTrue(payload['sessionId'])
                self.assertNotIn('runId', payload)
                self.assertIn('planDecision', payload)
                self.assertEqual(payload['planDecision']['action']['name'], 'research')

    def test_intent_stage_fails_closed_without_llm_fallback(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from lumavest.agent_api import router
        from lumavest.config import Config

        app = FastAPI(); app.include_router(router)
        cfg = Config(); cfg.llm.api_key = 'offline-fixture'
        with patch('lumavest.agent_api.config.load', return_value=cfg), \
             patch('lumavest.agent_api.LLMGateway.chat_json', side_effect=RuntimeError('provider down')):
            with TestClient(app) as client:
                response = client.post('/api/agent/intent', json={'query': '看看今天A股实时行情'})
        self.assertEqual(response.status_code, 502)
        self.assertIn('意图识别失败', response.text)

    def test_session_replay_includes_native_lasp_only_run_without_agent_store_reads(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient

        from lumavest.agent_api import router
        from lumavest.app_server import AppServer, SqliteProtocolStore

        server = AppServer(SqliteProtocolStore())
        run_id = 'run-native-session-replay'
        task = server.store.create_task(self.sid, {
            'text': '分析 AAPL 的估值',
            'runId': run_id,
            'internalMarker': 'must-not-be-projected',
        })
        server.store.append_event(task.task_id, 'widget.emit', {
            'widget': {'id': 'summary', 'type': 'text', 'data': {'text': '估值结论'}},
        })
        server.store.append_event(task.task_id, 'run.end', {'runId': run_id, 'status': 'completed'})
        server.runtime_store.save_checkpoint(
            run_id, {'state': {'phase': 'done'}, 'graph_version': '1'}, 'completed',
        )
        app = FastAPI()
        app.include_router(router)

        with patch('lumavest.agent_api._lasp_server', return_value=server), \
             patch('lumavest.agent_api.agent_store.load_checkpoint', side_effect=AssertionError('legacy checkpoint read')), \
             patch('lumavest.agent_api.agent_store.replay', side_effect=AssertionError('legacy replay read')), \
             TestClient(app) as client:
            response = client.get(f'/api/agent/sessions/{self.sid}/replay')

        self.assertEqual(response.status_code, 200, response.text)
        payload = response.json()
        self.assertEqual(payload['sessionId'], self.sid)
        self.assertEqual(len(payload['runs']), 1)
        projected = payload['runs'][0]
        self.assertEqual(projected['runId'], run_id)
        self.assertEqual(projected['query'], '分析 AAPL 的估值')
        self.assertEqual(projected['status'], 'done')
        self.assertEqual(projected['widgets'][0]['data']['text'], '估值结论')
        self.assertNotIn('input', projected)
        self.assertNotIn('must-not-be-projected', response.text)

    def test_session_replay_deduplicates_lasp_task_for_existing_legacy_run(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient

        from lumavest.agent_api import router
        from lumavest.app_server import AppServer, SqliteProtocolStore

        run_id = store.create_run('legacy query wins', session_id=self.sid)
        server = AppServer(SqliteProtocolStore())
        task = server.store.create_task(self.sid, {
            'text': 'native duplicate query',
            'runId': run_id,
        })
        server.store.append_event(task.task_id, 'run.end', {'runId': run_id, 'status': 'completed'})
        server.runtime_store.save_checkpoint(
            run_id, {'state': {'phase': 'done'}, 'graph_version': '1'}, 'completed',
        )
        app = FastAPI()
        app.include_router(router)

        with patch('lumavest.agent_api._lasp_server', return_value=server), \
             patch('lumavest.agent_api._sync_lasp_replay', return_value=task.task_id), \
             TestClient(app) as client:
            response = client.get(f'/api/agent/sessions/{self.sid}/replay')

        self.assertEqual(response.status_code, 200, response.text)
        runs = response.json()['runs']
        self.assertEqual([item['runId'] for item in runs], [run_id])
        self.assertEqual(runs[0]['query'], 'legacy query wins')

    def test_session_replay_continues_to_lasp_tasks_after_legacy_projection_failure(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient

        from lumavest.agent_api import router
        from lumavest.app_server import AppServer, SqliteProtocolStore

        store.create_run('broken legacy projection', session_id=self.sid)
        server = AppServer(SqliteProtocolStore())
        task = server.store.create_task(self.sid, {
            'text': 'independent native task',
            'runId': 'run-independent-native-task',
        })
        app = FastAPI()
        app.include_router(router)

        with patch('lumavest.agent_api._lasp_server', return_value=server), \
             patch('lumavest.agent_api._sync_lasp_replay', side_effect=RuntimeError('legacy projection failed')), \
             TestClient(app) as client:
            response = client.get(f'/api/agent/sessions/{self.sid}/replay')

        self.assertEqual(response.status_code, 200, response.text)
        runs = response.json()['runs']
        self.assertEqual([item['runId'] for item in runs], ['run-independent-native-task'])
        self.assertEqual(runs[0]['query'], 'independent native task')

    def test_session_replay_sorts_legacy_and_lasp_runs_by_creation_time(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient

        from lumavest.agent_api import router
        from lumavest.app_server import AppServer, SqliteProtocolStore

        legacy_run_id = store.create_run('later legacy run', session_id=self.sid)
        server = AppServer(SqliteProtocolStore())
        task = server.store.create_task(self.sid, {
            'text': 'earlier native run',
            'runId': 'run-earlier-native-run',
        })
        task.created_at = '2000-01-01T00:00:00+00:00'
        app = FastAPI()
        app.include_router(router)

        with patch('lumavest.agent_api._lasp_server', return_value=server), \
             patch.object(server.store, 'list_tasks', return_value=[task]), \
             patch('lumavest.agent_api._sync_lasp_replay', return_value=None), \
             TestClient(app) as client:
            response = client.get(f'/api/agent/sessions/{self.sid}/replay')

        self.assertEqual(response.status_code, 200, response.text)
        run_ids = [item['runId'] for item in response.json()['runs']]
        self.assertEqual(run_ids, ['run-earlier-native-run', legacy_run_id])

    def test_replay_uses_done_for_completed_checkpoint(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from lumavest.agent_api import router

        app = FastAPI(); app.include_router(router)
        agent_store.checkpoint(self.rid, {'state': {}, 'graph_version': '1'}, 'completed')
        with TestClient(app) as client:
            replay = client.get(f'/api/agent/runs/{self.rid}/replay')
        self.assertEqual(replay.status_code, 200, replay.text)
        self.assertEqual(replay.json()['status'], 'done')
        self.assertFalse(replay.json()['resumable'])

    def test_api_approval_rejection_and_expiry(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from lumavest.agent_api import router
        app = FastAPI(); app.include_router(router)
        with TestClient(app) as client:
            agent_store.checkpoint(self.rid, {
                'state': {
                    'approval_request': {'tool': 'portfolio.write', 'expiresAt': time.time() + 60},
                    'pending_approval': {'tool': 'portfolio.write'},
                },
                'graph_version': '1',
            }, 'awaiting_confirmation')
            rejected = client.post(f'/api/agent/runs/{self.rid}/reject',
                                   json={'toolId': 'portfolio.write', 'reason': 'not now'})
            self.assertEqual(rejected.status_code, 200, rejected.text)
            self.assertEqual(agent_store.load_checkpoint(self.rid)[1], 'failed')
            events = agent_store.replay(self.rid)
            self.assertEqual(events[-1]['event'], 'approval.rejected')

            agent_store.checkpoint(self.rid, {
                'state': {
                    'approval_request': {'tool': 'portfolio.write', 'expiresAt': time.time() - 1},
                    'last_action': {'kind': 'tool', 'name': 'portfolio.write', 'args': {}},
                },
                'graph_version': '1',
            }, 'awaiting_confirmation')
            expired = client.post(f'/api/agent/runs/{self.rid}/approve',
                                  json={'toolId': 'portfolio.write'})
            self.assertEqual(expired.status_code, 409)
            self.assertEqual(agent_store.load_checkpoint(self.rid)[1], 'failed')

            action = {'kind': 'tool', 'name': 'portfolio.write', 'args': {'previewId': 'p1'}}
            action_id = args_digest(action)
            agent_store.checkpoint(self.rid, {
                'state': {
                    'approval_request': {'tool': 'portfolio.write', 'actionId': action_id,
                                         'argsDigest': args_digest(action['args']),
                                         'expiresAt': time.time() + 60},
                    'last_action': action,
                },
                'graph_version': '1',
            }, 'awaiting_confirmation')
            granted = client.post(f'/api/agent/runs/{self.rid}/approve',
                                  json={'toolId': 'portfolio.write'})
            self.assertEqual(granted.status_code, 200, granted.text)
            approved_state = agent_store.load_checkpoint(self.rid)[0]['state']
            self.assertEqual(approved_state['approved_action']['actionId'], action_id)

    def test_api_tool_execution_recovery_uses_canonical_checkpoint_transition(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from lumavest.agent_api import router

        claimed = agent_store.claim_tool_execution(
            self.rid, 'unknown-key', 'call-unknown', 'portfolio.write', 'write',
        )
        self.assertEqual(claimed['status'], 'claimed')
        action = {'kind': 'tool', 'name': 'portfolio.write', 'args': {'value': 1}}
        action_id = args_digest(action)
        agent_store.checkpoint(self.rid, {
            'state': {
                'last_action': action,
                'tool_execution_recovery': {
                    'tool': 'portfolio.write', 'actionId': action_id,
                    'callId': 'call-unknown', 'idempotencyKey': 'unknown-key',
                },
            },
            'graph_version': '1',
        }, 'awaiting_confirmation')
        app = FastAPI(); app.include_router(router)
        with TestClient(app) as client:
            response = client.post(
                f'/api/agent/runs/{self.rid}/resolve-tool',
                json={'decision': 'mark_succeeded', 'result': {'ok': True, 'data': {'manual': 1}}},
            )
        self.assertEqual(response.status_code, 200, response.text)
        state, status = agent_store.load_checkpoint(self.rid)
        self.assertEqual(status, 'awaiting_confirmation')
        self.assertNotIn('tool_execution_recovery', state['state'])
        self.assertEqual(state['state']['last_tool_result']['data']['manual'], 1)
        self.assertEqual(agent_store.replay(self.rid)[-1]['event'], 'tool.execution_resolved')

    def test_node_execution_recovery_uses_checkpoint_transition(self):
        from lumavest.agent_api import _resolve_node_execution_checkpoint

        agent_store.checkpoint(self.rid, {
            'state': {
                'current_node': 'persist',
                'execution_task': {'task_id': 'lost-task-1', 'node': 'persist', 'attempt': 1},
                'execution_recovery': {
                    'decision': 'blocked', 'reason': 'worker_lease_expired',
                    'taskId': 'lost-task-1', 'safeToRetry': False,
                },
            },
            'graph_version': '1',
        }, 'resume_blocked')
        resolved = _resolve_node_execution_checkpoint(
            self.rid, 'allow_retry', checkpoint_store=agent_store,
        )
        self.assertEqual(resolved['taskId'], 'lost-task-1')
        payload, status = agent_store.load_checkpoint(self.rid)
        self.assertEqual(status, 'resume_blocked')
        self.assertEqual(payload['state']['execution_recovery_resolution']['decision'], 'allow_retry')
        self.assertNotIn('execution_recovery', payload['state'])
        self.assertEqual(agent_store.replay(self.rid)[-1]['event'], 'node.execution_resolved')

    def test_timeout_stops_worker_and_releases_active_slot(self):
        from lumavest.orchestrator import control
        class Request:
            async def is_disconnected(self): return False
        async def run():
            control.ACTIVE[self.rid] = {'cancelled':False,'session_id':self.sid}
            with patch.object(control, '_worker', slow_worker):
                return [item async for item in control.events(Request(), {'run_id':self.rid}, .1)]
        start = time.monotonic()
        result = asyncio.run(run())
        self.assertLess(time.monotonic()-start, 5)
        self.assertEqual(result[-1][0], 'run.timeout')
        self.assertNotIn(self.rid, control.ACTIVE)

    def test_sse_disconnect_detaches_without_cancelling_worker(self):
        from lumavest.orchestrator import control

        class Request:
            async def is_disconnected(self): return True

        class Output:
            def get(self, timeout=None): raise queue.Empty
            def get_nowait(self): raise queue.Empty
            def close(self): pass

        class FakeProcess:
            exitcode = 0
            pid = 12345
            def __init__(self, *args, **kwargs): self.alive_checks = 0
            def start(self): pass
            def is_alive(self):
                self.alive_checks += 1
                return self.alive_checks == 1
            def join(self): pass
            def terminate(self): pass
            def kill(self): pass

        class Context:
            Queue = staticmethod(lambda maxsize=0: Output())
            Event = staticmethod(lambda: object())
            Process = FakeProcess

        async def run():
            control.ACTIVE[self.rid] = {'cancelled': False, 'session_id': self.sid}
            with patch.object(control.mp, 'get_context', return_value=Context()):
                return [item async for item in control.events(Request(), {'run_id': self.rid}, 30)]

        result = asyncio.run(run())
        self.assertEqual(result, [])
        for _ in range(20):
            events = agent_store.replay(self.rid)
            if events and events[-1]['event'] == 'run.detached_finished':
                break
            time.sleep(0.01)
        self.assertIn('run.detached', [item['event'] for item in events])
        self.assertIn('run.detached_finished', [item['event'] for item in events])

    def test_worker_forwards_exception_diagnostic_to_parent(self):
        from lumavest.orchestrator import control

        class Output:
            def __init__(self): self.items = []
            def put(self, item): self.items.append(item)

        output = Output()
        with patch('lumavest.orchestrator.runtime.stream_run',
                   side_effect=RuntimeError('fixture worker failure')):
            with self.assertRaises(RuntimeError):
                control._worker(output, {'run_id': self.rid})

        error = next(item for item in output.items if item[0] == control.WORKER_ERROR_EVENT)
        self.assertEqual(error[1]['errorType'], 'RuntimeError')
        self.assertEqual(error[1]['message'], 'fixture worker failure')
        self.assertEqual(output.items[-1], None)
        events = agent_store.replay(self.rid)
        self.assertEqual(events[-1]['event'], 'run.worker_error')
        self.assertEqual(events[-1]['data']['errorType'], 'RuntimeError')

    def test_worker_receives_parent_database_path(self):
        from lumavest.orchestrator import control
        import os

        class Output:
            def __init__(self): self.items = []
            def put(self, item): self.items.append(item)

        output = Output()
        worker_db = str(Path(self.tmp.name) / 'worker.db')
        original = os.environ.get('LUMAVEST_DB_PATH')
        with patch('lumavest.orchestrator.runtime.stream_run', return_value=iter(())):
            try:
                control._worker(output, {'run_id': self.rid, '_db_path': worker_db})
                self.assertEqual(os.environ.get('LUMAVEST_DB_PATH'), worker_db)
            finally:
                if original is None:
                    os.environ.pop('LUMAVEST_DB_PATH', None)
                else:
                    os.environ['LUMAVEST_DB_PATH'] = original

    def test_worker_terminal_state_starts_one_background_resume(self):
        from lumavest.orchestrator import control

        created = []

        class FakeProcess:
            def __init__(self, target, args, daemon):
                created.append((target, args, daemon))
                self.exitcode = 0

            def start(self):
                return None

            def join(self):
                return None

        class FakeContext:
            Process = FakeProcess

            @staticmethod
            def Event():
                return object()

        with patch.object(control, 'ACTIVE', {}), \
             patch.object(control.agent_store, 'load_checkpoint',
                          return_value=({'query': 'resume me'}, 'awaiting_execution')), \
            patch.object(control.mp, 'get_context', return_value=FakeContext()):
            self.assertTrue(control.resume_async_run(self.rid))
            self.assertEqual(created[0][1][0], self.rid)
            self.assertIsNotNone(created[0][1][1])
            self.assertIs(created[0][0], control._background_resume_worker)
            for _ in range(20):
                if self.rid not in control.ACTIVE:
                    break
                time.sleep(0.01)
            events = agent_store.replay(self.rid)
            self.assertEqual([item['event'] for item in events[-2:]],
                             ['run.resume_started', 'run.resume_finished'])

    def test_background_resume_failure_is_written_to_checkpoint(self):
        from lumavest.orchestrator import control

        agent_store.checkpoint(self.rid, {
            'state': {'query': 'resume me'}, 'graph_version': '1',
        }, 'awaiting_execution')
        control._record_background_failure(self.rid, 'worker crashed')
        state, status = agent_store.load_checkpoint(self.rid)
        self.assertEqual(status, 'failed')
        self.assertEqual(state['state']['node_error']['type'], 'BackgroundResumeError')
        self.assertIn('worker crashed', state['state']['node_error']['message'])

    def test_background_resume_retry_is_bounded_and_backed_off(self):
        from lumavest.orchestrator import control

        agent_store.checkpoint(self.rid, {
            'state': {'query': 'resume me', 'node_error': {
                'type': 'BackgroundResumeError', 'message': 'temporary',
            }}, 'graph_version': '1',
            'background_resume_attempt': 1,
        }, 'failed')
        delay = control._prepare_background_retry(self.rid)
        self.assertEqual(delay, 2.0)
        payload, status = agent_store.load_checkpoint(self.rid)
        self.assertEqual(status, 'awaiting_execution')
        self.assertEqual(payload['background_resume_attempt'], 2)

        agent_store.checkpoint(self.rid, payload, 'failed')
        payload['background_resume_attempt'] = control.MAX_BACKGROUND_RESUMES
        agent_store.checkpoint(self.rid, payload, 'failed')
        self.assertIsNone(control._prepare_background_retry(self.rid))

    def test_background_resume_lock_is_owned_and_idempotent(self):
        from lumavest.orchestrator import control

        self.assertTrue(control._acquire_resume_lock(self.rid, 'owner-1'))
        self.assertFalse(control._acquire_resume_lock(self.rid, 'owner-2'))
        self.assertTrue(control._acquire_resume_lock(self.rid, 'owner-1'))
        control._release_resume_lock(self.rid, 'owner-2')
        self.assertFalse(control._acquire_resume_lock(self.rid, 'owner-2'))
        control._release_resume_lock(self.rid, 'owner-1')
        self.assertTrue(control._acquire_resume_lock(self.rid, 'owner-2'))
        control._release_resume_lock(self.rid, 'owner-2')

    def test_background_resume_lock_renews_only_for_owner(self):
        from lumavest.orchestrator import control

        self.assertTrue(control._acquire_resume_lock(self.rid, 'owner-1', lease_sec=1))
        self.assertTrue(control._renew_resume_lock(self.rid, 'owner-1', lease_sec=10))
        self.assertFalse(control._renew_resume_lock(self.rid, 'owner-2', lease_sec=10))
        control._release_resume_lock(self.rid, 'owner-1')

    def test_background_resume_lock_loss_cancels_current_process(self):
        from lumavest.orchestrator import control
        import threading

        stop = threading.Event()
        cancel = threading.Event()
        lost = threading.Event()
        with patch.object(control, '_renew_resume_lock', return_value=False), \
             patch.object(control, 'BACKGROUND_LOCK_SEC', 0):
            thread = threading.Thread(
                target=control._resume_lock_heartbeat,
                args=('run-lock-loss', 'owner-1', stop, cancel, lost),
            )
            thread.start()
            thread.join(2)
        self.assertFalse(thread.is_alive())
        self.assertTrue(lost.is_set())
        self.assertTrue(cancel.is_set())


if __name__ == '__main__': unittest.main()

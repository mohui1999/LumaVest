import unittest
from types import SimpleNamespace
from unittest.mock import patch

import lumavest.agent_api as agent_api
from lumavest.agent_api import (
    _rebuild_widgets,
    _create_lasp_runtime_run,
    _resolve_native_lasp_approval,
    _runtime_replay_projection,
)
from lumavest.app_server import InMemoryProtocolStore, ProtocolRuntimeStore
from lumavest.app_server.store import PendingRequest
from lumavest.app_server import AppServer
from lumavest.tools import args_digest


class AgentReplayTests(unittest.TestCase):
    def test_native_lasp_run_factory_does_not_create_legacy_agent_run(self):
        with patch.object(agent_api.store, 'create_run', side_effect=AssertionError('legacy run write')):
            run_id = _create_lasp_runtime_run('研究', 'session-native')
        self.assertTrue(run_id.startswith('run-'))

    def test_rebuilds_widgets_and_applies_patches_for_legacy_runs(self):
        widgets = _rebuild_widgets('run-1', [
            {'event': 'widget.emit', 'data': {
                'widget': {'id': 'risk', 'type': 'NoteBlock', 'state': 'ready', 'data': {'score': 1}},
            }},
            {'event': 'widget.patch', 'data': {
                'id': 'risk', 'dataPath': 'score', 'value': 2, 'state': 'updated',
            }},
        ])
        self.assertEqual(widgets, [{
            'id': 'risk', 'type': 'NoteBlock', 'state': 'updated', 'data': {'score': 2},
        }])

    def test_runtime_replay_projection_reads_protocol_events_and_checkpoint(self):
        store = InMemoryProtocolStore()
        store.create_session(session_id='session-runtime-replay')
        task = store.create_task('session-runtime-replay', {'text': '研究'})
        store.assign_task_run(task.task_id, 'run-runtime-replay')
        store.append_event(
            task.task_id,
            'run.end',
            {'runId': 'run-runtime-replay', 'status': 'completed'},
        )
        runtime_store = ProtocolRuntimeStore(store)
        runtime_store.save_checkpoint(
            'run-runtime-replay',
            {'status': 'done', 'state': {'phase': 'completed'}},
            'done',
        )
        server = SimpleNamespace(store=store, runtime_store=runtime_store)

        with patch.object(agent_api, '_lasp_server', return_value=server):
            projection = _runtime_replay_projection('run-runtime-replay')

        self.assertIsNotNone(projection)
        self.assertEqual(projection['taskId'], task.task_id)
        self.assertEqual(projection['events'][0]['event'], 'run.end')
        self.assertEqual(projection['checkpoint']['state']['phase'], 'completed')

    def test_run_replay_prefers_runtime_projection_over_legacy_events(self):
        runtime_projection = {
            'taskId': 'task-runtime-replay',
            'events': [{
                'event': 'run.end',
                'data': {'runId': 'run-runtime-replay', 'status': 'completed'},
                'sequence': 1,
            }],
            'checkpoint': {'status': 'done', 'state': {'phase': 'completed'}},
            'checkpointStatus': 'done',
        }
        with patch.object(agent_api, '_sync_lasp_replay', return_value='task-runtime-replay'), \
             patch.object(agent_api, '_runtime_replay_projection', return_value=runtime_projection), \
             patch.object(agent_api, '_runtime_widgets', return_value=[]), \
             patch.object(agent_api, '_protocol_replay', return_value=[]), \
             patch.object(agent_api.agent_store, 'replay', return_value=[{
                 'event': 'legacy.event', 'data': {'legacy': True}, 'sequence': 1,
             }]), \
             patch.object(agent_api.store, 'query_rows', return_value=[{
                 'query': '研究', 'session_id': 'session-runtime-replay',
             }]):
            result = agent_api.replay('run-runtime-replay')

        self.assertEqual(result['items'][0]['itemType'], 'run.end')
        self.assertEqual(result['status'], 'done')

    def test_native_approval_resolver_uses_runtime_store_not_agent_store(self):
        store = InMemoryProtocolStore()
        session = store.create_session(session_id='session-native-approval')
        task = store.create_task(session.session_id, {'text': '审批'})
        store.assign_task_run(task.task_id, 'run-native-approval')
        server = AppServer(store)
        runtime_store = server.runtime_store
        action = {
            'kind': 'tool', 'name': 'portfolio.write', 'args': {'symbol': 'AAPL'},
        }
        action_id = args_digest(action)
        args_digest_value = args_digest(action['args'])
        checkpoint = {
            'status': 'awaiting_confirmation',
            'state': {
                'last_action': action,
                'approval_request': {
                    'approvalId': 'approval-native-1',
                    'actionId': action_id,
                    'tool': 'portfolio.write',
                    'argsDigest': args_digest_value,
                },
                'policy_decision': {
                    'allowed': True,
                    'decisionId': 'decision-native-1',
                    'action': {'actionId': action_id, 'argsDigest': args_digest_value},
                },
            },
        }
        runtime_store.save_checkpoint('run-native-approval', checkpoint, 'awaiting_confirmation')
        request = PendingRequest(
            request_id='approval-native-1', request_type='approval',
            session_id=session.session_id, task_id=task.task_id,
            payload={
                'approvalId': 'approval-native-1', 'actionId': action_id,
                'tool': 'portfolio.write', 'argsDigest': args_digest_value,
            },
        )
        store.save_pending_request(request)

        with patch.object(agent_api, '_lasp_server', return_value=server), \
             patch.object(agent_api.agent_store, 'load_checkpoint',
                          side_effect=AssertionError('legacy checkpoint read')):
            _resolve_native_lasp_approval(request, 'approved', None)

        restored, status = runtime_store.load_checkpoint('run-native-approval')
        self.assertEqual(status, 'awaiting_confirmation')
        self.assertEqual(restored['state']['approved_action']['actionId'], action_id)
        self.assertEqual(
            runtime_store.claim_approval(
                'run-native-approval', 'approval-native-1', action_id, 'portfolio.write',
            )['status'],
            'approved',
        )
        self.assertIn(
            'approval.granted',
            [event.event_type for event in store.replay_events(task.task_id)],
        )


if __name__ == '__main__':
    unittest.main()

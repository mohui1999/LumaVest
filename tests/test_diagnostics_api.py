"""Settings diagnostics: run list, timeline, logs."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import lumavest.agent_api as agent_api


class DiagnosticsApiTests(unittest.TestCase):
    def test_diag_timeline_reads_item_payload(self):
        timeline = agent_api._diag_timeline([
            {
                'itemType': 'tool.call',
                'sequence': 3,
                'payload': {'tool': 'market.quote', 'status': 'running'},
            },
            {'itemType': 'trace.span', 'sequence': 4, 'payload': {'name': 'ignored'}},
            {'itemType': 'run.end', 'sequence': 5, 'payload': {'status': 'done'}},
        ])
        self.assertEqual([row['event'] for row in timeline], ['tool.call', 'run.end'])
        self.assertEqual(timeline[0]['summary'], 'tool=market.quote · status=running')
        self.assertEqual(timeline[0]['sequence'], 3)

    def test_span_tree_serializes_children(self):
        from lumavest.agent_runtime.replay import ReplaySpan

        child = ReplaySpan('c1', 'r1', 'tool', 'market.quote', 'ok', 12)
        root = ReplaySpan('r1', None, 'run', 'agent.run', 'ok', 40, children=[child])
        tree = agent_api._span_tree(root)
        self.assertEqual(tree['spanId'], 'r1')
        self.assertEqual(tree['children'][0]['name'], 'market.quote')
        self.assertEqual(tree['children'][0]['durationMs'], 12)

    def test_diagnostics_logs_tails_local_file(self):
        with tempfile.TemporaryDirectory() as directory:
            log_dir = Path(directory) / 'logs'
            log_dir.mkdir()
            log_path = log_dir / 'agent.log'
            log_path.write_text('\n'.join(f'line-{i}' for i in range(10)), encoding='utf-8')
            with patch.object(agent_api.paths, 'data_dir', return_value=Path(directory)):
                result = agent_api.diagnostics_logs(source='agent', tail=3)
            self.assertTrue(result['exists'])
            self.assertTrue(result['truncated'])
            self.assertEqual(result['lines'], ['line-7', 'line-8', 'line-9'])
            self.assertEqual(result['totalLines'], 10)

    def test_diagnostics_logs_rejects_unknown_source(self):
        from fastapi import HTTPException

        with self.assertRaises(HTTPException) as ctx:
            agent_api.diagnostics_logs(source='secrets')
        self.assertEqual(ctx.exception.status_code, 422)

    def test_diagnostics_runs_merges_legacy_and_lasp(self):
        legacy = [{
            'run_id': 'run-legacy', 'session_id': 'sess-1', 'query': '持仓体检',
            'status': 'done', 'created_at': '2026-01-02 10:00:00',
            'finished_at': None, 'error': None, 'tokens_used': 12, 'intent': 'POSITION_REVIEW',
        }]
        lasp = [{
            'task_id': 'task-1', 'session_id': 'sess-2', 'run_id': 'run-lasp',
            'status': 'completed',
            'input_json': json.dumps({'text': '看一下 AAPL'}),
            'created_at': '2026-01-03 10:00:00', 'updated_at': '2026-01-03 10:01:00',
        }]
        with patch.object(agent_api.store, 'recent_runs', return_value=legacy), \
             patch.object(agent_api.store, 'query_rows', return_value=lasp), \
             patch.object(agent_api.paths, 'data_dir', return_value=Path('/tmp/lumavest-diag')):
            result = agent_api.diagnostics_runs(limit=10)
        ids = [row['runId'] for row in result['rows']]
        self.assertEqual(ids, ['run-lasp', 'run-legacy'])
        self.assertEqual(result['rows'][0]['query'], '看一下 AAPL')
        self.assertEqual(result['rows'][1]['intent'], 'POSITION_REVIEW')


if __name__ == '__main__':
    unittest.main()

import unittest
from unittest.mock import patch


class ApiPreviewConfirmTests(unittest.TestCase):
    def test_api_confirm_uses_gated_ledger_commit(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from lumavest.agent_api import router

        app = FastAPI()
        app.include_router(router)
        with TestClient(app) as client:
            with patch("lumavest.agent_api.preview", return_value={"run_id": "run-1"}), \
                 patch("lumavest.agent_api._lasp_server") as lasp, \
                 patch(
                     "lumavest.agent_runtime.ingest_commit.gated_ledger_commit",
                     return_value={
                         "ok": True,
                         "data": {"ok": True},
                         "runId": "run-1",
                         "financialAudit": {"confirm": {"stepId": "fas_confirm"},
                                            "mutate": {"stepId": "fas_mutate"}},
                     },
                 ) as gated:
                lasp.return_value.runtime_store = None
                response = client.post(
                    "/api/agent/previews/p1/confirm",
                    json={"revision": 1, "actor": "user"},
                )
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["runId"], "run-1")
        self.assertEqual(body["financialAudit"]["mutate"]["stepId"], "fas_mutate")
        gated.assert_called_once()
        self.assertEqual(gated.call_args.kwargs.get("actor"), "user")


if __name__ == "__main__":
    unittest.main()

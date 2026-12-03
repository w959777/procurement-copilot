import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient

from app import create_app

PURCHASE = {"title": "CRM 续费", "category": "software", "amount": 10000,
            "purpose": "客户管理", "quotes": 2, "handles_data": True,
            "data_review": True, "urgent": False}
DECISION = {"decision": "approved", "reviewer": "演示审核人", "note": "已核对申请材料"}
MODEL_ENV = {"PROCUREMENT_LLM_URL": "https://example.test/v1/chat/completions",
             "PROCUREMENT_LLM_MODEL": "test", "PROCUREMENT_LLM_KEY": "test"}


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(tempfile.TemporaryDirectory())
        self.path = Path(temp) / "test.sqlite3"
        self.app = create_app(self.path)
        self.enterContext(patch.dict("os.environ", {"PROCUREMENT_LLM_URL": ""}))
        self.client = self.enterContext(TestClient(self.app))

    def submit(self, **changes):
        response = self.client.post("/api/reviews", json={**PURCHASE, **changes})
        self.assertEqual(response.status_code, 201)
        return response.json()

    def test_submit_review_and_persist(self):
        record = self.submit()
        self.assertIsNone(record["decision"])
        self.assertEqual(record["assessment"]["draft_mode"], "template")
        path = f'/api/reviews/{record["id"]}'
        self.assertEqual(self.client.post(path + "/decision", json=DECISION).status_code, 200)
        self.assertEqual(self.client.post(path + "/decision", json=DECISION).status_code, 409)
        with TestClient(create_app(self.path)) as restarted:
            self.assertEqual(restarted.get(path).json()["reviewer"], DECISION["reviewer"])
            self.assertEqual(restarted.get("/api/reviews").json()[0]["decision"], "approved")

    def test_missing_documents_can_only_be_returned(self):
        record = self.submit(quotes=1, data_review=False, urgent=True)
        self.assertTrue(record["assessment"]["urgent"])
        self.assertEqual(record["assessment"]["outcome"], "needs_info")
        path = f'/api/reviews/{record["id"]}/decision'
        self.assertEqual(self.client.post(path, json=DECISION).status_code, 409)
        returned = self.client.post(path, json={**DECISION, "decision": "returned"})
        self.assertEqual(returned.json()["decision"], "returned")

    def test_urgent_complete_requires_human_review(self):
        record = self.submit(urgent=True)
        self.assertEqual(record["assessment"]["outcome"], "manual_review")
        self.assertIsNone(record["decision"])

    def test_one_concurrent_decision_wins(self):
        record = self.submit()
        path = f'/api/reviews/{record["id"]}/decision'
        with ThreadPoolExecutor(max_workers=2) as pool:
            requests = [pool.submit(self.client.post, path, json=DECISION) for _ in range(2)]
        self.assertEqual(sorted(job.result().status_code for job in requests), [200, 409])

    def test_invalid_inputs_and_unknown_record(self):
        for value in [0, -1, "10000", True, 2.5]:
            with self.subTest(value=value):
                result = self.client.post("/api/reviews", json={**PURCHASE, "amount": value})
                self.assertEqual(result.status_code, 422)
        self.assertEqual(self.client.get("/api/reviews/99").status_code, 404)

    def test_saved_policy_snapshot_survives_policy_change(self):
        saved = self.submit()
        self.app.state.policy["version"] = "next"
        self.app.state.policy["clauses"][0]["text"] = "新条款"
        original = self.client.get(f'/api/reviews/{saved["id"]}').json()
        self.assertEqual(original["assessment"], saved["assessment"])

    def test_model_success_only_changes_draft(self):
        requests = []

        def respond(request):
            requests.append(request)
            return httpx.Response(200, json={"choices": [{"message": {"content": "请补齐材料。"}}]})

        client = httpx.Client(transport=httpx.MockTransport(respond))
        with patch.dict("os.environ", MODEL_ENV), patch("review.httpx.Client", return_value=client):
            record = self.submit(quotes=1)
        sent = requests[0].content.decode("utf-8")
        self.assertNotIn(PURCHASE["title"], sent)
        self.assertNotIn(PURCHASE["purpose"], sent)
        self.assertEqual(record["assessment"]["draft_mode"], "model")
        self.assertEqual(record["assessment"]["outcome"], "needs_info")
        self.assertIsNone(record["decision"])

    def test_model_timeout_and_invalid_payload_fall_back(self):
        with patch.dict("os.environ", MODEL_ENV), patch("review.httpx.Client") as client:
            post = client.return_value.__enter__.return_value.post
            invalid = httpx.Response(200, request=httpx.Request("POST", MODEL_ENV["PROCUREMENT_LLM_URL"]),
                                     json={"bad": True})
            post.side_effect = [httpx.ReadTimeout("test"), invalid]
            for _ in range(2):
                record = self.submit()
                self.assertEqual(record["assessment"]["draft_mode"], "fallback")
                self.assertEqual(record["assessment"]["outcome"], "ready")


if __name__ == "__main__":
    unittest.main()

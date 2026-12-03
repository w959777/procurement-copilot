import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from app import create_app


class OperationsTests(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(tempfile.TemporaryDirectory())
        self.path = Path(temp) / "operations.sqlite3"
        self.enterContext(patch.dict("os.environ", {"PROCUREMENT_LLM_URL": ""}))
        self.client = self.enterContext(TestClient(create_app(self.path)))
        self.suppliers = [self.post("/api/suppliers", {"name": name, "contact": "Demo"})["id"]
                          for name in ["Supplier A", "Supplier B"]]
        self.review_id = self.post("/api/reviews", {
            "title": "IT equipment", "category": "equipment", "amount": 14000, "purpose": "Replace stock",
            "quotes": 2, "handles_data": False, "data_review": False, "urgent": False,
        })["id"]
        self.review_path = f"/api/reviews/{self.review_id}"
        self.quote_id = self.quote(self.suppliers[0], 1_300_050)["id"]
        self.order_data = {
            "quote_id": self.quote_id, "buyer": "Buyer", "selection_reason": "Better lead time",
            "lines": [{"name": "Laptop", "quantity": 3, "unit_price_fen": 400_000},
                      {"name": "Dock", "quantity": 2, "unit_price_fen": 50_025}],
        }

    def post(self, url, data, status=201):
        result = self.client.post(url, json=data)
        self.assertEqual(result.status_code, status, result.text)
        return result.json()

    def quote(self, supplier, amount, status=201):
        return self.post(self.review_path + "/quotes", {"supplier_id": supplier, "reference": f"Q-{supplier}",
                         "total_fen": amount, "lead_days": 4}, status)

    def approve(self):
        self.post(self.review_path + "/decision", {"decision": "approved", "reviewer": "Approver",
                  "note": "Checked budget"}, 200)

    def issue(self, status=201, **updates):
        return self.post(self.review_path + "/orders", {**self.order_data, **updates}, status)

    def setup_order(self):
        self.quote(self.suppliers[1], 1_375_000)
        self.approve()
        order = self.issue()
        self.order_path = f'/api/orders/{order["id"]}'
        return order

    def event(self, kind, reference, status=201, **fields):
        return self.post(self.order_path + "/events", dict(kind=kind, actor="Operator", reference=reference, **fields), status)

    def test_sourcing_requires_approval_comparison_and_matching_budget(self):
        self.issue(409)
        self.post("/api/suppliers", {"name": "supplier a", "contact": "Demo"}, 409)
        self.quote(self.suppliers[0], 1_300_050, 409)
        self.approve()
        self.issue(409)
        expensive = self.quote(self.suppliers[1], 1_450_000)
        self.issue(409, quote_id=expensive["id"], lines=[{"name": "Equipment", "quantity": 1, "unit_price_fen": 1_450_000}])
        self.issue(409, lines=[{"name": "Equipment", "quantity": 1, "unit_price_fen": 123}])
        self.assertEqual(self.issue()["total_fen"], 1_300_050)
        self.issue(409)
        self.quote(self.suppliers[1], 1_375_000, 409)

    def test_partial_receipt_return_invoice_payment_and_closure(self):
        order = self.setup_order()
        docks = {"line": 2, "quantity": 2}
        laptops = {"line": 1, "quantity": 3}
        self.event("invoice", "I-1", 409, lines=[{**docks, "unit_price_fen": 50_025}])
        self.event("receipt", "R-1", lines=[docks, {"line": 1, "quantity": 2}])
        self.event("receipt", "r-1", 409, lines=[{"line": 1, "quantity": 1}])
        self.event("receipt", "R-2", 409, lines=[laptops])
        self.event("return", "RT-1", lines=[{"line": 2, "quantity": 1}])
        self.event("close", "C-1", 409, note="Unreconciled receipts")
        self.event("invoice", "I-1", 409, lines=[{"line": 2, "quantity": 1, "unit_price_fen": 50_000}])
        first = self.event("invoice", "I-1", lines=[{"line": 2, "quantity": 1, "unit_price_fen": 50_025}])
        invoice_id = first["invoices"][0]["id"]
        self.event("return", "RT-2", 409, lines=[{"line": 2, "quantity": 1}])
        self.event("payment", "P-1", 409, invoice_id=invoice_id, amount_fen=50_026)
        partial = self.event("payment", "P-1", invoice_id=invoice_id, amount_fen=20_000)
        self.assertEqual(partial["open_payable_fen"], 30_025)
        self.event("payment", "P-2", invoice_id=invoice_id, amount_fen=30_025)
        self.event("receipt", "R-2", lines=[{"line": 1, "quantity": 1}, {"line": 2, "quantity": 1}])
        second = self.event("invoice", "I-2", lines=[{**laptops, "unit_price_fen": 400_000},
                            {"line": 2, "quantity": 1, "unit_price_fen": 50_025}])
        self.event("close", "C-1", 409, note="Awaiting payment")
        self.event("payment", "P-3", invoice_id=second["invoices"][1]["id"], amount_fen=1_250_025)
        self.assertTrue(self.event("close", "C-1", note="All goods and accounts reconciled")["closed"])
        self.event("return", "RT-3", 409, lines=[{"line": 2, "quantity": 1}])
        with TestClient(create_app(self.path)) as restarted:
            saved = restarted.get(self.order_path).json()
            self.assertEqual(saved["paid_fen"], order["total_fen"])
            self.assertFalse(saved["short_receipt"])
            self.assertEqual(len(saved["events"]), 9)

    def test_short_close_reason_and_consistency(self):
        self.setup_order()
        self.event("close", "C-1", 422)
        closed = self.event("close", "C-1", note="Supplier cannot deliver. Cancel remaining balance.")
        self.assertTrue(closed["short_receipt"])
        self.assertTrue(closed["closed"])

    def test_credit_after_invoice_allows_return_and_protects_paid_amount(self):
        self.setup_order()
        self.event("receipt", "R-1", lines=[{"line": 2, "quantity": 2}])
        invoiced = self.event("invoice", "I-1", lines=[{"line": 2, "quantity": 2, "unit_price_fen": 50_025}])
        invoice_id = invoiced["invoices"][0]["id"]
        self.event("payment", "P-1", invoice_id=invoice_id, amount_fen=50_025)
        self.event("credit", "CN-1", 409, invoice_id=invoice_id, note="Damaged goods",
                   lines=[{"line": 2, "quantity": 2}])
        credited = self.event("credit", "CN-1", invoice_id=invoice_id, note="Damaged goods",
                              lines=[{"line": 2, "quantity": 1}])
        self.assertEqual(credited["invoiced_fen"], 50_025)
        self.assertEqual(credited["open_payable_fen"], 0)
        self.event("return", "RT-1", lines=[{"line": 2, "quantity": 1}])
        self.assertTrue(self.event("close", "C-1", note="One item accepted; cancel open lines")["closed"])

    def test_invalid_multiline_receipt_is_atomic(self):
        self.setup_order()
        self.event("receipt", "R-1", 409, lines=[{"line": 1, "quantity": 2}, {"line": 2, "quantity": 3}])
        saved = self.client.get(self.order_path).json()
        self.assertEqual([line["received"] for line in saved["lines"]], [0, 0])
        self.assertEqual(saved["events"], [])

    def test_support_query_requires_token_and_limits_fields(self):
        order = self.setup_order()
        url = f'/api/support/orders/{order["id"]}'
        with patch.dict("os.environ", {"PROCUREMENT_SUPPORT_TOKEN": "support-test"}):
            self.assertEqual(self.client.get(url).status_code, 403)
            self.event("receipt", "R-1", lines=[{"line": 1, "quantity": 2}])
            response = self.client.get(url, headers={"Authorization": "Bearer support-test"})
        response.raise_for_status()
        data = response.json()
        self.assertEqual(data["lines"][0]["received"], 2)
        self.assertGreater(data["revision"], 0)
        for field in ("events", "supplier", "selection_reason", "buyer"):
            self.assertNotIn(field, data)

    def test_concurrent_receipt_cannot_exceed_quantity(self):
        self.setup_order()

        def receive(index):
            return self.client.post(self.order_path + "/events", json={
                "kind": "receipt", "actor": "Warehouse", "reference": f"R-{index}",
                "lines": [{"line": 2, "quantity": 2}],
            }).status_code

        with ThreadPoolExecutor(max_workers=2) as workers:
            self.assertEqual(sorted(workers.map(receive, range(2))), [201, 409])


if __name__ == "__main__":
    unittest.main()

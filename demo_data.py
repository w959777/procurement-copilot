import argparse
import os
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from app import create_app


def seed(client):
    def post(path, **data):
        response = client.post(path, json=data)
        response.raise_for_status()
        return response.json()

    vendors = [
        post("/api/suppliers", name=name, contact=contact)
        for name, contact in [("北星办公设备", "sales@north.example"), ("远岸供货服务", "sales@shore.example")]
    ]
    review = post("/api/reviews", title="办公设备更新", category="equipment", amount=15000,
                  purpose="更换设计部门设备", quotes=2, handles_data=False, data_review=False, urgent=False)
    review_path = f'/api/reviews/{review["id"]}'
    quotes = [
        post(f"{review_path}/quotes", supplier_id=vendor["id"], reference=f"Q-0{index}",
             total_fen=price, lead_days=days)
        for index, (vendor, price, days) in enumerate(zip(vendors, [1_300_050, 1_280_000], [4, 12]), 1)
    ]
    post(f"{review_path}/decision", decision="approved", reviewer="审核员陈宁", note="核对预算和两份报价")
    order = post(f"{review_path}/orders", quote_id=quotes[0]["id"], buyer="采购员林嘉",
                 selection_reason="满足项目交付窗口，金额在批准预算内", lines=[
                     {"name": "笔记本电脑", "quantity": 3, "unit_price_fen": 400_000},
                     {"name": "扩展坞", "quantity": 2, "unit_price_fen": 50_025},
                 ])
    events = f'/api/orders/{order["id"]}/events'
    post(events, kind="receipt", reference="REC-01", actor="仓库周宇",
         lines=[{"line": 1, "quantity": 2}, {"line": 2, "quantity": 1}])
    matched = post(events, kind="invoice", reference="INV-01", actor="财务王晨", lines=[
        {"line": 1, "quantity": 2, "unit_price_fen": 400_000},
        {"line": 2, "quantity": 1, "unit_price_fen": 50_025},
    ])
    post(events, kind="payment", reference="PAY-01", actor="财务王晨",
         invoice_id=matched["invoices"][0]["id"], amount_fen=500_000)
    return review["id"]


def main():
    parser = argparse.ArgumentParser(description="Create a new sample purchase-to-pay SQLite database.")
    parser.add_argument("--db", type=Path, default=Path("demo.sqlite3"))
    args = parser.parse_args()
    try:
        with args.db.open("xb"):
            pass
    except FileExistsError:
        parser.error("Database already exists. Choose a new path with --db.")
    with patch.dict(os.environ, {"PROCUREMENT_LLM_URL": ""}):
        with TestClient(create_app(args.db)) as client:
            review_id = seed(client)
    print(f"Demo data: {args.db.resolve()}")
    print(f"Open /operations?review={review_id} after starting the app with this database.")


if __name__ == "__main__":
    main()

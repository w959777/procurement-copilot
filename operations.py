import hmac
import json
import os
from collections import Counter
from typing import Annotated, Literal

from fastapi import APIRouter, Body, Header, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

Name = Annotated[str, Field(min_length=1, max_length=100)]
Note = Annotated[str, Field(min_length=1, max_length=500)]
ID = Annotated[int, Field(strict=True, gt=0)]
Quantity = Annotated[int, Field(strict=True, gt=0, le=1_000_000)]
Money = Annotated[int, Field(strict=True, gt=0, le=10_000_000_000)]


class Input(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")


class Supplier(Input):
    name: Name
    contact: Name


class Quote(Input):
    supplier_id: ID
    reference: Name
    total_fen: Money
    lead_days: Annotated[int, Field(strict=True, ge=0, le=3650)]
    note: str = Field(default="", max_length=500)


class OrderLine(Input):
    name: Name
    quantity: Quantity
    unit_price_fen: Money


class Order(Input):
    quote_id: ID
    buyer: Name
    selection_reason: Note
    lines: list[OrderLine] = Field(min_length=1, max_length=30)


class MovementLine(Input):
    line: ID
    quantity: Quantity


class InvoiceLine(MovementLine):
    unit_price_fen: Money


class Operation(Input):
    actor: Name
    reference: Name
    note: str = Field(default="", max_length=500)


class Movement(Operation):
    kind: Literal["receipt", "return"]
    lines: list[MovementLine] = Field(min_length=1, max_length=30)


class Invoice(Operation):
    kind: Literal["invoice"]
    lines: list[InvoiceLine] = Field(min_length=1, max_length=30)


class Credit(Operation):
    kind: Literal["credit"]
    invoice_id: ID
    note: Note
    lines: list[MovementLine] = Field(min_length=1, max_length=30)


class Payment(Operation):
    kind: Literal["payment"]
    invoice_id: ID
    amount_fen: Money


class Close(Operation):
    kind: Literal["close"]
    note: Note


Event = Annotated[Movement | Invoice | Credit | Payment | Close, Body(discriminator="kind")]


def install_operations_schema(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS suppliers (
            id INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            name_key TEXT NOT NULL UNIQUE,
            contact TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS quotes (
            id INTEGER PRIMARY KEY,
            review_id INTEGER NOT NULL REFERENCES reviews(id),
            supplier_id INTEGER NOT NULL REFERENCES suppliers(id),
            reference TEXT NOT NULL,
            total_fen INTEGER NOT NULL,
            lead_days INTEGER NOT NULL,
            note TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE(review_id, supplier_id)
        );
        CREATE TABLE IF NOT EXISTS orders (
            id INTEGER PRIMARY KEY,
            review_id INTEGER NOT NULL UNIQUE REFERENCES reviews(id),
            quote_id INTEGER NOT NULL REFERENCES quotes(id),
            supplier_id INTEGER NOT NULL REFERENCES suppliers(id),
            payload TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS order_events (
            id INTEGER PRIMARY KEY,
            order_id INTEGER NOT NULL REFERENCES orders(id),
            kind TEXT NOT NULL,
            reference_key TEXT NOT NULL,
            payload TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE(order_id, kind, reference_key)
        );
        CREATE INDEX IF NOT EXISTS events_by_order ON order_events(order_id, id);
    """)


def require_row(db, sql, args, detail):
    row = db.execute(sql, args).fetchone()
    if row is None:
        raise HTTPException(404, detail)
    return row


def total(lines):
    return sum(line["quantity"] * line["unit_price_fen"] for line in lines)


def review_quotes(db, review_id):
    return [dict(row) for row in db.execute("""
        SELECT q.*, s.name AS supplier FROM quotes q JOIN suppliers s ON s.id = q.supplier_id
        WHERE q.review_id = ? ORDER BY q.total_fen, q.lead_days, q.id
    """, (review_id,))]


def order_state(db, order_id):
    row = require_row(db, """
        SELECT o.*, s.name AS supplier, q.reference AS quote_reference,
               json_extract(r.purchase, '$.title') AS title
        FROM orders o JOIN suppliers s ON s.id = o.supplier_id
        JOIN quotes q ON q.id = o.quote_id JOIN reviews r ON r.id = o.review_id
        WHERE o.id = ?
    """, (order_id,), "采购订单不存在")
    order = dict(row)
    order.update(json.loads(order.pop("payload")))
    order["lines"] = [
        {**line, "line": i, "received": 0, "invoiced": 0}
        for i, line in enumerate(order["lines"], 1)
    ]
    lines = {line["line"]: line for line in order["lines"]}
    events = []
    invoices = {}
    closed = False
    for event_row in db.execute(
        "SELECT id, payload, created_at FROM order_events WHERE order_id = ? ORDER BY id", (order_id,)
    ):
        event = {"id": event_row["id"], "created_at": event_row["created_at"],
                 **json.loads(event_row["payload"])}
        events.append(event)
        if event["kind"] in {"receipt", "return"}:
            sign = 1 if event["kind"] == "receipt" else -1
            for item in event["lines"]:
                lines[item["line"]]["received"] += sign * item["quantity"]
        elif event["kind"] == "invoice":
            invoices[event["id"]] = {**event, "total_fen": total(event["lines"]), "credited_fen": 0,
                                     "paid_fen": 0, "lines": [dict(item, credited=0) for item in event["lines"]]}
            for item in event["lines"]:
                lines[item["line"]]["invoiced"] += item["quantity"]
        elif event["kind"] == "credit":
            invoice = invoices[event["invoice_id"]]
            invoice_lines = {item["line"]: item for item in invoice["lines"]}
            for item in event["lines"]:
                invoice_line = invoice_lines[item["line"]]
                invoice_line["credited"] += item["quantity"]
                invoice["credited_fen"] += item["quantity"] * invoice_line["unit_price_fen"]
                lines[item["line"]]["invoiced"] -= item["quantity"]
        elif event["kind"] == "payment":
            invoices[event["invoice_id"]]["paid_fen"] += event["amount_fen"]
        elif event["kind"] == "close":
            closed = True
    order["events"] = events
    order["invoices"] = list(invoices.values())
    order["closed"] = closed
    order["total_fen"] = total(order["lines"])
    for invoice in invoices.values():
        invoice["balance_fen"] = invoice["total_fen"] - invoice["credited_fen"] - invoice["paid_fen"]
    order["invoiced_fen"] = sum(invoice["total_fen"] - invoice["credited_fen"] for invoice in invoices.values())
    order["paid_fen"] = sum(invoice["paid_fen"] for invoice in invoices.values())
    order["open_payable_fen"] = order["invoiced_fen"] - order["paid_fen"]
    order["short_receipt"] = any(line["received"] < line["quantity"] for line in lines.values())
    order["unbilled_receipt"] = any(line["received"] > line["invoiced"] for line in lines.values())
    return order


def operation_check(order, event):
    if order["closed"]:
        raise HTTPException(409, "订单已经结案")
    if isinstance(event, (Movement, Invoice)):
        lines = {line["line"]: line for line in order["lines"]}
        counts = Counter(item.line for item in event.lines)
        for item in event.lines:
            line = lines.get(item.line)
            if line is None or counts[item.line] > 1:
                raise HTTPException(409, "单据行不存在或重复")
            if event.kind == "receipt" and line["received"] + item.quantity > line["quantity"]:
                raise HTTPException(409, f"第 {item.line} 行超出订购数量")
            if event.kind == "return" and line["received"] - item.quantity < line["invoiced"]:
                raise HTTPException(409, f"第 {item.line} 行退货量超过未开票实收数量")
            if isinstance(event, Invoice):
                if item.unit_price_fen != line["unit_price_fen"]:
                    raise HTTPException(409, f"第 {item.line} 行发票单价与采购订单不符")
                if item.quantity + line["invoiced"] > line["received"]:
                    raise HTTPException(409, f"第 {item.line} 行开票数量超过未开票实收数量")
    elif isinstance(event, (Credit, Payment)):
        invoice = next((invoice for invoice in order["invoices"] if invoice["id"] == event.invoice_id), None)
        if invoice is None:
            raise HTTPException(404, "本订单没有该发票")
        if isinstance(event, Payment):
            if event.amount_fen > invoice["balance_fen"]:
                raise HTTPException(409, "付款金额超过发票未付余额")
        else:
            lines = {item["line"]: item for item in invoice["lines"]}
            counts = Counter(item.line for item in event.lines)
            credit_amount = 0
            for item in event.lines:
                line = lines.get(item.line)
                if line is None or counts[item.line] > 1:
                    raise HTTPException(409, "贷项对应的发票行不存在或重复")
                if item.quantity > line["quantity"] - line["credited"]:
                    raise HTTPException(409, f"第 {item.line} 行冲销数量超过原发票可冲销数量")
                credit_amount += item.quantity * line["unit_price_fen"]
            if credit_amount > invoice["balance_fen"]:
                raise HTTPException(409, "贷项超过未付余额，已付退款需单独处理")
    elif order["unbilled_receipt"] or order["open_payable_fen"]:
        raise HTTPException(409, "请先核对全部实收并结清应付款")


def create_operations_router(connect, timestamp):
    router = APIRouter(prefix="/api", tags=["采购执行"])

    @router.get("/suppliers")
    def suppliers():
        with connect() as db:
            return [dict(row) for row in db.execute("SELECT id, name, contact FROM suppliers ORDER BY name")]

    @router.post("/suppliers", status_code=201)
    def register_supplier(value: Supplier):
        with connect() as db:
            cursor = db.execute(
                "INSERT INTO suppliers (name, name_key, contact) VALUES (?, ?, ?) ON CONFLICT(name_key) DO NOTHING",
                (value.name, value.name.casefold(), value.contact),
            )
            if not cursor.rowcount:
                raise HTTPException(409, "供应商名称已存在")
            return {"id": cursor.lastrowid, **value.model_dump()}

    @router.get("/reviews/{review_id}/sourcing")
    def sourcing(review_id: int):
        with connect() as db:
            require_row(db, "SELECT id FROM reviews WHERE id = ?", (review_id,), "申请不存在")
            order = db.execute("SELECT id FROM orders WHERE review_id = ?", (review_id,)).fetchone()
            return {"quotes": review_quotes(db, review_id), "order_id": order["id"] if order else None}

    @router.post("/reviews/{review_id}/quotes", status_code=201)
    def add_quote(review_id: int, value: Quote):
        with connect() as db:
            db.execute("BEGIN IMMEDIATE")
            review = require_row(db, "SELECT decision FROM reviews WHERE id = ?", (review_id,), "申请不存在")
            require_row(db, "SELECT id FROM suppliers WHERE id = ?", (value.supplier_id,), "供应商不存在")
            if review["decision"] == "returned" or db.execute(
                "SELECT 1 FROM orders WHERE review_id = ?", (review_id,)
            ).fetchone():
                raise HTTPException(409, "退回或已下单的申请不能追加报价")
            cursor = db.execute("""
                INSERT INTO quotes (review_id, supplier_id, reference, total_fen, lead_days, note, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT(review_id, supplier_id) DO NOTHING
            """, (review_id, value.supplier_id, value.reference, value.total_fen, value.lead_days,
                  value.note, timestamp()))
            if not cursor.rowcount:
                raise HTTPException(409, "该供应商已对本申请报价")
            return next(quote for quote in review_quotes(db, review_id) if quote["id"] == cursor.lastrowid)

    @router.post("/reviews/{review_id}/orders", status_code=201)
    def issue_order(review_id: int, value: Order):
        with connect() as db:
            db.execute("BEGIN IMMEDIATE")
            review = require_row(db, "SELECT * FROM reviews WHERE id = ?", (review_id,), "申请不存在")
            if review["decision"] != "approved":
                raise HTTPException(409, "申请通过人工审批后才能下单")
            if db.execute("SELECT 1 FROM orders WHERE review_id = ?", (review_id,)).fetchone():
                raise HTTPException(409, "申请已经生成采购订单")
            quotes = review_quotes(db, review_id)
            quote = next((quote for quote in quotes if quote["id"] == value.quote_id), None)
            if quote is None:
                raise HTTPException(404, "本申请没有该报价")
            assessment = json.loads(review["assessment"])
            requires_comparison = any(s["id"] == "P02" and s["applicable"] for s in assessment["sources"])
            if requires_comparison and len(quotes) < 2:
                raise HTTPException(409, "该申请须登记至少两家供应商的报价")
            amount = total(value.model_dump()["lines"])
            if amount != quote["total_fen"] or amount > json.loads(review["purchase"])["amount"] * 100:
                raise HTTPException(409, "订单总额须等于选中报价且不超过批准预算")
            cursor = db.execute("""
                INSERT INTO orders (review_id, quote_id, supplier_id, payload, created_at) VALUES (?, ?, ?, ?, ?)
            """, (review_id, quote["id"], quote["supplier_id"], value.model_dump_json(), timestamp()))
            return order_state(db, cursor.lastrowid)

    @router.get("/orders")
    def orders(limit: int = Query(default=50, ge=1, le=200)):
        with connect() as db:
            db.execute("BEGIN")
            rows = db.execute("SELECT id FROM orders ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
            items = [order_state(db, row["id"]) for row in rows]
            return [{key: value for key, value in item.items() if key not in {"events", "invoices", "lines"}}
                    for item in items]

    @router.get("/orders/{order_id}")
    def get_order(order_id: int):
        with connect() as db:
            db.execute("BEGIN")
            return order_state(db, order_id)

    @router.get("/support/orders/{order_id}")
    def support_order(order_id: int, authorization: str = Header(default="")):
        token = os.getenv("PROCUREMENT_SUPPORT_TOKEN")
        if not token:
            raise HTTPException(503, "客服查询未启用")
        if not hmac.compare_digest(authorization.encode(), f"Bearer {token}".encode()):
            raise HTTPException(403, "客服查询未授权")
        with connect() as db:
            db.execute("BEGIN")
            order = order_state(db, order_id)
        events = order["events"]
        return {
            "id": order_id, "title": order["title"], "closed": order["closed"],
            "open_payable_fen": order["open_payable_fen"],
            "paid_fen": order["paid_fen"], "net_invoiced_fen": order["invoiced_fen"],
            "lines": [{key: line[key] for key in ("name", "quantity", "received", "invoiced")}
                      for line in order["lines"]],
            "updated_at": events[-1]["created_at"] if events else order["created_at"],
            "revision": events[-1]["id"] if events else 0,
        }

    @router.post("/orders/{order_id}/events", status_code=201)
    def record_event(order_id: int, event: Event):
        with connect() as db:
            db.execute("BEGIN IMMEDIATE")
            current = order_state(db, order_id)
            key = event.reference.casefold()
            if db.execute("""
                SELECT 1 FROM order_events WHERE order_id = ? AND kind = ? AND reference_key = ?
            """, (order_id, event.kind, key)).fetchone():
                raise HTTPException(409, "该类单据的编号已登记")
            if event.kind in {"invoice", "credit", "payment"}:
                duplicate = db.execute("""
                    SELECT 1 FROM order_events e JOIN orders o ON o.id = e.order_id
                    WHERE e.kind = ? AND e.reference_key = ? AND (? = 'payment' OR o.supplier_id = ?)
                """, (event.kind, key, event.kind, current["supplier_id"])).fetchone()
                if duplicate:
                    raise HTTPException(409, "发票或付款凭证编号已登记")
            operation_check(current, event)
            db.execute("""
                INSERT INTO order_events (order_id, kind, reference_key, payload, created_at) VALUES (?, ?, ?, ?, ?)
            """, (order_id, event.kind, key, event.model_dump_json(), timestamp()))
            return order_state(db, order_id)

    return router

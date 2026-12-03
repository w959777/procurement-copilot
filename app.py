import json
import os
import sqlite3
from contextlib import asynccontextmanager, contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field

from operations import create_operations_router, install_operations_schema
from review import ROOT, Purchase, assess, draft, load_policy, search_clauses


@contextmanager
def database(path):
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    try:
        with connection:
            yield connection
    finally:
        connection.close()


def timestamp():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def serialize(row):
    return {**dict(row), "purchase": json.loads(row["purchase"]), "assessment": json.loads(row["assessment"])}


class Decision(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    decision: Literal["approved", "returned"]
    reviewer: str = Field(min_length=1, max_length=60)
    note: str = Field(min_length=1, max_length=1000)


def create_app(db_path: Path):
    @asynccontextmanager
    async def lifespan(app):
        app.state.policy = load_policy()
        with database(db_path) as db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS reviews (
                    id INTEGER PRIMARY KEY,
                    purchase TEXT NOT NULL,
                    assessment TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    decision TEXT CHECK(decision IN ('approved', 'returned')),
                    reviewer TEXT,
                    note TEXT,
                    decided_at TEXT
                )
            """)
            install_operations_schema(db)
        yield

    app = FastAPI(title="采购到付款工作台", lifespan=lifespan)
    app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")
    app.include_router(create_operations_router(lambda: database(db_path), timestamp))

    @app.get("/", include_in_schema=False)
    def index():
        return FileResponse(ROOT / "static" / "index.html")

    @app.get("/operations", include_in_schema=False)
    def operations():
        return FileResponse(ROOT / "static" / "operations.html")

    @app.get("/api/policy")
    def policy(q: str = Query(default="", max_length=200)):
        current = app.state.policy
        clauses = search_clauses(q, current) if q.strip() else current["clauses"]
        return {"version": current["version"], "clauses": clauses}

    @app.get("/api/reviews")
    def list_reviews():
        with database(db_path) as db:
            return [serialize(row) for row in db.execute("SELECT * FROM reviews ORDER BY id DESC LIMIT 50")]

    @app.post("/api/reviews", status_code=201)
    def create_review(purchase: Purchase):
        result = assess(purchase, app.state.policy)
        result["draft"], result["draft_mode"] = draft(result)
        with database(db_path) as db:
            cursor = db.execute(
                "INSERT INTO reviews (purchase, assessment, created_at) VALUES (?, ?, ?)",
                (purchase.model_dump_json(), json.dumps(result, ensure_ascii=False), timestamp()),
            )
            return serialize(db.execute("SELECT * FROM reviews WHERE id = ?", (cursor.lastrowid,)).fetchone())

    @app.get("/api/reviews/{review_id}")
    def get_review(review_id: int):
        with database(db_path) as db:
            row = db.execute("SELECT * FROM reviews WHERE id = ?", (review_id,)).fetchone()
            if row is None:
                raise HTTPException(404, "申请不存在")
            return serialize(row)

    @app.post("/api/reviews/{review_id}/decision")
    def decide(review_id: int, decision: Decision):
        with database(db_path) as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM reviews WHERE id = ?", (review_id,)).fetchone()
            if row is None:
                raise HTTPException(404, "申请不存在")
            if row["decision"] is not None:
                raise HTTPException(409, "申请已经完成审核")
            if decision.decision == "approved" and json.loads(row["assessment"])["missing"]:
                raise HTTPException(409, "请退回该申请并补齐资料后重新提交")
            db.execute(
                "UPDATE reviews SET decision = ?, reviewer = ?, note = ?, decided_at = ? WHERE id = ?",
                (decision.decision, decision.reviewer, decision.note, timestamp(), review_id),
            )
            return serialize(db.execute("SELECT * FROM reviews WHERE id = ?", (review_id,)).fetchone())

    return app


app = create_app(Path(os.getenv("PROCUREMENT_DB", ROOT / "reviews.sqlite3")))

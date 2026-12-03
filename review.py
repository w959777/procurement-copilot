import json
import os
from pathlib import Path
from typing import Literal

import httpx
from pydantic import BaseModel, ConfigDict, Field

ROOT = Path(__file__).resolve().parent
Category = Literal["equipment", "software", "service"]


class Purchase(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    title: str = Field(min_length=1, max_length=100)
    category: Category
    amount: int = Field(strict=True, gt=0, le=100_000_000)
    purpose: str = Field(max_length=1000)
    quotes: int = Field(strict=True, ge=0, le=100)
    handles_data: bool = Field(strict=True)
    data_review: bool = Field(strict=True)
    urgent: bool = Field(strict=True)


def load_policy():
    policy = json.loads((ROOT / "policy.json").read_text(encoding="utf-8"))
    for clause in policy["clauses"]:
        clause["text"] = clause["text"].format(threshold=policy["threshold_cny"])
    return policy


def search_clauses(query, policy, limit=3):
    query = query.casefold()
    scored = [
        (sum(term.casefold() in query for term in clause["terms"]), clause)
        for clause in policy["clauses"]
    ]
    ranked = sorted(scored, key=lambda pair: (-pair[0], pair[1]["id"]))
    return [clause for score, clause in ranked if score > 0][:limit]


def assess(purchase, policy):
    findings = []
    required = ["P01", "P05"]
    if not purchase.purpose:
        findings.append(("P01", "补充采购用途。"))
    if purchase.amount >= policy["threshold_cny"]:
        required.append("P02")
        if purchase.quotes < 2:
            findings.append(("P02", "补充至至少两份报价。"))
    if purchase.category == "software" and purchase.handles_data:
        required.append("P03")
        if not purchase.data_review:
            findings.append(("P03", "完成客户数据评估。"))
    if purchase.urgent:
        required.append("P04")
    missing = [{"clause_id": clause_id, "message": message} for clause_id, message in findings]
    outcome = "needs_info" if missing else "manual_review" if purchase.urgent else "ready"
    matched = search_clauses(f"{purchase.title} {purchase.purpose}", policy)
    matched_ids = {clause["id"] for clause in matched}
    sources = [
        {"id": clause["id"], "title": clause["title"], "text": clause["text"],
         "applicable": clause["id"] in required}
        for clause in policy["clauses"]
        if clause["id"] in required or clause["id"] in matched_ids
    ]
    return {"outcome": outcome, "missing": missing, "sources": sources,
            "policy_version": policy["version"], "urgent": purchase.urgent}


def draft(result):
    tasks = [finding["message"] for finding in result["missing"]]
    if result["urgent"]:
        tasks.append("请采购负责人复核紧急申请。")
    baseline = "".join(tasks) or "预审资料齐全，请采购审核员确认。"
    endpoint = os.getenv("PROCUREMENT_LLM_URL")
    model = os.getenv("PROCUREMENT_LLM_MODEL")
    key = os.getenv("PROCUREMENT_LLM_KEY")
    if not (endpoint and model and key):
        return baseline, "template"
    context = {**result, "sources": [s for s in result["sources"] if s["applicable"]]}
    try:
        with httpx.Client(timeout=8, follow_redirects=False) as client:
            response = client.post(
                endpoint,
                headers={"Authorization": f"Bearer {key}"},
                json={"model": model, "max_tokens": 220, "messages": [
                    {"role":"system","content":"用中文写一段采购内部审核备注，最多120字。只复述预审信息和需补事项，不承诺或宣布批准。"},
                    {"role":"user","content":json.dumps(context, ensure_ascii=False)},
                ]},
            )
            response.raise_for_status()
            content = response.json()["choices"][0]["message"]["content"]
            if isinstance(content, str) and 0 < len(content.strip()) <= 500:
                return content.strip(), "model"
    except (httpx.HTTPError, ValueError, KeyError, TypeError, IndexError):
        pass
    return baseline, "fallback"

"use strict";

const byId = (id) => document.getElementById(id);
const purchase = byId("purchase");
const decision = byId("decision");
const result = byId("result");
const notice = byId("notice");
const states = {
  needs_info: "待补材料", manual_review: "负责人复核", ready: "待审核",
  approved: "已通过", returned: "已退回",
};
const draftModes = {template: "模板草稿", model: "模型草稿", fallback: "模型不可用 · 模板草稿"};
const samples = {
  missing: {title: "CRM 软件续费", category: "software", amount: 18000, purpose: "用于客户关系管理", quotes: 1, handles_data: true},
  ready: {title: "会议室显示器", category: "equipment", amount: 6800, purpose: "用于项目评审会议", quotes: 1},
  urgent: {title: "紧急维修服务", category: "service", amount: 2400, purpose: "恢复办公区域供电", quotes: 1, urgent: true},
};
let active = null;
let busy = false;

function node(tag, value, className) {
  const element = document.createElement(tag);
  if (value !== undefined) element.textContent = value;
  if (className) element.className = className;
  return element;
}

async function request(path, body) {
  const options = body ? {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body)} : {};
  const response = await fetch(path, options);
  if (!response.ok) {
    const data = await response.json().catch(() => ({}));
    throw new Error(typeof data.detail === "string" ? data.detail : `请求失败（${response.status}）`);
  }
  return response.json();
}

function exclusive(action) {
  return async (event) => {
    event?.preventDefault();
    if (busy) return;
    busy = true;
    notice.textContent = "正在处理…";
    try {
      await action(event);
      notice.textContent = "";
    } catch (error) {
      notice.textContent = error.message;
    } finally {
      busy = false;
    }
  };
}

function clauseElement(clause) {
  const element = node("div", undefined, "clause");
  const relation = clause.applicable === undefined ? "" : clause.applicable ? " · 适用" : " · 相关";
  element.append(node("strong", `${clause.id} · ${clause.title}${relation}`), node("p", clause.text));
  return element;
}

function block(title, ...children) {
  const element = node("div", undefined, "block");
  element.append(node("h3", title), ...children);
  return element;
}

function show(record) {
  active = record;
  const {purchase: item, assessment, id} = record;
  const summary = node("div", undefined, "summary");
  const state = record.decision || assessment.outcome;
  summary.append(node("span", states[state], `state ${state}`), node("h3", item.title),
    node("small", `¥${item.amount.toLocaleString("zh-CN")} · ${item.quotes} 份报价 · 制度 ${assessment.policy_version}`),
    node("p", item.purpose || "未填写用途"));
  result.replaceChildren(summary);
  if (assessment.missing.length) {
    const list = node("ul");
    assessment.missing.forEach((finding) => list.append(node("li", `${finding.clause_id} · ${finding.message}`)));
    result.append(block("待补材料", list));
  }
  if (assessment.urgent) result.append(block("紧急采购", node("p", "请采购负责人复核。")));
  result.append(block(draftModes[assessment.draft_mode], node("p", assessment.draft)));
  result.append(block("制度依据", ...assessment.sources.map(clauseElement)));
  if (record.decision) {
    result.append(block("审核记录", node("small", `${record.reviewer} · ${new Date(record.decided_at).toLocaleString("zh-CN")}`), node("p", record.note)));
  }
  if (record.decision !== "returned") {
    const sourcing = node("a", "查看询比价与采购订单", "work-link");
    sourcing.href = `/operations?review=${id}`;
    result.append(block("后续流程", sourcing));
  }
  byId("record-id").textContent = `#${id}`;
  decision.reset();
  decision.hidden = Boolean(record.decision);
  decision.querySelector('[value="approved"]').disabled = Boolean(assessment.missing.length);
  document.querySelectorAll(".record").forEach((button) => {
    button.setAttribute("aria-current", String(button.dataset.id === String(id)));
  });
}

async function refreshHistory() {
  const records = await request("/api/reviews");
  const history = byId("history");
  history.replaceChildren();
  if (!records.length) history.append(node("p", "暂无申请", "empty"));
  records.forEach((record) => {
    const button = node("button", `#${record.id} ${record.purchase.title}`, "record");
    button.dataset.id = record.id;
    button.setAttribute("aria-current", String(active?.id === record.id));
    button.append(node("span", states[record.decision || record.assessment.outcome]));
    button.addEventListener("click", exclusive(async () => show(await request(`/api/reviews/${record.id}`))));
    history.append(button);
  });
}

async function searchPolicy() {
  const query = encodeURIComponent(byId("query").value.trim());
  const {version, clauses} = await request(`/api/policy?q=${query}`);
  byId("policy-version").textContent = version;
  byId("clauses").replaceChildren(...(clauses.length ? clauses.map(clauseElement) : [node("p", "没有匹配条款", "empty")]));
}

byId("sample").addEventListener("change", (event) => {
  const sample = samples[event.target.value];
  if (!sample) return;
  Object.entries(sample).forEach(([name, value]) => {
    if (typeof value !== "boolean") purchase.elements[name].value = value;
  });
  ["handles_data", "data_review", "urgent"].forEach((name) => {
    purchase.elements[name].checked = Boolean(sample[name]);
  });
});
purchase.addEventListener("submit", exclusive(async () => {
  const fields = purchase.elements;
  const payload = {
    title: fields.title.value, category: fields.category.value, purpose: fields.purpose.value,
    amount: Number(fields.amount.value), quotes: Number(fields.quotes.value),
    handles_data: fields.handles_data.checked, data_review: fields.data_review.checked, urgent: fields.urgent.checked,
  };
  show(await request("/api/reviews", payload));
  await refreshHistory();
}));
decision.addEventListener("submit", exclusive(async (event) => {
  const payload = {
    decision: event.submitter.value,
    reviewer: decision.elements.reviewer.value,
    note: decision.elements.note.value,
  };
  show(await request(`/api/reviews/${active.id}/decision`, payload));
  await refreshHistory();
}));
byId("policy-search").addEventListener("submit", exclusive(searchPolicy));
Promise.all([refreshHistory(), searchPolicy()]).catch((error) => { notice.textContent = error.message; });

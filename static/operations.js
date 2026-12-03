"use strict";

const $ = (id) => document.getElementById(id);
const forms = {supplier: $("supplier-form"), quote: $("quote-form"), order: $("order-form"), event: $("event-form")};
const kinds = {receipt: "收货", return: "退货", invoice: "发票", credit: "贷项", payment: "付款", close: "结案"};
const params = new URLSearchParams(location.search);
let selectedReview = Number(params.get("review")) || null;
let currentOrder = null;
let busy = false;

function element(tag, text, className) {
  const item = document.createElement(tag);
  if (text !== undefined) item.textContent = text;
  if (className) item.className = className;
  return item;
}

const money = (fen) => new Intl.NumberFormat("zh-CN", {style: "currency", currency: "CNY"}).format(fen / 100);

function toFen(value) {
  const amount = String(value).match(/^(\d*)(?:\.(\d{0,2}))?$/);
  if (!amount || !(amount[1] || amount[2])) throw new Error("金额最多保留两位小数");
  return Number(amount[1]) * 100 + Number((amount[2] || "").padEnd(2, "0"));
}

async function api(url, data) {
  const response = await fetch(url, data ? {
    method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(data),
  } : undefined);
  const payload = await response.json();
  if (!response.ok) throw new Error(typeof payload.detail === "string" ? payload.detail : `请检查数据格式（${response.status}）`);
  return payload;
}

function run(action, target = $("operation-status")) {
  return async (event) => {
    event?.preventDefault();
    if (busy) return;
    busy = true;
    target.textContent = "";
    $("operation-status").textContent = "";
    const buttons = Array.from(document.querySelectorAll("button:not(:disabled)"));
    buttons.forEach((button) => { button.disabled = true; });
    $("review-picker").disabled = true;
    try {
      await action(event);
    } catch (error) {
      target.textContent = error.message;
    } finally {
      buttons.forEach((button) => { button.disabled = false; });
      $("review-picker").disabled = false;
      busy = false;
    }
  };
}

function options(select, choices, placeholder) {
  const previous = select.value;
  select.replaceChildren(new Option(placeholder, ""), ...choices.map(([id, label]) => new Option(label, id)));
  if (choices.some(([id]) => String(id) === previous)) select.value = previous;
}

function renderTable(target, headers, rows, empty) {
  if (!rows.length) {
    target.replaceChildren(element("p", empty, "empty"));
    return;
  }
  const table = element("table");
  const head = table.createTHead().insertRow();
  head.append(...headers.map((value) => element("th", value)));
  const body = table.createTBody();
  rows.forEach((row) => body.insertRow().append(...row.map((value) => element("td", value))));
  target.replaceChildren(table);
}

function field(title, name, attributes = {}) {
  const label = element("label", title);
  const control = element("input");
  Object.assign(control, {name}, attributes);
  label.append(control);
  return label;
}

function addOrderLine() {
  if ($("order-lines").children.length >= 30) return;
  const line = element("div", undefined, "operation-fields line-entry");
  const remove = element("button", "移除", "secondary");
  remove.type = "button";
  remove.addEventListener("click", () => {
    line.remove();
    if (!$("order-lines").children.length) addOrderLine();
  });
  line.append(field("品项", "name", {required: true, maxLength: 100}),
    field("订购数量", "quantity", {type: "number", min: 1, max: 1000000, required: true}),
    field("单价（元）", "unit_price_fen", {type: "number", min: ".01", max: "100000000", step: ".01", required: true}),
    remove);
  $("order-lines").append(line);
}

async function loadSuppliers() {
  const suppliers = await api("/api/suppliers");
  options(forms.quote.elements.supplier_id, suppliers.map((s) => [s.id, s.name]), "选择供应商");
  $("supplier-list").replaceChildren(...suppliers.map((s) => element("li", `${s.name} · ${s.contact}`)));
}

function orderStatus(order) {
  if (order.closed) return order.short_receipt ? "已短收结案" : "已结案";
  if (order.short_receipt) return "待完成收货";
  if (order.unbilled_receipt) return "待匹配发票";
  if (order.open_payable_fen) return "待完成付款";
  return "待结案";
}

async function loadOrders() {
  const items = await api("/api/orders");
  const buttons = items.map((order) => {
    const button = element("button", `PO-${order.id} · ${order.title}`, "record");
    button.type = "button";
    button.dataset.id = order.id;
    button.append(element("span", `${orderStatus(order)} · 应付 ${money(order.open_payable_fen)}`));
    button.addEventListener("click", run(() => loadReview(order.review_id)));
    return button;
  });
  $("order-list").replaceChildren(...(buttons.length ? buttons : [element("p", "暂无订单", "empty")]));
  markSelectedOrder();
}

function markSelectedOrder() {
  $("order-list").querySelectorAll("button").forEach((button) => {
    button.setAttribute("aria-current", String(button.dataset.id === String(currentOrder?.id)));
  });
}

async function loadReview(id) {
  if (!id) {
    selectedReview = null;
    currentOrder = null;
    $("review-summary").textContent = "";
    $("operation-empty").hidden = false;
    $("sourcing-panel").hidden = true;
    $("order-panel").hidden = true;
    markSelectedOrder();
    history.replaceState(null, "", "/operations");
    return;
  }
  const [record, sourcing] = await Promise.all([api(`/api/reviews/${id}`), api(`/api/reviews/${id}/sourcing`)]);
  const order = sourcing.order_id ? await api(`/api/orders/${sourcing.order_id}`) : null;
  const picker = $("review-picker");
  if (!Array.from(picker.options).some((option) => option.value === String(id))) {
    picker.add(new Option(`#${id} · ${record.purchase.title}`, id));
  }
  picker.value = id;
  if (selectedReview !== id) {
    forms.quote.reset();
    forms.order.reset();
    $("order-lines").replaceChildren();
    addOrderLine();
    $("quote-entry").open = false;
    $("order-entry").open = false;
  }
  selectedReview = id;
  history.replaceState(null, "", `/operations?review=${id}`);
  const state = {approved: "已批准", returned: "已退回"}[record.decision] || "待审批";
  $("review-summary").textContent = `${record.purchase.title} · ${state} · 预算 ${money(record.purchase.amount * 100)}`;
  $("operation-empty").hidden = true;
  $("sourcing-panel").hidden = false;
  $("sourcing-count").textContent = `${sourcing.quotes.length} 家供应商报价`;
  renderTable($("quote-list"), ["供应商", "报价编号", "总价", "交付天数", "备注"],
    sourcing.quotes.map((q) => [q.supplier, q.reference, money(q.total_fen), q.lead_days, q.note || "—"]), "暂无报价");
  options(forms.order.elements.quote_id, sourcing.quotes.map((q) => [q.id, `${q.supplier} · ${money(q.total_fen)}`]), "选择报价");
  $("quote-entry").hidden = Boolean(order) || record.decision === "returned";
  $("order-entry").hidden = Boolean(order) || record.decision !== "approved";
  showOrder(order);
}

function showOrder(order) {
  const changed = currentOrder?.id !== order?.id;
  currentOrder = order;
  markSelectedOrder();
  $("order-panel").hidden = !order;
  if (!order) return;
  $("order-heading").textContent = `PO-${order.id} · ${order.title}`;
  $("order-status").textContent = orderStatus(order);
  $("order-summary").textContent = `${order.supplier} · 报价 ${order.quote_reference} · 采购员 ${order.buyer} · ${order.selection_reason}`;
  $("order-metrics").replaceChildren(...[
    ["订单总额", order.total_fen], ["已开票", order.invoiced_fen], ["已登记付款", order.paid_fen], ["待付余额", order.open_payable_fen],
  ].map(([label, amount]) => {
    const metric = element("div");
    metric.append(element("dt", label), element("dd", money(amount)));
    return metric;
  }));
  renderTable($("order-line-list"), ["行号", "品项", "订购", "实收", "净开票", "单价"],
    order.lines.map((line) => [line.line, line.name, line.quantity, line.received, line.invoiced, money(line.unit_price_fen)]), "");
  renderTable($("invoice-list"), ["发票号", "金额", "贷项", "已付", "余额"],
    order.invoices.map((i) => [i.reference, money(i.total_fen), money(i.credited_fen), money(i.paid_fen), money(i.balance_fen)]), "暂无通过三单匹配的发票");
  $("events").replaceChildren(...order.events.slice().reverse().map((event) => {
    const row = element("article");
    const items = event.lines?.map((line) => `第 ${line.line} 行 × ${line.quantity}`).join("、");
    const invoice = order.invoices.find((candidate) => candidate.id === event.invoice_id);
    const detail = invoice ? `${invoice.reference} · ${event.kind === "payment" ? money(event.amount_fen) : items}` : items;
    row.append(element("strong", `${kinds[event.kind]} · ${event.reference}`),
      element("p", [event.actor, new Date(event.created_at).toLocaleString("zh-CN"), detail, event.note].filter(Boolean).join(" · ")));
    return row;
  }));
  if (!order.events.length) $("events").append(element("p", "暂无执行单据", "empty"));
  $("event-entry").hidden = order.closed;
  if (changed) forms.event.reset();
  renderEventFields();
}

function renderEventFields() {
  const target = $("event-fields");
  target.replaceChildren();
  if (!currentOrder || currentOrder.closed) return;
  const {kind, note} = forms.event.elements;
  note.required = ["close", "credit"].includes(kind.value);
  if (kind.value === "close") return;
  if (["payment", "credit"].includes(kind.value)) {
    const label = element("label", "待付款发票");
    const select = element("select");
    Object.assign(select, {name: "invoice_id", required: true});
    const available = currentOrder.invoices.filter((i) => i.balance_fen > 0);
    options(select, available.map((i) => [i.id, `${i.reference} · 余额 ${money(i.balance_fen)}`]), "选择发票");
    label.append(select);
    const row = element("div", undefined, "operation-fields");
    row.append(label);
    if (kind.value === "payment") {
      row.append(field("本次金额（元）", "amount_fen", {type: "number", min: ".01", max: "100000000", step: ".01", required: true}));
    }
    target.append(row);
    if (kind.value === "credit") {
      const renderCreditLines = () => {
        target.querySelectorAll("[data-line]").forEach((item) => item.remove());
        const invoice = available.find((i) => i.id === Number(select.value));
        if (!invoice) return;
        invoice.lines.filter((i) => i.credited < i.quantity).forEach((i) => {
          const item = element("div", undefined, "operation-fields line-entry");
          item.dataset.line = i.line;
          item.append(element("p", `第 ${i.line} 行 · ${currentOrder.lines[i.line - 1].name}`),
            field("本次冲销数量", "quantity", {type: "number", min: 0, max: i.quantity - i.credited}));
          target.append(item);
        });
      };
      select.addEventListener("change", renderCreditLines);
    }
    return;
  }
  currentOrder.lines.forEach((line) => {
    const row = element("div", undefined, "operation-fields line-entry");
    row.dataset.line = line.line;
    row.append(element("p", `第 ${line.line} 行 · ${line.name}`),
      field("本次数量", "quantity", {type: "number", min: 0, max: 1000000}));
    if (kind.value === "invoice") {
      row.append(field("发票单价（元）", "unit_price_fen", {type: "number", min: ".01", max: "100000000", step: ".01",
        value: (line.unit_price_fen / 100).toFixed(2)}));
    }
    target.append(row);
  });
}

$("add-order-line").addEventListener("click", addOrderLine);
forms.event.elements.kind.addEventListener("change", () => {
  $("event-message").textContent = "";
  renderEventFields();
});
$("review-picker").addEventListener("change", run((event) => loadReview(Number(event.target.value))));
forms.supplier.addEventListener("submit", run(async () => {
  await api("/api/suppliers", Object.fromEntries(new FormData(forms.supplier)));
  forms.supplier.reset();
  await loadSuppliers();
}));
forms.quote.addEventListener("submit", run(async () => {
  const data = Object.fromEntries(new FormData(forms.quote));
  await api(`/api/reviews/${selectedReview}/quotes`, {
    ...data, supplier_id: Number(data.supplier_id), total_fen: toFen(data.total_fen), lead_days: Number(data.lead_days),
  });
  forms.quote.reset();
  await loadReview(selectedReview);
}));
forms.order.addEventListener("submit", run(async () => {
  const {quote_id, buyer, selection_reason} = forms.order.elements;
  const lines = Array.from($("order-lines").children, (row) => ({
    name: row.querySelector('[name="name"]').value,
    quantity: Number(row.querySelector('[name="quantity"]').value),
    unit_price_fen: toFen(row.querySelector('[name="unit_price_fen"]').value),
  }));
  await api(`/api/reviews/${selectedReview}/orders`, {
    quote_id: Number(quote_id.value), buyer: buyer.value, selection_reason: selection_reason.value, lines,
  });
  await loadReview(selectedReview);
  await loadOrders();
}));
forms.event.addEventListener("submit", run(async () => {
  const {kind, actor, reference, note, invoice_id, amount_fen} = forms.event.elements;
  const data = {kind: kind.value, actor: actor.value, reference: reference.value, note: note.value};
  if (["receipt", "return", "invoice", "credit"].includes(data.kind)) {
    if (data.kind === "credit") data.invoice_id = Number(invoice_id.value);
    data.lines = Array.from($("event-fields").querySelectorAll("[data-line]"))
      .filter((row) => Number(row.querySelector('[name="quantity"]').value) > 0)
      .map((row) => {
        const line = {line: Number(row.dataset.line), quantity: Number(row.querySelector('[name="quantity"]').value)};
        if (data.kind === "invoice") line.unit_price_fen = toFen(row.querySelector('[name="unit_price_fen"]').value);
        return line;
      });
    if (!data.lines.length) throw new Error("请填写至少一行本次数量");
  } else if (data.kind === "payment") {
    data.invoice_id = Number(invoice_id.value);
    data.amount_fen = toFen(amount_fen.value);
  }
  const order = await api(`/api/orders/${currentOrder.id}/events`, data);
  reference.value = "";
  note.value = "";
  showOrder(order);
  await loadOrders();
  $("event-message").textContent = "已登记";
}, $("event-message")));

addOrderLine();
run(async () => {
  const reviews = await api("/api/reviews");
  options($("review-picker"), reviews.map((r) => [r.id, `#${r.id} · ${r.purchase.title}`]), "选择采购申请");
  await Promise.all([loadSuppliers(), loadOrders(), loadReview(selectedReview)]);
})();

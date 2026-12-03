/* Ledger: front end for the local expense tracker.
 * Talks only to the local server (/api/...). Every value from files or the database is inserted
 * with textContent (via h()), never as HTML. */
"use strict";

// ------------------------------------------------------------------ helpers
const $ = (s, root = document) => root.querySelector(s);
const view = $("#view");
const state = { meta: null, charts: [], currency: "USD" };
const clean = (kids) => kids.flat(Infinity).filter((k) => k !== null && k !== undefined && k !== false);
const render = (...kids) => view.replaceChildren(...clean(kids));

function h(tag, attrs, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k === "class") el.className = v;
    else if (k === "style" && typeof v === "object") Object.assign(el.style, v);
    else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (k === "dataset") Object.assign(el.dataset, v);
    else if (k in el && typeof v !== "string") el[k] = v;
    else el.setAttribute(k, v === true ? "" : v);
  }
  for (const kid of kids.flat(Infinity)) {
    if (kid === null || kid === undefined || kid === false) continue;
    el.append(kid instanceof Node ? kid : document.createTextNode(String(kid)));
  }
  return el;
}

const api = {
  async req(method, url, body) {
    const opts = { method, headers: {} };
    if (body instanceof FormData) opts.body = body;
    else if (body !== undefined) { opts.body = JSON.stringify(body); opts.headers["Content-Type"] = "application/json"; }
    const res = await fetch(url, opts);
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.error || `Request failed (${res.status})`);
    return data;
  },
  get: (u) => api.req("GET", u),
  post: (u, b) => api.req("POST", u, b ?? {}),
  put: (u, b) => api.req("PUT", u, b ?? {}),
  del: (u) => api.req("DELETE", u),
};

let moneyFmt;
function money(cents, opts = {}) {
  if (cents === null || cents === undefined) return "–";
  if (!moneyFmt || moneyFmt.cur !== state.currency) {
    moneyFmt = { cur: state.currency, f: new Intl.NumberFormat(undefined, { style: "currency", currency: state.currency }),
                 f0: new Intl.NumberFormat(undefined, { style: "currency", currency: state.currency, maximumFractionDigits: 0 }) };
  }
  const v = cents / 100;
  const s = (opts.round ? moneyFmt.f0 : moneyFmt.f).format(Math.abs(v));
  if (opts.signed) return (v < 0 ? "−" : v > 0 ? "+" : "") + s;
  return v < 0 ? "−" + s : s;
}
const toCents = (v) => {
  if (v === "" || v === null || v === undefined) return null;
  const n = Number(String(v).replace(/[^0-9.\-]/g, ""));
  return Number.isFinite(n) ? Math.round(n * 100) : null;
};
// the API takes amounts in dollars (or other currency units), and returns cents
const dollars = (v) => { const c = toCents(v); return c === null ? null : c / 100; };
const centsToInput = (c) => (c === null || c === undefined ? "" : (c / 100).toFixed(2));
const pct = (x, digits = 1) => (x === null || x === undefined ? "–" : `${(x * 100).toFixed(digits)}%`);
function monthLabel(ym, short = false) {
  const [y, m] = ym.split("-").map(Number);
  return new Date(y, m - 1, 1).toLocaleDateString(undefined, { month: short ? "short" : "long", year: "numeric" });
}
function shiftMonth(ym, d) {
  const [y, m] = ym.split("-").map(Number);
  const i = y * 12 + (m - 1) + d;
  return `${Math.floor(i / 12)}-${String((i % 12) + 1).padStart(2, "0")}`;
}
const thisMonth = () => new Date().toISOString().slice(0, 7);
const today = () => new Date().toISOString().slice(0, 10);

function toast(msg, error = false) {
  const t = $("#toast");
  t.textContent = msg;
  t.className = "toast show" + (error ? " error" : "");
  clearTimeout(t._timer);
  t._timer = setTimeout(() => (t.className = "toast"), error ? 5000 : 2600);
}
async function attempt(fn, okMsg) {
  try { const r = await fn(); if (okMsg) toast(okMsg); return r; }
  catch (e) { toast(e.message, true); throw e; }
}

function confirmBox(message, okLabel = "Confirm", danger = true) {
  return new Promise((resolve) => {
    const dlg = $("#dialog");
    dlg.replaceChildren(h("form", { method: "dialog" },
      h("h2", {}, "Are you sure?"), h("p", {}, message),
      h("div", { class: "actions" },
        h("button", { class: "btn", value: "no" }, "Cancel"),
        h("button", { class: "btn " + (danger ? "danger" : "primary"), value: "yes" }, okLabel))));
    dlg.onclose = () => resolve(dlg.returnValue === "yes");
    dlg.showModal();
  });
}

function catOptions(selected, { allowNone = true, kinds = null } = {}) {
  const cats = state.meta.categories.filter((c) => !kinds || kinds.includes(c.kind));
  const groups = { expense: "Spending", income: "Income", transfer: "Transfers (not counted)" };
  return [
    allowNone ? h("option", { value: "", selected: !selected }, "Uncategorized") : null,
    Object.entries(groups).map(([kind, label]) => {
      const list = cats.filter((c) => c.kind === kind);
      if (!list.length) return null;
      return h("optgroup", { label }, list.map((c) => h("option", { value: c.id, selected: c.id === selected }, c.name)));
    }),
  ];
}
const catById = (id) => state.meta.categories.find((c) => c.id === id);
function catChip(name, color) {
  return h("span", { class: "cat-chip" }, h("span", { class: "dot", style: { background: color || "#b0a99f" } }), name || "Uncategorized");
}
function sampleTag(isSample) { return isSample ? h("span", { class: "tag-sample", title: "Sample (demo) data" }, "SAMPLE") : null; }

function chart(canvas, config) {
  const c = new Chart(canvas, config);
  state.charts.push(c);
  return c;
}
function cssVar(name) { return getComputedStyle(document.documentElement).getPropertyValue(name).trim(); }
function chartDefaults() {
  Chart.defaults.font.family = cssVar("--sans");
  Chart.defaults.color = cssVar("--muted");
  Chart.defaults.borderColor = cssVar("--line");
  Chart.defaults.plugins.legend.labels.boxWidth = 10;
  Chart.defaults.plugins.tooltip.callbacks.label = (ctx) => {
    const v = ctx.parsed.y ?? ctx.parsed;
    return ` ${ctx.dataset.label || ctx.label}: ${money(Math.round(v * 100))}`;
  };
}

function pageHead(eyebrow, title, ...tools) {
  return h("div", { class: "page-head" },
    h("div", {}, eyebrow ? h("div", { class: "eyebrow" }, eyebrow) : null, h("h1", {}, title)),
    h("div", { class: "toolbar" }, tools));
}
function monthPicker(value, onChange, months = null) {
  const list = [...new Set([...(months || state.meta.months), thisMonth(), value])].sort().reverse();
  return h("select", { "aria-label": "Month", onchange: (e) => onChange(e.target.value) },
    list.map((m) => h("option", { value: m, selected: m === value }, monthLabel(m))));
}
function sampleBanner() {
  if (!state.meta.has_sample) return null;
  return h("div", { class: "sample-banner", id: "sample-banner" },
    h("span", {}, h("span", { class: "tag-sample" }, "SAMPLE"),
      "Sample data is loaded so you can try things out. These are not your real transactions."),
    h("button", { class: "btn small", onclick: removeSample }, "Remove sample data"));
}
async function removeSample() {
  if (!(await confirmBox("Delete all SAMPLE transactions? Your own imported or manual transactions are not touched.", "Remove sample data"))) return;
  const r = await attempt(() => api.del("/api/sample"));
  toast(`Removed ${r.removed} sample transactions`);
  await refreshMeta(); route();
}
async function loadSample() {
  await attempt(() => api.post("/api/sample"), "Sample data loaded (clearly marked SAMPLE)");
  await refreshMeta();
  location.hash = "#/dashboard";
  route();
}

// ------------------------------------------------------------------ router
const routes = {};
function parseHash() {
  const raw = location.hash.replace(/^#\/?/, "") || "dashboard";
  const [path, query] = raw.split("?");
  const parts = path.split("/");
  return { name: parts[0], arg: parts[1], params: new URLSearchParams(query || "") };
}
async function refreshMeta() {
  state.meta = await api.get("/api/meta");
  state.currency = state.meta.currency || "USD";
  const pb = $("#pending-badge");
  pb.textContent = state.meta.pending_imports;
  pb.classList.toggle("hidden", !state.meta.pending_imports);
}
async function refreshDupBadge() {
  try {
    const d = await api.get("/api/duplicates");
    const b = $("#dup-badge");
    b.textContent = d.length;
    b.classList.toggle("hidden", !d.length);
  } catch { /* ignore */ }
}
async function route() {
  const { name, arg, params } = parseHash();
  state.charts.forEach((c) => c.destroy());
  state.charts = [];
  document.querySelectorAll("#nav a").forEach((a) =>
    a.classList.toggle("active", a.dataset.route === name || (name === "review" && a.dataset.route === "import")));
  const fn = routes[name] || routes.dashboard;
  render(h("p", { class: "muted" }, "Loading…"));
  try {
    await fn(arg, params);
  } catch (e) {
    render(h("div", { class: "card empty" }, h("h2", {}, "Something went wrong"), h("p", {}, e.message)));
  }
  refreshDupBadge();
}
window.addEventListener("hashchange", route);

// ------------------------------------------------------------------ dashboard
routes.dashboard = async (_arg, params) => {
  const month = params.get("month") || state.meta.default_month;
  if (!state.meta.transaction_count) {
    render(
      pageHead("Welcome", "Your private money ledger"),
      h("div", { class: "card empty" },
        h("h2", {}, "No transactions yet"),
        h("p", {}, "Import a bank statement (CSV, Excel or PDF), add expenses by hand, or explore with clearly labeled sample data."),
        h("div", { class: "toolbar", style: { justifyContent: "center", marginTop: "14px" } },
          h("a", { class: "btn primary", href: "#/import" }, "Import a statement"),
          h("a", { class: "btn", href: "#/transactions?add=1" }, "Add an expense"),
          h("button", { class: "btn", onclick: loadSample, id: "load-sample" }, "Load sample data"))));
    return;
  }
  const d = await api.get(`/api/dashboard?month=${month}`);
  const cur = d.current, prev = d.previous;
  const go = (m) => (location.hash = `#/dashboard?month=${m}`);

  function delta(curV, prevV, goodWhenUp) {
    if (!prevV) return h("div", { class: "delta muted" }, "No data for the month before");
    const diff = curV - prevV;
    const p = diff / Math.abs(prevV);
    const good = goodWhenUp ? diff >= 0 : diff <= 0;
    return h("div", { class: "delta " + (good ? "pos" : "neg") },
      `${diff >= 0 ? "▲" : "▼"} ${money(Math.abs(diff))} (${pct(Math.abs(p))}) vs ${monthLabel(prev_m, true)}`);
  }
  const prev_m = shiftMonth(month, -1);

  const kpis = h("div", { class: "grid kpis" },
    h("div", { class: "card kpi" }, h("div", { class: "label" }, "Income"),
      h("div", { class: "value", id: "kpi-income" }, money(cur.income, { round: true })), delta(cur.income, prev.income, true)),
    h("div", { class: "card kpi" }, h("div", { class: "label" }, "Expenses"),
      h("div", { class: "value", id: "kpi-expenses" }, money(cur.expenses, { round: true })), delta(cur.expenses, prev.expenses, false)),
    h("div", { class: "card kpi primary" }, h("div", { class: "label" }, "Net savings"),
      h("div", { class: "value", id: "kpi-net" }, money(cur.net, { round: true })), delta(cur.net, prev.net, true)),
    h("div", { class: "card kpi" }, h("div", { class: "label" }, "Savings rate"),
      h("div", { class: "value", id: "kpi-rate" }, pct(cur.savings_rate)),
      h("div", { class: "delta muted" }, cur.transfers ? `${money(Math.abs(cur.transfers))} moved between accounts (not counted)` : "Share of income kept")));

  // spending breakdown
  const donut = h("canvas", { "aria-label": "Spending by category" });
  const breakdownCard = h("div", { class: "card" },
    h("div", { class: "card-head" }, h("h2", {}, "Where the money went"), h("span", { class: "muted" }, monthLabel(month))),
    d.breakdown.length
      ? [h("div", { class: "chart-box" }, donut),
         h("div", { class: "legend" }, d.breakdown.map((b) =>
           h("button", { onclick: () => (location.hash = `#/transactions?month=${month}&category=${b.id || "none"}`), title: "Show transactions" },
             h("span", { class: "dot", style: { background: b.color } }), `${b.name} · ${money(b.spent, { round: true })}`)))]
      : h("p", { class: "empty" }, "No spending recorded this month."));

  // trend
  const trendCanvas = h("canvas", { "aria-label": "Monthly income and expenses" });
  const trendCard = h("div", { class: "card" },
    h("div", { class: "card-head" }, h("h2", {}, "Monthly trend"), h("a", { href: "#/compare", class: "small" }, "Compare months →")),
    h("div", { class: "chart-box" }, trendCanvas));

  // budgets
  const budgetCard = h("div", { class: "card", id: "budget-card" },
    h("div", { class: "card-head" }, h("h2", {}, "Budget progress"), h("a", { href: "#/budgets", class: "small" }, "Edit budgets →")),
    d.budgets.length
      ? h("div", { class: "bars" }, d.budgets.map((b) => h("div", { class: "bar-row " + b.status },
          h("div", { class: "top" }, catChip(b.name, b.color),
            h("span", { class: "num" }, `${money(b.spent, { round: true })} / ${money(b.budget, { round: true })}`)),
          h("div", { class: "track" }, h("div", { class: "fill", style: { width: `${Math.min(b.percent, 1) * 100}%` } })),
          h("div", { class: "sub" }, b.remaining >= 0 ? `${money(b.remaining)} left` : `${money(-b.remaining)} over budget`))))
      : h("p", { class: "muted" }, "No budgets yet. ", h("a", { href: "#/budgets" }, "Set monthly budgets"), " to track progress here."));

  // subscriptions
  const subs = d.recurring;
  const subsCard = h("div", { class: "card", id: "subs-card" },
    h("div", { class: "card-head" }, h("h2", {}, "Subscriptions & bills"), h("a", { href: "#/recurring", class: "small" }, "All recurring →")),
    h("div", { class: "stats", style: { marginBottom: "10px" } },
      h("div", {}, h("b", { class: "num" }, money(d.subscriptions_monthly)), h("span", { class: "muted" }, "subscriptions / month")),
      h("div", {}, h("b", { class: "num" }, money(d.recurring_monthly, { round: true })), h("span", { class: "muted" }, "all recurring / month"))),
    subs.length
      ? h("ul", { class: "list" }, subs.slice(0, 7).map((r) => h("li", {},
          h("span", {}, h("div", {}, r.description), h("div", { class: "small muted" }, `${r.cadence} · next ≈ ${r.next_expected}${r.is_subscription ? " · subscription" : ""}`)),
          h("span", { class: "num" }, money(r.monthly_cost) + "/mo"))))
      : h("p", { class: "muted" }, "No recurring payments detected yet (needs a few months of history)."));

  const alerts = [];
  if (d.duplicates) alerts.push(h("div", { class: "notes" }, h("p", {}, `${d.duplicates} possible duplicate group(s) found. `, h("a", { href: "#/duplicates" }, "Review duplicates"))));
  if (state.meta.pending_imports) alerts.push(h("div", { class: "notes" }, h("p", {}, `${state.meta.pending_imports} import(s) waiting for review. `, h("a", { href: "#/import" }, "Finish reviewing"))));

  render(
    sampleBanner(),
    pageHead("Dashboard", monthLabel(month),
      h("button", { class: "btn", "aria-label": "Previous month", onclick: () => go(shiftMonth(month, -1)) }, "←"),
      monthPicker(month, go),
      h("button", { class: "btn", "aria-label": "Next month", onclick: () => go(shiftMonth(month, 1)) }, "→"),
      h("a", { class: "btn primary", href: "#/transactions?add=1" }, "+ Add expense")),
    alerts,
    kpis,
    h("div", { class: "grid two", style: { marginTop: "16px" } }, trendCard, breakdownCard),
    h("div", { class: "grid two", style: { marginTop: "16px" } }, budgetCard, subsCard));

  if (d.breakdown.length) {
    chart(donut, {
      type: "doughnut",
      data: { labels: d.breakdown.map((b) => b.name), datasets: [{ data: d.breakdown.map((b) => b.spent / 100), backgroundColor: d.breakdown.map((b) => b.color), borderColor: cssVar("--card"), borderWidth: 2 }] },
      options: { maintainAspectRatio: false, cutout: "62%", plugins: { legend: { display: false } },
        onClick: (_e, els) => { if (els.length) { const b = d.breakdown[els[0].index]; location.hash = `#/transactions?month=${month}&category=${b.id || "none"}`; } } },
    });
  }
  const trend = d.trend.filter((t, i) => i >= d.trend.findIndex((x) => x.income || x.expenses) || i >= d.trend.length - 3);
  chart(trendCanvas, {
    data: {
      labels: trend.map((t) => monthLabel(t.month, true)),
      datasets: [
        { type: "bar", label: "Income", data: trend.map((t) => t.income / 100), backgroundColor: cssVar("--pos"), borderRadius: 4, order: 2 },
        { type: "bar", label: "Expenses", data: trend.map((t) => t.expenses / 100), backgroundColor: cssVar("--neg"), borderRadius: 4, order: 2 },
        { type: "line", label: "Net savings", data: trend.map((t) => t.net / 100), borderColor: cssVar("--ink"), backgroundColor: cssVar("--ink"), tension: .3, pointRadius: 3, order: 1 },
      ],
    },
    options: { maintainAspectRatio: false, scales: { y: { ticks: { callback: (v) => money(v * 100, { round: true }) } }, x: { grid: { display: false } } },
      onClick: (_e, els) => { if (els.length) go(trend[els[0].index].month); } },
  });
};

// ------------------------------------------------------------------ transactions
function txDialog(tx, onSaved) {
  const dlg = $("#dialog");
  const isNew = !tx;
  tx = tx || { date: today(), description: "", amount: null, category_id: null, notes: "", account: "" };
  const kind = h("div", { class: "seg", role: "group", "aria-label": "Type" });
  let sign = tx.amount !== null && tx.amount > 0 ? 1 : -1;
  const setSign = (s) => { sign = s; [...kind.children].forEach((b) => b.classList.toggle("on", Number(b.dataset.s) === s)); };
  kind.append(h("button", { type: "button", dataset: { s: -1 }, onclick: () => setSign(-1) }, "Expense"),
              h("button", { type: "button", dataset: { s: 1 }, onclick: () => setSign(1) }, "Income"));
  setSign(sign);
  const f = {
    date: h("input", { type: "date", required: true, value: tx.date, name: "date" }),
    description: h("input", { type: "text", required: true, value: tx.description, name: "description", placeholder: "e.g. Corner bakery" }),
    amount: h("input", { type: "number", required: true, step: "0.01", min: "0", value: tx.amount !== null ? centsToInput(Math.abs(tx.amount)) : "", name: "amount", class: "num", placeholder: "0.00" }),
    category: h("select", { name: "category" }, catOptions(tx.category_id)),
    account: h("input", { type: "text", value: tx.account || "", name: "account", placeholder: "optional" }),
    notes: h("input", { type: "text", value: tx.notes || "", name: "notes", placeholder: "optional" }),
  };
  const form = h("form", { method: "dialog", onsubmit: async (e) => {
      if (e.submitter && e.submitter.value === "cancel") return;
      e.preventDefault();
      const payload = { date: f.date.value, description: f.description.value, amount: sign * Math.abs(dollars(f.amount.value)),
                        account: f.account.value, notes: f.notes.value };
      const cat = f.category.value ? Number(f.category.value) : null;
      if (isNew) { if (cat) payload.category_id = cat; }
      else if (cat !== tx.category_id) payload.category_id = cat;
      try {
        if (isNew) await api.post("/api/transactions", payload); else await api.put(`/api/transactions/${tx.id}`, payload);
        dlg.close(); toast(isNew ? "Transaction added" : "Transaction saved"); onSaved();
      } catch (err) { toast(err.message, true); }
    } },
    h("h2", {}, isNew ? "Add transaction" : "Edit transaction"),
    kind,
    h("div", { class: "form-row" }, h("label", { class: "field", style: { flex: "1" } }, "Date", f.date),
      h("label", { class: "field", style: { flex: "1" } }, "Amount", f.amount)),
    h("label", { class: "field" }, "Description", f.description),
    h("label", { class: "field" }, "Category", f.category,
      isNew ? h("span", { class: "small" }, "Leave as Uncategorized to let your rules pick one.") : null),
    h("div", { class: "form-row" }, h("label", { class: "field", style: { flex: "1" } }, "Account", f.account),
      h("label", { class: "field", style: { flex: "1" } }, "Notes", f.notes)),
    h("div", { class: "actions" }, h("button", { class: "btn", value: "cancel", formnovalidate: true }, "Cancel"),
      h("button", { class: "btn primary", type: "submit", id: "tx-save" }, isNew ? "Add" : "Save")));
  dlg.replaceChildren(form);
  dlg.onclose = null;
  dlg.showModal();
  f.description.focus();
}

routes.transactions = async (_arg, params) => {
  const filters = { month: params.get("month") || "", category: params.get("category") || "", q: params.get("q") || "", ids: params.get("ids") || "" };
  const qs = new URLSearchParams(Object.entries(filters).filter(([, v]) => v)).toString();
  const data = await api.get(`/api/transactions?${qs}&limit=2000`);
  const setFilter = (k, v) => {
    const p = new URLSearchParams(Object.entries({ ...filters, [k]: v }).filter(([, x]) => x));
    p.delete("ids");
    location.hash = `#/transactions?${p}`;
  };
  const reload = async () => { await refreshMeta(); route(); };

  const rows = data.items.map((t) => {
    const sel = h("select", { "aria-label": "Category", onchange: async (e) => {
        await attempt(() => api.put(`/api/transactions/${t.id}`, { category_id: e.target.value ? Number(e.target.value) : null }), "Category updated");
      } }, catOptions(t.category_id));
    return h("tr", { dataset: { id: t.id } },
      h("td", { class: "num" }, t.date),
      h("td", {}, h("span", { class: "desc", title: t.description }, sampleTag(t.is_sample), t.description),
        h("div", { class: "small muted" }, [t.account, t.rule_pattern ? `rule: “${t.rule_pattern}”` : t.category_locked ? "set by hand" : null, t.notes].filter(Boolean).join(" · "))),
      h("td", {}, sel),
      h("td", { class: "num " + (t.amount < 0 ? "" : "pos") }, money(t.amount, { signed: t.amount > 0 })),
      h("td", { class: "actions" },
        h("button", { class: "btn small ghost", onclick: () => txDialog(t, reload) }, "Edit"),
        h("button", { class: "btn small ghost danger", onclick: async () => {
            if (!(await confirmBox(`Delete “${t.description}” (${money(t.amount)}) on ${t.date}?`, "Delete"))) return;
            await attempt(() => api.del(`/api/transactions/${t.id}`), "Deleted"); reload();
          } }, "Delete")));
  });

  const search = h("input", { type: "search", placeholder: "Search descriptions…", value: filters.q, "aria-label": "Search",
    onkeydown: (e) => { if (e.key === "Enter") setFilter("q", e.target.value); } });
  render(
    sampleBanner(),
    pageHead("Every penny", "Transactions",
      h("button", { class: "btn primary", id: "add-tx", onclick: () => txDialog(null, reload) }, "+ Add transaction")),
    h("div", { class: "toolbar", style: { marginBottom: "12px" } },
      h("select", { "aria-label": "Month filter", onchange: (e) => setFilter("month", e.target.value) },
        h("option", { value: "" }, "All months"),
        [...state.meta.months].reverse().map((m) => h("option", { value: m, selected: m === filters.month }, monthLabel(m)))),
      h("select", { "aria-label": "Category filter", onchange: (e) => setFilter("category", e.target.value) },
        h("option", { value: "" }, "All categories"),
        h("option", { value: "none", selected: filters.category === "none" }, "Uncategorized only"),
        state.meta.categories.map((c) => h("option", { value: c.id, selected: String(c.id) === filters.category }, c.name))),
      search,
      h("button", { class: "btn", onclick: () => setFilter("q", search.value) }, "Search"),
      (filters.month || filters.category || filters.q || filters.ids) ? h("a", { class: "btn ghost", href: "#/transactions" }, "Clear filters") : null),
    h("p", { class: "small muted" }, `${data.total} transaction(s) · net ${money(data.sum, { signed: true })}`,
      filters.ids ? " · showing selected charges" : ""),
    data.items.length
      ? h("div", { class: "table-wrap" }, h("table", { id: "tx-table" },
          h("thead", {}, h("tr", {}, h("th", {}, "Date"), h("th", {}, "Description"), h("th", {}, "Category"), h("th", { class: "num" }, "Amount"), h("th", {}))),
          h("tbody", {}, rows)))
      : h("div", { class: "card empty" }, "No transactions match."));
  if (params.get("add")) txDialog(null, reload);
};

// ------------------------------------------------------------------ import
routes.import = async () => {
  const imports = await api.get("/api/imports");
  const input = h("input", { type: "file", accept: ".csv,.txt,.xlsx,.xlsm,.pdf", id: "file-input", class: "hidden", onchange: (e) => upload(e.target.files[0]) });
  const status = h("p", { class: "muted", id: "upload-status" });
  async function upload(file) {
    if (!file) return;
    status.textContent = `Reading ${file.name}… (on this computer only)`;
    const fd = new FormData();
    fd.append("file", file);
    try {
      const r = await api.req("POST", "/api/imports", fd);
      await refreshMeta();
      location.hash = `#/review/${r.id}`;
    } catch (e) { status.textContent = ""; toast(e.message, true); }
  }
  const zone = h("div", { class: "dropzone", id: "dropzone", tabindex: "0", role: "button",
      onclick: () => input.click(), onkeydown: (e) => { if (e.key === "Enter" || e.key === " ") input.click(); },
      ondragover: (e) => { e.preventDefault(); zone.classList.add("over"); },
      ondragleave: () => zone.classList.remove("over"),
      ondrop: (e) => { e.preventDefault(); zone.classList.remove("over"); upload(e.dataTransfer.files[0]); } },
    h("h2", {}, "Drop a bank statement here"),
    h("p", { class: "muted" }, "CSV, Excel (.xlsx) or PDF · or click to choose a file"),
    h("p", { class: "small muted" }, "The file is read on this computer and nothing is added until you approve it on the review screen."));

  render(
    pageHead("Bring in statements", "Import"),
    zone, input, status,
    h("div", { class: "grid two", style: { marginTop: "18px" } },
      h("div", { class: "card" }, h("h2", {}, "Recent imports"),
        imports.length ? h("ul", { class: "list" }, imports.map((i) => h("li", {},
          h("span", {}, h("div", {}, i.filename), h("div", { class: "small muted" }, `${i.file_type.toUpperCase()} · ${i.created_at} · ${i.status === "pending" ? `${i.staged} rows waiting` : `${i.committed} imported`}`)),
          i.status === "pending" ? h("a", { class: "btn small primary", href: `#/review/${i.id}` }, "Review") : h("span", { class: "pill ok" }, "Done"))))
        : h("p", { class: "muted" }, "Nothing imported yet.")),
      h("div", { class: "card" }, h("h2", {}, "Tips"),
        h("ul", { class: "small" },
          h("li", {}, "CSV and Excel exports from your bank are the most accurate. Columns like Date, Description, Amount (or Debit/Credit) are recognised automatically."),
          h("li", {}, "PDF statements are read line by line. Rows the app is unsure about are highlighted for you to check."),
          h("li", {}, "Rows already in your ledger are spotted as duplicates and left out by default."),
          h("li", {}, "Scanned (image) PDFs have no text to read; use your bank's CSV export instead.")))));
};

routes.review = async (id, params) => {
  let detail = await api.get(`/api/imports/${id}`);
  let filter = params.get("filter") || (detail.stats.needs_review ? "review" : "all");
  if (detail.status !== "pending") {
    render(pageHead("Import", detail.filename), h("div", { class: "card empty" }, `This import is ${detail.status}.`, " ", h("a", { href: "#/transactions" }, "See transactions")));
    return;
  }
  const account = h("input", { type: "text", placeholder: "e.g. Everyday checking", "aria-label": "Account name", id: "account-name" });

  const act = async (action) => { detail = await attempt(() => api.post(`/api/imports/${id}/action`, { action })); draw(); };
  const updateRow = async (rid, body) => { detail = await attempt(() => api.put(`/api/imports/${id}/rows/${rid}`, body)); draw(); };

  function rowEl(r) {
    const status = r.duplicate_kind
      ? h("span", { class: "pill dup" }, r.duplicate_kind === "exact" ? "Duplicate" : r.duplicate_kind === "in_file" ? "Twice in file" : "Possible duplicate")
      : r.confidence < 0.8 ? h("span", { class: "pill low", title: "How sure the reader is about this row" }, `Check · ${Math.round(r.confidence * 100)}%`)
      : h("span", { class: "pill ok" }, `${Math.round(r.confidence * 100)}%`);
    return h("tr", { class: [r.include ? "" : "excluded", r.duplicate_kind ? "flag-dup" : r.confidence < 0.8 ? "flag-low" : ""].join(" "), dataset: { id: r.id } },
      h("td", {}, h("input", { type: "checkbox", checked: !!r.include, "aria-label": "Include", onchange: (e) => updateRow(r.id, { include: e.target.checked }) })),
      h("td", { style: { minWidth: "140px" } }, h("input", { type: "date", value: r.date, onchange: (e) => updateRow(r.id, { date: e.target.value }) })),
      h("td", { style: { minWidth: "260px" } },
        h("input", { type: "text", value: r.description, onchange: (e) => updateRow(r.id, { description: e.target.value }) }),
        r.issues.length ? h("ul", { class: "issues" }, r.issues.map((i) => h("li", {}, i))) : null,
        r.dup_date ? h("div", { class: "small muted" }, `Matches: ${r.dup_date} · ${r.dup_description} · ${money(r.dup_amount)}`) : null,
        r.raw && detail.file_type === "pdf" ? h("div", { class: "raw" }, r.raw) : null),
      h("td", { style: { minWidth: "150px" } }, h("select", { onchange: (e) => updateRow(r.id, { category_id: e.target.value ? Number(e.target.value) : null }) }, catOptions(r.category_id))),
      h("td", { style: { minWidth: "110px" } }, h("input", { type: "number", step: "0.01", class: "num", value: centsToInput(r.amount),
        style: { textAlign: "right", color: r.amount < 0 ? "var(--ink)" : "var(--pos)" }, onchange: (e) => updateRow(r.id, { amount: dollars(e.target.value) }) })),
      h("td", {}, status));
  }

  function draw() {
    const s = detail.stats;
    const visible = detail.rows.filter((r) => filter === "all" || (filter === "review" ? r.needs_review : !r.include));
    const segBtn = (key, label) => h("button", { class: filter === key ? "on" : "", onclick: () => { filter = key; draw(); } }, label);
    const included = detail.rows.filter((r) => r.include);
    const net = included.reduce((a, r) => a + r.amount, 0);
    render(
      pageHead("Review import", detail.filename,
        h("button", { class: "btn danger", onclick: async () => {
            if (!(await confirmBox("Discard this import? Nothing from it will be saved.", "Discard"))) return;
            await attempt(() => api.del(`/api/imports/${id}`), "Import discarded"); await refreshMeta(); location.hash = "#/import";
          } }, "Discard"),
        h("button", { class: "btn primary", id: "commit-import", disabled: !s.included, onclick: async () => {
            const flagged = detail.rows.filter((r) => r.include && r.needs_review).length;
            if (flagged && !(await confirmBox(`${flagged} included row(s) are still flagged for review. Import anyway?`, "Import anyway", false))) return;
            const r = await attempt(() => api.post(`/api/imports/${id}/commit`, { account: account.value }));
            toast(`Imported ${r.imported} transactions`); await refreshMeta(); location.hash = "#/transactions";
          } }, `Import ${s.included} transaction${s.included === 1 ? "" : "s"}`)),
      detail.notes.length ? h("div", { class: "notes" }, detail.notes.map((n) => h("p", {}, n))) : null,
      h("div", { class: "card", style: { marginBottom: "14px" } },
        h("div", { class: "stats" },
          h("div", {}, h("b", {}, s.total), h("span", { class: "muted" }, "rows found")),
          h("div", {}, h("b", {}, s.included), h("span", { class: "muted" }, "will be imported")),
          h("div", {}, h("b", { class: s.low_confidence ? "neg" : "" }, s.low_confidence), h("span", { class: "muted" }, "uncertain")),
          h("div", {}, h("b", { class: s.duplicates ? "neg" : "" }, s.duplicates), h("span", { class: "muted" }, "duplicates")),
          h("div", {}, h("b", { class: "num" }, money(net, { signed: true })), h("span", { class: "muted" }, "net of included rows")),
          h("div", {}, h("span", { class: "muted small" }, `Read with: ${detail.method || "–"}`)))),
      h("div", { class: "toolbar", style: { marginBottom: "10px", justifyContent: "space-between" } },
        h("div", { class: "seg", role: "group", "aria-label": "Filter rows" },
          segBtn("all", `All (${s.total})`), segBtn("review", `Needs review (${s.needs_review})`), segBtn("excluded", `Excluded (${s.total - s.included})`)),
        h("div", { class: "toolbar" },
          h("label", { class: "small muted" }, "Account ", account),
          h("button", { class: "btn small", onclick: () => act("flip_signs"), title: "Use when purchases show as positive numbers" }, "Flip all signs"),
          h("button", { class: "btn small", onclick: () => act("reapply_rules") }, "Re-apply rules"),
          h("button", { class: "btn small", onclick: () => act("exclude_duplicates") }, "Exclude duplicates"),
          h("button", { class: "btn small", onclick: () => act("mark_reviewed") }, "Mark all as checked"),
          h("button", { class: "btn small", onclick: () => addRowDialog() }, "+ Add row"))),
      visible.length
        ? h("div", { class: "table-wrap" }, h("table", { id: "review-table" },
            h("thead", {}, h("tr", {}, h("th", {}, "Use"), h("th", {}, "Date"), h("th", {}, "Description"), h("th", {}, "Category"), h("th", { class: "num" }, "Amount"), h("th", {}, "Status"))),
            h("tbody", {}, visible.map(rowEl))))
        : h("div", { class: "card empty" }, filter === "review" ? "Nothing needs review. 🎉" : "No rows here."),
      detail.unparsed.length ? h("details", { class: "card", style: { marginTop: "14px" } },
        h("summary", {}, `${detail.unparsed.length} line(s) could not be read automatically`),
        h("p", { class: "small muted" }, "These look like they might be transactions. Add any that are missing with “+ Add row”."),
        h("pre", { class: "unparsed" }, detail.unparsed.join("\n"))) : null);
  }

  function addRowDialog() {
    const dlg = $("#dialog");
    const f = { date: h("input", { type: "date", required: true, value: detail.rows[0]?.date || today() }),
                description: h("input", { type: "text", required: true }),
                amount: h("input", { type: "number", step: "0.01", required: true, class: "num", placeholder: "-12.50 for money out" }) };
    dlg.replaceChildren(h("form", { method: "dialog", onsubmit: async (e) => {
        if (e.submitter && e.submitter.value === "cancel") return;
        e.preventDefault();
        try { detail = await api.post(`/api/imports/${id}/rows`, { date: f.date.value, description: f.description.value, amount: dollars(f.amount.value) }); dlg.close(); draw(); }
        catch (err) { toast(err.message, true); }
      } },
      h("h2", {}, "Add a row to this import"),
      h("label", { class: "field" }, "Date", f.date), h("label", { class: "field" }, "Description", f.description),
      h("label", { class: "field" }, "Amount (negative = money out)", f.amount),
      h("div", { class: "actions" }, h("button", { class: "btn", value: "cancel", formnovalidate: true }, "Cancel"), h("button", { class: "btn primary" }, "Add"))));
    dlg.onclose = null;
    dlg.showModal();
  }
  draw();
};

// ------------------------------------------------------------------ budgets
routes.budgets = async (_arg, params) => {
  const month = params.get("month") || state.meta.default_month;
  const data = await api.get(`/api/budgets?month=${month}`);
  const withBudget = data.items.filter((b) => b.budget);
  const totalBudget = withBudget.reduce((a, b) => a + b.budget, 0);
  const totalSpent = withBudget.reduce((a, b) => a + b.spent, 0);
  render(
    sampleBanner(),
    pageHead("Plan", "Monthly budgets", monthPicker(month, (m) => (location.hash = `#/budgets?month=${m}`))),
    h("div", { class: "grid three", style: { marginBottom: "16px" } },
      h("div", { class: "card kpi" }, h("div", { class: "label" }, "Total budgeted"), h("div", { class: "value" }, money(totalBudget, { round: true }))),
      h("div", { class: "card kpi" }, h("div", { class: "label" }, `Spent in budgeted categories, ${monthLabel(month, true)}`), h("div", { class: "value" }, money(totalSpent, { round: true }))),
      h("div", { class: "card kpi" + (totalBudget - totalSpent < 0 ? " neg" : "") }, h("div", { class: "label" }, "Left to spend"), h("div", { class: "value" }, money(totalBudget - totalSpent, { round: true })))),
    h("p", { class: "small muted" }, "Budgets repeat every month. Type an amount and press Enter or Tab to save; clear it to remove the budget."),
    h("div", { class: "table-wrap" }, h("table", { id: "budget-table" },
      h("thead", {}, h("tr", {}, h("th", {}, "Category"), h("th", {}, "Monthly budget"), h("th", { class: "num" }, "Spent"), h("th", { style: { width: "34%" } }, "Progress"))),
      h("tbody", {}, data.items.map((b) => h("tr", {},
        h("td", {}, catChip(b.name, b.color)),
        h("td", {}, h("input", { type: "number", min: "0", step: "1", class: "num", value: b.budget ? centsToInput(b.budget) : "", placeholder: "no budget",
          "aria-label": `Budget for ${b.name}`, style: { maxWidth: "140px" },
          onchange: async (e) => { await attempt(() => api.put(`/api/budgets/${b.category_id}`, { amount: dollars(e.target.value) }), "Budget saved"); route(); } })),
        h("td", { class: "num" }, money(b.spent)),
        h("td", {}, b.budget ? h("div", { class: "bar-row " + b.status },
          h("div", { class: "track" }, h("div", { class: "fill", style: { width: `${Math.min(b.percent, 1) * 100}%` } })),
          h("div", { class: "sub" }, `${pct(b.percent, 0)} used · ${b.remaining >= 0 ? money(b.remaining) + " left" : money(-b.remaining) + " over"}`)) : h("span", { class: "muted small" }, "–"))))))));
};

// ------------------------------------------------------------------ recurring
routes.recurring = async () => {
  const items = await api.get("/api/recurring");
  const active = items.filter((r) => r.active);
  const subs = active.filter((r) => r.is_subscription);
  const sum = (l, k) => l.reduce((a, r) => a + r[k], 0);
  render(
    sampleBanner(),
    pageHead("Money that leaves on schedule", "Subscriptions & recurring payments"),
    h("div", { class: "grid three", style: { marginBottom: "16px" } },
      h("div", { class: "card kpi primary" }, h("div", { class: "label" }, "Subscriptions per month"), h("div", { class: "value", id: "subs-monthly" }, money(sum(subs, "monthly_cost"))), h("div", { class: "delta" }, `${money(sum(subs, "yearly_cost"), { round: true })} a year`)),
      h("div", { class: "card kpi" }, h("div", { class: "label" }, "All recurring per month"), h("div", { class: "value" }, money(sum(active, "monthly_cost"), { round: true })), h("div", { class: "delta muted" }, `${active.length} active`)),
      h("div", { class: "card kpi" }, h("div", { class: "label" }, "Possibly cancelled"), h("div", { class: "value" }, items.length - active.length), h("div", { class: "delta muted" }, "no charge when one was expected"))),
    h("p", { class: "small muted" }, "Found by looking for the same merchant charging a similar amount on a regular rhythm (weekly, every two weeks, monthly, quarterly or yearly). Items in the Subscriptions category are counted as subscriptions; change a merchant's category or add a rule to move it."),
    items.length ? h("div", { class: "table-wrap" }, h("table", { id: "recurring-table" },
      h("thead", {}, h("tr", {}, h("th", {}, "Merchant"), h("th", {}, "Category"), h("th", {}, "How often"), h("th", { class: "num" }, "Typical"), h("th", { class: "num" }, "Per month"), h("th", {}, "Last"), h("th", {}, "Next expected"), h("th", {}))),
      h("tbody", {}, items.map((r) => h("tr", { style: { opacity: r.active ? 1 : .6 } },
        h("td", {}, h("div", {}, r.description), h("div", { class: "small muted" }, `${r.occurrences} charges since ${r.first_date}`,
          r.price_changed ? h("span", { class: "pill low", style: { marginLeft: "6px" } }, `latest ${money(r.last_amount)}`) : null)),
        h("td", {}, r.is_subscription ? h("span", { class: "pill ok" }, "Subscription") : r.category),
        h("td", {}, r.cadence),
        h("td", { class: "num" }, money(r.typical_amount)),
        h("td", { class: "num" }, money(r.monthly_cost)),
        h("td", { class: "num" }, r.last_date),
        h("td", { class: "num" }, r.active ? r.next_expected : h("span", { class: "muted" }, "overdue – cancelled?")),
        h("td", { class: "actions" }, h("a", { class: "btn small ghost", href: `#/transactions?ids=${r.transaction_ids.join(",")}` }, "Charges")))))))
    : h("div", { class: "card empty" }, "No recurring payments found yet. They appear after the same charge shows up a few times."));
};

// ------------------------------------------------------------------ compare
routes.compare = async (_arg, params) => {
  const b = params.get("b") || state.meta.default_month;
  const a = params.get("a") || shiftMonth(b, -1);
  const d = await api.get(`/api/compare?a=${a}&b=${b}`);
  const go = (na, nb) => (location.hash = `#/compare?a=${na}&b=${nb}`);
  const canvas = h("canvas", { "aria-label": "Spending by category, two months" });
  const change = (va, vb, goodWhenUp) => {
    const diff = vb - va;
    if (!diff) return h("span", { class: "muted" }, "no change");
    const good = goodWhenUp ? diff > 0 : diff < 0;
    return h("span", { class: good ? "pos" : "neg" }, `${money(diff, { signed: true })}${va ? ` (${diff > 0 ? "+" : "−"}${pct(Math.abs(diff / va))})` : ""}`);
  };
  const ta = d.totals.a, tb = d.totals.b;
  render(
    sampleBanner(),
    pageHead("Month over month", "Compare spending",
      monthPicker(a, (m) => go(m, b)), h("span", { class: "muted" }, "vs"), monthPicker(b, (m) => go(a, m))),
    h("div", { class: "grid three", style: { marginBottom: "16px" } },
      [["Income", "income", true], ["Expenses", "expenses", false], ["Net savings", "net", true]].map(([label, k, up]) =>
        h("div", { class: "card kpi" }, h("div", { class: "label" }, label),
          h("div", { class: "value" }, money(tb[k], { round: true })),
          h("div", { class: "delta" }, `${monthLabel(a, true)}: ${money(ta[k], { round: true })} · `, change(ta[k], tb[k], up))))),
    h("div", { class: "card", style: { marginBottom: "16px" } }, h("div", { class: "chart-box tall" }, canvas)),
    h("div", { class: "table-wrap" }, h("table", { id: "compare-table" },
      h("thead", {}, h("tr", {}, h("th", {}, "Category"), h("th", { class: "num" }, monthLabel(a, true)), h("th", { class: "num" }, monthLabel(b, true)), h("th", { class: "num" }, "Change"))),
      h("tbody", {}, d.categories.map((c) => h("tr", {}, h("td", {}, catChip(c.name, c.color)),
        h("td", { class: "num" }, money(c.a)), h("td", { class: "num" }, money(c.b)), h("td", { class: "num" }, change(c.a, c.b, false))))))));
  chart(canvas, {
    type: "bar",
    data: { labels: d.categories.map((c) => c.name), datasets: [
      { label: monthLabel(a, true), data: d.categories.map((c) => c.a / 100), backgroundColor: cssVar("--line-2"), borderRadius: 4 },
      { label: monthLabel(b, true), data: d.categories.map((c) => c.b / 100), backgroundColor: d.categories.map((c) => c.color), borderRadius: 4 }] },
    options: { maintainAspectRatio: false, scales: { y: { ticks: { callback: (v) => money(v * 100, { round: true }) } }, x: { grid: { display: false } } } },
  });
};

// ------------------------------------------------------------------ rules & categories
function ruleDialog(rule, onSaved) {
  const dlg = $("#dialog");
  const isNew = !rule;
  rule = rule || { pattern: "", match_type: "contains", category_id: null, priority: 100, direction: "any", min_amount: null, max_amount: null, active: 1 };
  const f = {
    pattern: h("input", { type: "text", required: true, value: rule.pattern, placeholder: "e.g. netflix" }),
    match_type: h("select", {}, [["contains", "Description contains"], ["starts_with", "Description starts with"], ["exact", "Description is exactly"], ["regex", "Regular expression"]]
      .map(([v, l]) => h("option", { value: v, selected: v === rule.match_type }, l))),
    category: h("select", { required: true }, catOptions(rule.category_id, { allowNone: false })),
    priority: h("input", { type: "number", value: rule.priority, step: "1", class: "num" }),
    direction: h("select", {}, [["any", "Money in or out"], ["expense", "Money out only"], ["income", "Money in only"]].map(([v, l]) => h("option", { value: v, selected: v === rule.direction }, l))),
    min: h("input", { type: "number", step: "0.01", min: "0", value: centsToInput(rule.min_amount), placeholder: "any", class: "num" }),
    max: h("input", { type: "number", step: "0.01", min: "0", value: centsToInput(rule.max_amount), placeholder: "any", class: "num" }),
  };
  dlg.replaceChildren(h("form", { method: "dialog", onsubmit: async (e) => {
      if (e.submitter && e.submitter.value === "cancel") return;
      e.preventDefault();
      const body = { pattern: f.pattern.value, match_type: f.match_type.value, category_id: Number(f.category.value), priority: Number(f.priority.value || 100),
                     direction: f.direction.value, min_amount: f.min.value || null, max_amount: f.max.value || null, active: !!rule.active };
      try {
        if (isNew) await api.post("/api/rules", body); else await api.put(`/api/rules/${rule.id}`, body);
        dlg.close(); toast("Rule saved"); onSaved();
      } catch (err) { toast(err.message, true); }
    } },
    h("h2", {}, isNew ? "New rule" : "Edit rule"),
    h("div", { class: "form-row" }, h("label", { class: "field", style: { flex: "1" } }, "When", f.match_type), h("label", { class: "field", style: { flex: "1.3" } }, "Text", f.pattern)),
    h("label", { class: "field" }, "Set category to", f.category),
    h("div", { class: "form-row" }, h("label", { class: "field", style: { flex: "1" } }, "Applies to", f.direction), h("label", { class: "field", style: { width: "110px" } }, "Priority", f.priority)),
    h("div", { class: "form-row" }, h("label", { class: "field", style: { flex: "1" } }, "Min amount", f.min), h("label", { class: "field", style: { flex: "1" } }, "Max amount", f.max)),
    h("p", { class: "small muted" }, "Matching ignores upper/lower case. Lower priority numbers are checked first; the first matching rule wins."),
    h("div", { class: "actions" }, h("button", { class: "btn", value: "cancel", formnovalidate: true }, "Cancel"), h("button", { class: "btn primary", id: "rule-save" }, "Save rule"))));
  dlg.onclose = null;
  dlg.showModal();
  f.pattern.focus();
}

function categoryDialog(cat, onSaved) {
  const dlg = $("#dialog");
  const isNew = !cat;
  cat = cat || { name: "", kind: "expense", color: "#5b7f95" };
  const f = { name: h("input", { type: "text", required: true, value: cat.name }),
              kind: h("select", {}, [["expense", "Spending"], ["income", "Income"], ["transfer", "Transfer (not counted as income or spending)"]].map(([v, l]) => h("option", { value: v, selected: v === cat.kind }, l))),
              color: h("input", { type: "color", value: cat.color }) };
  dlg.replaceChildren(h("form", { method: "dialog", onsubmit: async (e) => {
      if (e.submitter && e.submitter.value === "cancel") return;
      e.preventDefault();
      const body = { name: f.name.value, kind: f.kind.value, color: f.color.value };
      try {
        if (isNew) await api.post("/api/categories", body); else await api.put(`/api/categories/${cat.id}`, body);
        dlg.close(); toast("Category saved"); await refreshMeta(); onSaved();
      } catch (err) { toast(err.message, true); }
    } },
    h("h2", {}, isNew ? "New category" : "Edit category"),
    h("label", { class: "field" }, "Name", f.name), h("label", { class: "field" }, "Type", f.kind), h("label", { class: "field" }, "Colour", f.color),
    h("div", { class: "actions" }, h("button", { class: "btn", value: "cancel", formnovalidate: true }, "Cancel"), h("button", { class: "btn primary" }, "Save"))));
  dlg.onclose = null;
  dlg.showModal();
}

routes.rules = async () => {
  const list = await api.get("/api/rules");
  const reload = () => route();
  const testInput = h("input", { type: "text", placeholder: "Paste a description, e.g. SQ *BLUE BOTTLE COFFEE", style: { flex: "1", minWidth: "220px" }, id: "rule-test-input" });
  const testOut = h("span", { class: "muted", id: "rule-test-out" });
  async function runTest() {
    if (!testInput.value.trim()) return;
    const r = await api.post("/api/rules/test", { description: testInput.value, amount: -10 });
    const rule = list.find((x) => x.id === r.rule_id);
    testOut.replaceChildren(r.category ? h("span", {}, "→ ", h("b", {}, r.category), h("span", { class: "muted" }, ` (rule “${rule?.pattern ?? r.rule_id}”)`)) : "No rule matches. It would stay Uncategorized.");
  }
  render(
    pageHead("Your categorization, your rules", "Rules & categories",
      h("button", { class: "btn", onclick: async () => {
          const r = await attempt(() => api.post("/api/rules/apply", { scope: "unlocked" }));
          toast(`${r.changed} transaction(s) re-categorized`);
        }, id: "apply-rules" }, "Apply rules to existing transactions"),
      h("button", { class: "btn primary", onclick: () => ruleDialog(null, reload), id: "add-rule" }, "+ New rule")),
    h("div", { class: "card", style: { marginBottom: "16px" } },
      h("div", { class: "form-row" }, testInput, h("button", { class: "btn", onclick: runTest }, "Test"), testOut),
      h("p", { class: "small muted", style: { marginBottom: 0 } }, "Rules run on this computer, top to bottom; the first match wins. Categories you pick by hand are never overwritten by rules.")),
    h("div", { class: "grid two" },
      h("div", { class: "table-wrap" }, h("table", { id: "rules-table" },
        h("thead", {}, h("tr", {}, h("th", {}, "#"), h("th", {}, "If description…"), h("th", {}, "Category"), h("th", { class: "num" }, "Used"), h("th", {}, "On"), h("th", {}))),
        h("tbody", {}, list.map((r) => h("tr", { style: { opacity: r.active ? 1 : .5 } },
          h("td", { class: "num" }, r.priority),
          h("td", {}, h("div", {}, h("span", { class: "muted small" }, { contains: "contains ", starts_with: "starts with ", exact: "is ", regex: "matches " }[r.match_type]), h("code", {}, r.pattern)),
            h("div", { class: "small muted" }, [r.direction !== "any" ? (r.direction === "expense" ? "money out only" : "money in only") : null,
              r.min_amount !== null ? `≥ ${money(r.min_amount)}` : null, r.max_amount !== null ? `≤ ${money(r.max_amount)}` : null].filter(Boolean).join(" · "))),
          h("td", {}, catChip(r.category, r.color)),
          h("td", { class: "num" }, r.uses),
          h("td", {}, h("input", { type: "checkbox", checked: !!r.active, "aria-label": "Active", onchange: async (e) => {
              await attempt(() => api.put(`/api/rules/${r.id}`, { ...r, active: e.target.checked, min_amount: centsToInput(r.min_amount) || null, max_amount: centsToInput(r.max_amount) || null }), "Rule updated"); reload();
            } })),
          h("td", { class: "actions" },
            h("button", { class: "btn small ghost", onclick: () => ruleDialog(r, reload) }, "Edit"),
            h("button", { class: "btn small ghost danger", onclick: async () => {
                if (!(await confirmBox(`Delete the rule “${r.pattern}”? Already-categorized transactions keep their category.`, "Delete rule"))) return;
                await attempt(() => api.del(`/api/rules/${r.id}`), "Rule deleted"); reload();
              } }, "Delete"))))))),
      h("div", { class: "card" },
        h("div", { class: "card-head" }, h("h2", {}, "Categories"), h("button", { class: "btn small", onclick: () => categoryDialog(null, reload) }, "+ New")),
        h("ul", { class: "list" }, state.meta.categories.map((c) => h("li", {},
          h("span", {}, catChip(c.name, c.color), h("span", { class: "small muted" }, ` · ${{ expense: "spending", income: "income", transfer: "transfer" }[c.kind]}`)),
          h("span", {},
            h("button", { class: "btn small ghost", onclick: () => categoryDialog(c, reload) }, "Edit"),
            h("button", { class: "btn small ghost danger", onclick: async () => {
                if (!(await confirmBox(`Delete “${c.name}”? Its transactions become Uncategorized and its rules and budget are removed.`, "Delete category"))) return;
                await attempt(() => api.del(`/api/categories/${c.id}`), "Category deleted"); await refreshMeta(); reload();
              } }, "Delete"))))))));
};

// ------------------------------------------------------------------ duplicates
routes.duplicates = async () => {
  const groups = await api.get("/api/duplicates");
  const reload = () => route();
  render(
    sampleBanner(),
    pageHead("Tidy up", "Possible duplicates"),
    h("p", { class: "muted" }, "Transactions with the same date, amount and description. Sometimes that's real (two coffees), sometimes the same statement was imported twice."),
    groups.length ? h("div", { class: "grid", id: "dup-groups" }, groups.map((g) => h("div", { class: "card" },
      h("div", { class: "card-head" }, h("h3", {}, `${g.date} · ${money(g.amount)} · ${g.transactions.length} copies`),
        h("div", { class: "toolbar" },
          h("button", { class: "btn small", onclick: async () => {
              await attempt(() => api.post("/api/duplicates/resolve", { ok_ids: g.transactions.map((t) => t.id) }), "Marked as not duplicates"); reload();
            } }, "Not duplicates"),
          h("button", { class: "btn small danger", onclick: async () => {
              await attempt(() => api.post("/api/duplicates/resolve", { delete_ids: g.transactions.slice(1).map((t) => t.id) }), "Duplicates removed"); await refreshMeta(); reload();
            } }, "Keep one, delete the rest"))),
      h("ul", { class: "list" }, g.transactions.map((t) => h("li", {},
        h("span", {}, sampleTag(t.is_sample), t.description, h("span", { class: "small muted" }, ` · ${t.category || "Uncategorized"} · ${t.source}${t.account ? " · " + t.account : ""}`)),
        h("span", { class: "num" }, money(t.amount))))))))
    : h("div", { class: "card empty" }, h("h2", {}, "No duplicates"), "Everything looks unique."));
};

// ------------------------------------------------------------------ reports
routes.reports = async () => {
  const months = state.meta.months.length ? state.meta.months : [thisMonth()];
  let end = months[months.length - 1];
  let start = months[Math.max(0, months.length - 6)];
  const startSel = monthPicker(start, (m) => { start = m; links(); }, months);
  const endSel = monthPicker(end, (m) => { end = m; links(); }, months);
  const box = h("div", { class: "grid three", style: { marginTop: "16px" } });
  function links() {
    const q = `start=${start <= end ? start : end}&end=${start <= end ? end : start}`;
    box.replaceChildren(...clean(
      [["pdf", "PDF report", "A printable summary: totals, monthly trend chart, category breakdown, budgets, subscriptions and every transaction."],
       ["xlsx", "Excel workbook", "Summary, Monthly, Categories, Budgets and Recurring sheets with live formulas over a Transactions sheet."],
       ["csv", "CSV", "Every transaction in the period, for any other tool or spreadsheet."]].map(([fmt, title, desc]) =>
        h("div", { class: "card" }, h("h2", {}, title), h("p", { class: "small muted" }, desc),
          h("a", { class: "btn primary", href: `/api/export?format=${fmt}&${q}`, download: "", id: `export-${fmt}` }, `Download ${fmt.toUpperCase()}`)))));
  }
  links();
  render(
    sampleBanner(),
    pageHead("Share", "Reports & exports"),
    h("div", { class: "card" }, h("div", { class: "form-row" },
      h("label", { class: "field" }, "From", startSel), h("label", { class: "field" }, "To", endSel)),
      h("p", { class: "small muted", style: { marginBottom: 0 } }, "Files are generated on this computer and saved by your browser. Nothing is uploaded.")),
    box);
};

// ------------------------------------------------------------------ settings
routes.settings = async () => {
  const currencies = ["USD", "EUR", "GBP", "CAD", "AUD", "NZD", "CHF", "JPY", "INR", "ZAR", "MXN"];
  render(
    pageHead("Housekeeping", "Settings"),
    h("div", { class: "grid two" },
      h("div", { class: "card" }, h("h2", {}, "Currency"),
        h("p", { class: "small muted" }, "Used for display and exports. Amounts are not converted."),
        h("select", { id: "currency", onchange: async (e) => { await attempt(() => api.put("/api/settings", { currency: e.target.value }), "Currency saved"); await refreshMeta(); } },
          currencies.map((c) => h("option", { value: c, selected: c === state.currency }, c)))),
      h("div", { class: "card" }, h("h2", {}, "Sample data"),
        h("p", { class: "small muted" }, "Six months of made-up transactions, each marked SAMPLE, so you can explore the dashboard. Removing it never touches your own data."),
        state.meta.has_sample
          ? h("button", { class: "btn danger", onclick: removeSample }, "Remove sample data")
          : h("button", { class: "btn", onclick: loadSample, id: "load-sample" }, "Load sample data")),
      h("div", { class: "card" }, h("h2", {}, "Privacy"),
        h("ul", { class: "small" },
          h("li", {}, "The app runs at 127.0.0.1 and is not reachable from other devices."),
          h("li", {}, "No analytics, no fonts or scripts from the internet, no AI services. The page is locked to this computer by a Content Security Policy."),
          h("li", {}, "Categorization uses only the rules you can see and edit."))),
      h("div", { class: "card" }, h("h2", {}, "Your data file"),
        h("p", { class: "small" }, "Everything is stored in one SQLite file. Back it up by copying it:"),
        h("code", { class: "small", style: { wordBreak: "break-all" } }, state.meta.db_path))));
};

// ------------------------------------------------------------------ boot
(async function boot() {
  chartDefaults();
  try { await refreshMeta(); }
  catch (e) { render(h("div", { class: "card empty" }, h("h2", {}, "Can't reach the local server"), h("p", {}, "Start it with: python run.py"))); return; }
  route();
})();

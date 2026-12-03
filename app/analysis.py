"""All money calculations live here so they can be unit-tested against known sample data.

Definitions (all amounts in cents):
* Transfers (categories of kind 'transfer', e.g. moving money to savings or paying a
  credit card) are left out of income and expenses so nothing is counted twice.
* Expenses = minus the sum of amounts in expense categories, plus uncategorized money out.
  A refund (positive amount) in an expense category lowers that category's spending.
* Income   = sum of amounts in income categories, plus uncategorized money in.
* Net savings = income - expenses (equals the sum of every non-transfer amount).
* Savings rate = net savings / income.
"""
import statistics
from collections import defaultdict
from datetime import date, timedelta

from .parsing import merchant_key, month_range, normalize_description, shift_month

_CLASS_SQL = """
    CASE
        WHEN c.kind = 'transfer' THEN 'transfer'
        WHEN c.kind = 'income' THEN 'income'
        WHEN c.kind = 'expense' THEN 'expense'
        WHEN t.amount > 0 THEN 'income'
        ELSE 'expense'
    END
"""


def month_totals(conn, start_month, end_month):
    """{month: {'income', 'expenses', 'net', 'transfers'}} for every month in the range."""
    out = {m: {"income": 0, "expenses": 0, "net": 0, "transfers": 0} for m in month_range(start_month, end_month)}
    rows = conn.execute(
        f"""SELECT substr(t.date, 1, 7) AS month, {_CLASS_SQL} AS cls, SUM(t.amount) AS total
            FROM transactions t LEFT JOIN categories c ON c.id = t.category_id
            WHERE substr(t.date, 1, 7) BETWEEN ? AND ?
            GROUP BY month, cls""",
        (start_month, end_month),
    ).fetchall()
    for r in rows:
        bucket = out[r["month"]]
        if r["cls"] == "income":
            bucket["income"] += r["total"]
        elif r["cls"] == "expense":
            bucket["expenses"] += -r["total"]
        else:
            bucket["transfers"] += r["total"]
    for b in out.values():
        b["net"] = b["income"] - b["expenses"]
        b["savings_rate"] = round(b["net"] / b["income"], 4) if b["income"] > 0 else None
    return out


def summary(conn, start_month, end_month):
    months = month_totals(conn, start_month, end_month)
    income = sum(m["income"] for m in months.values())
    expenses = sum(m["expenses"] for m in months.values())
    net = income - expenses
    return {
        "income": income, "expenses": expenses, "net": net,
        "savings_rate": round(net / income, 4) if income > 0 else None,
        "months": len(months),
        "avg_monthly_expenses": round(expenses / len(months)) if months else 0,
    }


def category_spending(conn, start_month, end_month):
    """Spending per expense category (uncategorized money out included as 'Uncategorized')."""
    rows = conn.execute(
        f"""SELECT COALESCE(c.id, 0) AS id, COALESCE(c.name, 'Uncategorized') AS name,
                   COALESCE(c.color, '#b0a99f') AS color, -SUM(t.amount) AS spent, COUNT(*) AS count
            FROM transactions t LEFT JOIN categories c ON c.id = t.category_id
            WHERE substr(t.date, 1, 7) BETWEEN ? AND ? AND {_CLASS_SQL} = 'expense'
            GROUP BY COALESCE(c.id, 0)
            ORDER BY spent DESC""",
        (start_month, end_month),
    ).fetchall()
    return [dict(r) for r in rows]


def income_by_category(conn, start_month, end_month):
    rows = conn.execute(
        f"""SELECT COALESCE(c.id, 0) AS id, COALESCE(c.name, 'Uncategorized') AS name, SUM(t.amount) AS total
            FROM transactions t LEFT JOIN categories c ON c.id = t.category_id
            WHERE substr(t.date, 1, 7) BETWEEN ? AND ? AND {_CLASS_SQL} = 'income'
            GROUP BY COALESCE(c.id, 0) ORDER BY total DESC""",
        (start_month, end_month),
    ).fetchall()
    return [dict(r) for r in rows]


def budget_progress(conn, month):
    spent = {r["id"]: r["spent"] for r in category_spending(conn, month, month)}
    rows = conn.execute(
        """SELECT c.id, c.name, c.color, b.amount AS budget
           FROM budgets b JOIN categories c ON c.id = b.category_id
           WHERE c.kind = 'expense' ORDER BY c.name"""
    ).fetchall()
    out = []
    for r in rows:
        s = spent.get(r["id"], 0)
        pct = s / r["budget"] if r["budget"] else 0
        out.append({
            "category_id": r["id"], "name": r["name"], "color": r["color"], "budget": r["budget"],
            "spent": s, "remaining": r["budget"] - s, "percent": round(pct, 4),
            "status": "over" if s > r["budget"] else ("warning" if pct >= 0.85 else "ok"),
        })
    return out


def compare_months(conn, a, b):
    """Per-category spending for month a vs month b (b is usually the later month)."""
    sa = {r["name"]: r for r in category_spending(conn, a, a)}
    sb = {r["name"]: r for r in category_spending(conn, b, b)}
    names = sorted(set(sa) | set(sb), key=lambda n: -(sb.get(n, {}).get("spent", 0) + sa.get(n, {}).get("spent", 0)))
    rows = []
    for n in names:
        va = sa.get(n, {}).get("spent", 0)
        vb = sb.get(n, {}).get("spent", 0)
        rows.append({
            "name": n, "color": (sb.get(n) or sa.get(n))["color"], "a": va, "b": vb, "change": vb - va,
            "change_pct": round((vb - va) / va, 4) if va else None,
        })
    ta, tb = month_totals(conn, a, a)[a], month_totals(conn, b, b)[b]
    return {"a": a, "b": b, "categories": rows, "totals": {"a": ta, "b": tb}}


# ---------------------------------------------------------------- recurring payments

CADENCES = [
    # name, typical gap in days, tolerance, minimum occurrences, months per occurrence
    ("weekly", 7, 2, 3, 12 / 52),
    ("biweekly", 14, 3, 3, 12 / 26),
    ("monthly", 30.4, 4, 3, 1),
    ("quarterly", 91, 10, 2, 3),
    ("yearly", 365, 20, 2, 12),
]


def _detect_cadence(dates):
    gaps = [(b - a).days for a, b in zip(dates, dates[1:])]
    if not gaps:
        return None
    median_gap = statistics.median(gaps)
    for name, days, tol, min_n, months_per in CADENCES:
        if abs(median_gap - days) <= tol and len(dates) >= min_n:
            on_time = sum(1 for g in gaps if abs(g - days) <= tol)
            if on_time / len(gaps) >= 0.75:
                return name, days, tol, months_per
    return None


def find_recurring(conn, as_of=None):
    """Group money-out transactions by merchant and look for a regular rhythm with stable amounts."""
    as_of = as_of or date.today()
    rows = conn.execute(
        """SELECT t.id, t.date, t.description, t.amount, t.category_id, c.name AS category, c.kind
           FROM transactions t LEFT JOIN categories c ON c.id = t.category_id
           WHERE t.amount < 0 AND COALESCE(c.kind, 'expense') <> 'transfer'
           ORDER BY t.date"""
    ).fetchall()
    groups = defaultdict(list)
    for r in rows:
        groups[merchant_key(r["description"])].append(r)

    found = []
    for key, txs in groups.items():
        if len(txs) < 2 or not key:
            continue
        # one charge per day per merchant (a same-day double charge is a duplicate, not a rhythm)
        by_day = {}
        for t in txs:
            by_day.setdefault(t["date"], t)
        txs = list(by_day.values())
        amounts = [-t["amount"] for t in txs]
        med = statistics.median(amounts)
        stable = sum(1 for a in amounts if abs(a - med) <= max(med * 0.2, 200))
        if stable / len(amounts) < 0.8:
            continue
        dates = [date.fromisoformat(t["date"]) for t in txs]
        cadence = _detect_cadence(dates)
        if not cadence:
            continue
        name, days, tol, months_per = cadence
        last = dates[-1]
        typical = round(statistics.median(amounts))
        next_due = last + timedelta(days=round(days))
        if name in ("weekly", "biweekly") and (last - dates[0]).days > 0:
            # e.g. "twice a month" charges look biweekly; use the observed rate for the monthly cost
            per_month = (len(dates) - 1) / ((last - dates[0]).days / 30.44)
            months_per = 1 / per_month
        active = (as_of - last).days <= days * 1.5 + tol
        latest = txs[-1]
        found.append({
            "merchant": key,
            "description": latest["description"],
            "category": latest["category"] or "Uncategorized",
            "category_id": latest["category_id"],
            "cadence": name,
            "occurrences": len(txs),
            "typical_amount": typical,
            "last_amount": -latest["amount"],
            "monthly_cost": round(typical / months_per),
            "yearly_cost": round(typical / months_per * 12),
            "first_date": dates[0].isoformat(),
            "last_date": last.isoformat(),
            "next_expected": next_due.isoformat(),
            "active": active,
            "is_subscription": (latest["category"] or "").lower() == "subscriptions",
            # a fixed price that just changed (e.g. a subscription price rise); bills that always vary don't count
            "price_changed": len(set(amounts[:-1])) == 1 and amounts[-1] != amounts[0],
            "transaction_ids": [t["id"] for t in txs],
        })
    found.sort(key=lambda r: (not r["active"], -r["monthly_cost"]))
    return found


# ---------------------------------------------------------------- duplicates

def find_duplicates(conn):
    """Groups of stored transactions with the same date, amount and (normalized) description."""
    rows = conn.execute(
        """SELECT t.id, t.date, t.description, t.amount, t.source, t.account, t.is_sample, t.dup_ok,
                  c.name AS category
           FROM transactions t LEFT JOIN categories c ON c.id = t.category_id
           ORDER BY t.date, t.id"""
    ).fetchall()
    groups = defaultdict(list)
    for r in rows:
        groups[(r["date"], r["amount"], normalize_description(r["description"]))].append(dict(r))
    out = []
    for (d, amt, _), items in groups.items():
        if len(items) > 1 and not all(i["dup_ok"] for i in items):
            out.append({"date": d, "amount": amt, "transactions": items})
    return out


def match_existing(conn, d, amount, description):
    """For an incoming row: ('exact', id) / ('possible', id) / (None, None)."""
    norm = normalize_description(description)
    key = merchant_key(description)
    candidates = conn.execute(
        "SELECT id, date, description FROM transactions WHERE amount = ? AND date BETWEEN date(?, '-3 day') AND date(?, '+3 day')",
        (amount, d, d),
    ).fetchall()
    possible = None
    for c in candidates:
        if c["date"] == d and normalize_description(c["description"]) == norm:
            return "exact", c["id"]
        if merchant_key(c["description"]) == key and possible is None:
            possible = c["id"]
    if possible:
        return "possible", possible
    return None, None


# ---------------------------------------------------------------- dashboard

def available_months(conn):
    return [r[0] for r in conn.execute("SELECT DISTINCT substr(date, 1, 7) FROM transactions ORDER BY 1")]


def dashboard(conn, month, as_of=None):
    prev = shift_month(month, -1)
    start = shift_month(month, -11)
    totals = month_totals(conn, start, month)
    recurring = [r for r in find_recurring(conn, as_of) if r["active"]]
    subs = [r for r in recurring if r["is_subscription"]]
    return {
        "month": month,
        "current": totals[month],
        "previous": totals[prev] if prev in totals else month_totals(conn, prev, prev)[prev],
        "breakdown": category_spending(conn, month, month),
        "trend": [{"month": m, **v} for m, v in totals.items()],
        "budgets": budget_progress(conn, month),
        "recurring": recurring,
        "subscriptions_monthly": sum(r["monthly_cost"] for r in subs),
        "recurring_monthly": sum(r["monthly_cost"] for r in recurring),
        "duplicates": len(find_duplicates(conn)),
    }

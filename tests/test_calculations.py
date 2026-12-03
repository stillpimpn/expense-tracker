"""Calculations checked against the clearly labeled SAMPLE data set (app/sample_data.py).

Expected numbers are worked out by hand from the sample definition, not by calling the code:
  six months 2026-06 .. 2026-11, month index i = 0..5
  income   = 2 x 2,600.00                                       = 5,200.00 every month
  fixed    = rent 1,650 + Netflix 15.49 + Spotify 11.99 + gym 24.99
           + electric 92 + groceries (82.40+64.15+97.30+71.05 = 314.90)
           + Starbucks 4 x 6.75 = 27 + Chipotle 14.25 + Shell 2 x 45 = 90  = 2,240.62
  expenses = 2,240.62 + 7*i + Amazon[i] (+14.25 dup Chipotle in i=2) (-20 refund in i=4)
  Amazon   = 23.99, 56.10, 12.49, 88.00, 34.75, 140.20
"""
from app import analysis
from app.sample_data import sample_rows

MONTHS = ["2026-06", "2026-07", "2026-08", "2026-09", "2026-10", "2026-11"]
EXPECTED_EXPENSES = {  # cents, by hand
    "2026-06": 226461,  # 2240.62 + 0  + 23.99
    "2026-07": 230372,  # 2240.62 + 7  + 56.10
    "2026-08": 228136,  # 2240.62 + 14 + 12.49 + 14.25
    "2026-09": 234962,  # 2240.62 + 21 + 88.00
    "2026-10": 228337,  # 2240.62 + 28 + 34.75 - 20.00
    "2026-11": 241582,  # 2240.62 + 35 + 140.20
}


def test_every_sample_row_is_labeled(sample_conn):
    rows = sample_conn.execute("SELECT description, is_sample, account FROM transactions").fetchall()
    assert rows and all(r["description"].startswith("SAMPLE ") for r in rows)
    assert all(r["is_sample"] == 1 and "Sample" in r["account"] for r in rows)
    assert len(rows) == len(sample_rows("2026-11"))


def test_monthly_income_expenses_net(sample_conn):
    totals = analysis.month_totals(sample_conn, "2026-06", "2026-11")
    for m in MONTHS:
        assert totals[m]["income"] == 520000, m
        assert totals[m]["expenses"] == EXPECTED_EXPENSES[m], m
        assert totals[m]["net"] == 520000 - EXPECTED_EXPENSES[m], m
        assert totals[m]["transfers"] == -50000, m  # savings transfer: tracked but not counted


def test_net_equals_sum_of_non_transfer_amounts(sample_conn):
    raw = sample_conn.execute(
        """SELECT SUM(t.amount) FROM transactions t LEFT JOIN categories c ON c.id = t.category_id
           WHERE COALESCE(c.kind, '') <> 'transfer'""").fetchone()[0]
    assert analysis.summary(sample_conn, "2026-06", "2026-11")["net"] == raw


def test_period_summary_and_savings_rate(sample_conn):
    s = analysis.summary(sample_conn, "2026-06", "2026-11")
    total_exp = sum(EXPECTED_EXPENSES.values())
    assert s["income"] == 3120000
    assert s["expenses"] == total_exp == 1389850
    assert s["net"] == 3120000 - 1389850
    assert s["savings_rate"] == round((3120000 - 1389850) / 3120000, 4)
    assert s["avg_monthly_expenses"] == round(1389850 / 6)


def test_category_breakdown_latest_month(sample_conn):
    cats = {c["name"]: c["spent"] for c in analysis.category_spending(sample_conn, "2026-11", "2026-11")}
    assert cats["Rent & Housing"] == 165000
    assert cats["Groceries"] == 31490 + 4 * 500  # each of 4 trips + 5.00 in month i=5
    assert cats["Subscriptions"] == 1549 + 1199 + 2499
    assert cats["Utilities"] == 9200 + 1500
    assert cats["Dining"] == 2700 + 1425
    assert cats["Transportation"] == 9000
    assert cats["Shopping"] == 14020
    assert sum(cats.values()) == EXPECTED_EXPENSES["2026-11"]
    assert "Transfers" not in cats and "Uncategorized" not in cats


def test_refund_reduces_category_spending(sample_conn):
    shopping = {c["name"]: c["spent"] for c in analysis.category_spending(sample_conn, "2026-10", "2026-10")}["Shopping"]
    assert shopping == 3475 - 2000


def test_budget_progress(sample_conn):
    b = {x["name"]: x for x in analysis.budget_progress(sample_conn, "2026-11")}
    assert b["Shopping"]["budget"] == 10000 and b["Shopping"]["spent"] == 14020
    assert b["Shopping"]["remaining"] == -4020 and b["Shopping"]["status"] == "over"
    assert b["Groceries"]["spent"] == 33490 and b["Groceries"]["status"] == "warning"  # 95.7 %
    assert b["Dining"]["status"] == "ok" and b["Dining"]["remaining"] == 6000 - 4125
    assert b["Rent & Housing"]["percent"] == 1.0


def test_compare_months(sample_conn):
    d = analysis.compare_months(sample_conn, "2026-10", "2026-11")
    shopping = next(c for c in d["categories"] if c["name"] == "Shopping")
    assert (shopping["a"], shopping["b"], shopping["change"]) == (1475, 14020, 12545)
    assert d["totals"]["b"]["expenses"] - d["totals"]["a"]["expenses"] == 241582 - 228337


def test_recurring_detection(sample_conn):
    from datetime import date
    found = {r["description"]: r for r in analysis.find_recurring(sample_conn, as_of=date(2026, 12, 1))}
    assert found["SAMPLE NETFLIX.COM"]["cadence"] == "monthly"
    assert found["SAMPLE NETFLIX.COM"]["monthly_cost"] == 1549
    assert found["SAMPLE SPOTIFY USA"]["is_subscription"]
    assert found["SAMPLE RENT - OAK STREET APARTMENTS"]["monthly_cost"] == 165000
    assert found["SAMPLE PG&E ELECTRIC BILL"]["cadence"] == "monthly"  # amounts vary a little
    assert not found["SAMPLE PG&E ELECTRIC BILL"]["price_changed"]
    # irregular habits and variable shopping are not "recurring"
    assert "SAMPLE STARBUCKS STORE" not in found
    assert "SAMPLE WHOLE FOODS MARKET" not in found
    assert "SAMPLE AMAZON MKTP US" not in found
    # transfers and income never show up here
    assert not any("TRANSFER" in k or "PAYROLL" in k for k in found)
    subs = [r for r in found.values() if r["is_subscription"]]
    assert sum(r["monthly_cost"] for r in subs) == 1549 + 1199 + 2499
    assert all(r["active"] for r in found.values())


def test_recurring_marks_cancelled_when_overdue(sample_conn):
    from datetime import date
    found = {r["description"]: r for r in analysis.find_recurring(sample_conn, as_of=date(2027, 3, 1))}
    assert not found["SAMPLE NETFLIX.COM"]["active"]


def test_duplicate_detection(sample_conn):
    groups = analysis.find_duplicates(sample_conn)
    assert len(groups) == 1
    g = groups[0]
    assert g["date"] == "2026-08-09" and g["amount"] == -1425 and len(g["transactions"]) == 2


def test_dashboard_payload(sample_conn):
    from datetime import date
    d = analysis.dashboard(sample_conn, "2026-11", as_of=date(2026, 12, 1))
    assert d["current"]["expenses"] == 241582 and d["previous"]["expenses"] == 228337
    assert len(d["trend"]) == 12 and d["trend"][-1]["month"] == "2026-11"
    assert d["subscriptions_monthly"] == 5247
    assert d["duplicates"] == 1

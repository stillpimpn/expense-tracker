"""Clearly labeled SAMPLE data for trying the app and for testing the calculations.

Every sample row:
  * starts its description with "SAMPLE",
  * is stored with is_sample = 1 and account "Sample Checking (demo)",
  * can be removed in one click (Settings -> Remove sample data) without touching real data.

The numbers are deliberately simple so the expected totals can be worked out by hand.
For month index i (0 = oldest of the six months):
  income   = 2 x 2,600.00 payroll                                 = 5,200.00
  expenses = 2,240.62 fixed + 7.00*i + amazon[i]
             (+14.25 duplicate Chipotle charge when i == 2)
             (-20.00 Amazon refund when i == 4)
  transfer to savings 500.00 is excluded from income and expenses.
"""
from .parsing import shift_month

SAMPLE_ACCOUNT = "Sample Checking (demo)"
AMAZON = [23.99, 56.10, 12.49, 88.00, 34.75, 140.20]
SAMPLE_BUDGETS = {  # monthly, in dollars
    "Groceries": 350.00, "Dining": 60.00, "Rent & Housing": 1650.00, "Utilities": 120.00,
    "Transportation": 100.00, "Subscriptions": 50.00, "Shopping": 100.00,
}


def sample_rows(end_month, months=6):
    rows = []
    for i in range(months):
        ym = shift_month(end_month, i - (months - 1))

        def add(day, desc, dollars):
            rows.append((f"{ym}-{day:02d}", f"SAMPLE {desc}", round(dollars * 100)))

        add(1, "ACME CORP PAYROLL DIRECT DEP", 2600.00)
        add(15, "ACME CORP PAYROLL DIRECT DEP", 2600.00)
        add(2, "RENT - OAK STREET APARTMENTS", -1650.00)
        add(5, "NETFLIX.COM", -15.49)
        add(8, "SPOTIFY USA", -11.99)
        add(18, "PLANET FITNESS CLUB FEES", -24.99)
        add(12, "PG&E ELECTRIC BILL", -(92.00 + 3 * i))
        for day, base in ((6, 82.40), (13, 64.15), (20, 97.30), (27, 71.05)):
            add(day, "WHOLE FOODS MARKET", -(base + i))
        for day in (3, 7, 19, 26):  # irregular on purpose: a habit, not a subscription
            add(day, "STARBUCKS STORE", -6.75)
        add(9, "CHIPOTLE ONLINE", -14.25)
        if i == 2:
            add(9, "CHIPOTLE ONLINE", -14.25)  # deliberate duplicate charge
        add(11, "SHELL OIL STATION", -45.00)
        add(25, "SHELL OIL STATION", -45.00)
        add(21, "AMAZON MKTP US", -AMAZON[i])
        if i == 4:
            add(23, "AMAZON MKTP US REFUND", 20.00)
        add(16, "TRANSFER TO SAVINGS", -500.00)
    return rows


def load_sample(conn, end_month, months=6):
    from .rules import categorize, load_rules

    remove_sample(conn)
    rules = load_rules(conn)
    for d, desc, amount in sample_rows(end_month, months):
        cat, rule_id = categorize(rules, desc, amount)
        conn.execute(
            """INSERT INTO transactions(date, description, amount, category_id, rule_id, account, source, is_sample)
               VALUES (?, ?, ?, ?, ?, ?, 'sample', 1)""",
            (d, desc, amount, cat, rule_id, SAMPLE_ACCOUNT),
        )
    ids = {r["name"]: r["id"] for r in conn.execute("SELECT id, name FROM categories")}
    for name, dollars in SAMPLE_BUDGETS.items():
        if name in ids:
            conn.execute("INSERT OR IGNORE INTO budgets(category_id, amount) VALUES (?, ?)", (ids[name], round(dollars * 100)))
    conn.execute("INSERT OR REPLACE INTO settings(key, value) VALUES ('sample_budgets', '1')")
    conn.commit()


def remove_sample(conn):
    n = conn.execute("DELETE FROM transactions WHERE is_sample = 1").rowcount
    # drop the demo budgets too, unless the user has changed them
    for name, dollars in SAMPLE_BUDGETS.items():
        conn.execute(
            """DELETE FROM budgets WHERE amount = ? AND category_id = (SELECT id FROM categories WHERE name = ?)""",
            (round(dollars * 100), name),
        )
    conn.commit()
    return n

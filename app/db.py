"""SQLite storage. Everything lives in one local file (default: data/expenses.db).

Money is stored as integer cents to avoid floating-point rounding errors.
Sign convention: negative = money out (expense), positive = money in (income).
"""
import sqlite3
from pathlib import Path

SCHEMA = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS categories (
    id      INTEGER PRIMARY KEY,
    name    TEXT NOT NULL UNIQUE COLLATE NOCASE,
    kind    TEXT NOT NULL DEFAULT 'expense' CHECK (kind IN ('expense', 'income', 'transfer')),
    color   TEXT NOT NULL DEFAULT '#8a8a8a'
);

CREATE TABLE IF NOT EXISTS rules (
    id          INTEGER PRIMARY KEY,
    pattern     TEXT NOT NULL,
    match_type  TEXT NOT NULL DEFAULT 'contains'
                CHECK (match_type IN ('contains', 'starts_with', 'exact', 'regex')),
    category_id INTEGER NOT NULL REFERENCES categories(id) ON DELETE CASCADE,
    priority    INTEGER NOT NULL DEFAULT 100,
    direction   TEXT NOT NULL DEFAULT 'any' CHECK (direction IN ('any', 'expense', 'income')),
    min_amount  INTEGER,            -- cents, compared to the absolute amount
    max_amount  INTEGER,
    active      INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS imports (
    id          INTEGER PRIMARY KEY,
    filename    TEXT NOT NULL,
    file_type   TEXT NOT NULL,
    status      TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'committed', 'discarded')),
    method      TEXT,               -- how rows were extracted (header, table, text-lines ...)
    notes       TEXT,               -- JSON list of file-level warnings
    unparsed    TEXT,               -- JSON list of lines we could not read
    created_at  TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);

CREATE TABLE IF NOT EXISTS transactions (
    id              INTEGER PRIMARY KEY,
    date            TEXT NOT NULL,              -- YYYY-MM-DD
    description     TEXT NOT NULL,
    amount          INTEGER NOT NULL,           -- cents, signed
    category_id     INTEGER REFERENCES categories(id) ON DELETE SET NULL,
    category_locked INTEGER NOT NULL DEFAULT 0, -- 1 = set by hand, rules won't overwrite it
    rule_id         INTEGER REFERENCES rules(id) ON DELETE SET NULL,
    account         TEXT,
    notes           TEXT,
    source          TEXT NOT NULL DEFAULT 'manual',
    import_id       INTEGER REFERENCES imports(id) ON DELETE SET NULL,
    is_sample       INTEGER NOT NULL DEFAULT 0,
    dup_ok          INTEGER NOT NULL DEFAULT 0, -- user confirmed "not a duplicate"
    created_at      TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);
CREATE INDEX IF NOT EXISTS idx_tx_date ON transactions(date);
CREATE INDEX IF NOT EXISTS idx_tx_category ON transactions(category_id);

CREATE TABLE IF NOT EXISTS staged_transactions (
    id              INTEGER PRIMARY KEY,
    import_id       INTEGER NOT NULL REFERENCES imports(id) ON DELETE CASCADE,
    row_no          INTEGER,
    date            TEXT,
    description     TEXT,
    amount          INTEGER,
    category_id     INTEGER REFERENCES categories(id) ON DELETE SET NULL,
    category_locked INTEGER NOT NULL DEFAULT 0,
    rule_id         INTEGER,
    confidence      REAL NOT NULL DEFAULT 1.0,
    issues          TEXT,           -- JSON list of strings
    include         INTEGER NOT NULL DEFAULT 1,
    duplicate_of    INTEGER,
    duplicate_kind  TEXT,           -- exact | possible | in_file
    raw             TEXT
);

CREATE TABLE IF NOT EXISTS budgets (
    category_id INTEGER PRIMARY KEY REFERENCES categories(id) ON DELETE CASCADE,
    amount      INTEGER NOT NULL    -- monthly budget, cents (positive)
);

CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT
);
"""

DEFAULT_CATEGORIES = [
    ("Groceries", "expense", "#5b8c5a"),
    ("Dining", "expense", "#d9822b"),
    ("Rent & Housing", "expense", "#3f5f8a"),
    ("Utilities", "expense", "#6a8caf"),
    ("Transportation", "expense", "#b5651d"),
    ("Subscriptions", "expense", "#8e5ea2"),
    ("Shopping", "expense", "#c44e52"),
    ("Health", "expense", "#2a9d8f"),
    ("Entertainment", "expense", "#e9c46a"),
    ("Travel", "expense", "#457b9d"),
    ("Insurance", "expense", "#7d6b5d"),
    ("Fees & Charges", "expense", "#a05252"),
    ("Salary", "income", "#2e7d4f"),
    ("Other Income", "income", "#6aa84f"),
    ("Transfers", "transfer", "#9e9e9e"),
]

# (pattern, match_type, category, priority, direction)
# Lower priority number = checked first. Specific patterns sit before generic ones
# (e.g. "uber eats" before "uber", "amazon prime" before "amazon").
DEFAULT_RULES = [
    ("uber eats", "contains", "Dining", 10, "any"),
    ("amazon prime", "contains", "Subscriptions", 10, "any"),
    ("transfer", "contains", "Transfers", 20, "any"),
    ("credit card payment", "contains", "Transfers", 20, "any"),
    ("autopay", "contains", "Transfers", 30, "any"),
    ("payroll", "contains", "Salary", 30, "income"),
    ("direct dep", "contains", "Salary", 30, "income"),
    ("salary", "contains", "Salary", 30, "income"),
    ("interest", "contains", "Other Income", 40, "income"),
    ("netflix", "contains", "Subscriptions", 50, "any"),
    ("spotify", "contains", "Subscriptions", 50, "any"),
    ("hulu", "contains", "Subscriptions", 50, "any"),
    ("disney+", "contains", "Subscriptions", 50, "any"),
    ("youtube premium", "contains", "Subscriptions", 50, "any"),
    ("apple.com/bill", "contains", "Subscriptions", 50, "any"),
    ("icloud", "contains", "Subscriptions", 50, "any"),
    ("adobe", "contains", "Subscriptions", 50, "any"),
    ("planet fitness", "contains", "Subscriptions", 50, "any"),
    ("whole foods", "contains", "Groceries", 60, "any"),
    ("trader joe", "contains", "Groceries", 60, "any"),
    ("safeway", "contains", "Groceries", 60, "any"),
    ("kroger", "contains", "Groceries", 60, "any"),
    ("aldi", "contains", "Groceries", 60, "any"),
    ("costco", "contains", "Groceries", 70, "any"),
    ("starbucks", "contains", "Dining", 60, "any"),
    ("chipotle", "contains", "Dining", 60, "any"),
    ("mcdonald", "contains", "Dining", 60, "any"),
    ("doordash", "contains", "Dining", 60, "any"),
    ("restaurant", "contains", "Dining", 80, "any"),
    ("cafe", "contains", "Dining", 80, "any"),
    (r"\brent\b", "regex", "Rent & Housing", 60, "expense"),
    ("mortgage", "contains", "Rent & Housing", 60, "expense"),
    ("pg&e", "contains", "Utilities", 60, "any"),
    ("electric", "contains", "Utilities", 60, "any"),
    ("water", "contains", "Utilities", 70, "any"),
    ("comcast", "contains", "Utilities", 60, "any"),
    ("verizon", "contains", "Utilities", 60, "any"),
    ("at&t", "contains", "Utilities", 60, "any"),
    ("uber", "contains", "Transportation", 60, "any"),
    ("lyft", "contains", "Transportation", 60, "any"),
    ("shell", "contains", "Transportation", 60, "any"),
    ("chevron", "contains", "Transportation", 60, "any"),
    ("exxon", "contains", "Transportation", 60, "any"),
    ("parking", "contains", "Transportation", 70, "any"),
    ("amazon", "contains", "Shopping", 80, "any"),
    ("target", "contains", "Shopping", 80, "any"),
    ("best buy", "contains", "Shopping", 80, "any"),
    ("cvs", "contains", "Health", 60, "any"),
    ("walgreens", "contains", "Health", 60, "any"),
    ("pharmacy", "contains", "Health", 60, "any"),
    ("geico", "contains", "Insurance", 60, "any"),
    ("state farm", "contains", "Insurance", 60, "any"),
    (r"\bfees?\b", "regex", "Fees & Charges", 90, "expense"),
]


def connect(path):
    conn = sqlite3.connect(str(path), detect_types=0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db(path):
    """Create the database file and seed default categories/rules on first run."""
    path = Path(path)
    if str(path) != ":memory:":
        path.parent.mkdir(parents=True, exist_ok=True)
    conn = connect(path)
    conn.executescript(SCHEMA)
    if conn.execute("SELECT COUNT(*) FROM categories").fetchone()[0] == 0:
        seed_defaults(conn)
    conn.commit()
    return conn


def seed_defaults(conn):
    conn.executemany(
        "INSERT INTO categories(name, kind, color) VALUES (?, ?, ?)", DEFAULT_CATEGORIES
    )
    ids = {r["name"]: r["id"] for r in conn.execute("SELECT id, name FROM categories")}
    conn.executemany(
        "INSERT INTO rules(pattern, match_type, category_id, priority, direction) VALUES (?, ?, ?, ?, ?)",
        [(p, m, ids[c], pr, d) for p, m, c, pr, d in DEFAULT_RULES],
    )
    conn.execute("INSERT OR IGNORE INTO settings(key, value) VALUES ('currency', 'USD')")

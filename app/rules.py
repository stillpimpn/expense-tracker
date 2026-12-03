"""Rule-based categorization. No AI, no network: just ordered, editable rules.

Rules are checked in priority order (lowest number first, then oldest first).
The first active rule that matches wins.
"""
import re

MATCH_TYPES = ("contains", "starts_with", "exact", "regex")


def validate_rule(data):
    """Return an error message or None."""
    pattern = (data.get("pattern") or "").strip()
    if not pattern:
        return "Pattern is required."
    if data.get("match_type", "contains") not in MATCH_TYPES:
        return "Unknown match type."
    if data.get("match_type") == "regex":
        try:
            re.compile(pattern)
        except re.error as exc:
            return f"Invalid regular expression: {exc}"
    if data.get("direction", "any") not in ("any", "expense", "income"):
        return "Direction must be any, expense or income."
    lo, hi = data.get("min_amount"), data.get("max_amount")
    if lo is not None and hi is not None and lo > hi:
        return "Minimum amount is larger than maximum amount."
    return None


def rule_matches(rule, description, amount):
    desc = (description or "").lower()
    pattern = rule["pattern"]
    mt = rule["match_type"]
    if mt == "contains":
        ok = pattern.lower() in desc
    elif mt == "starts_with":
        ok = desc.startswith(pattern.lower())
    elif mt == "exact":
        ok = desc.strip() == pattern.lower().strip()
    else:
        try:
            ok = re.search(pattern, description or "", re.I) is not None
        except re.error:
            ok = False
    if not ok:
        return False
    direction = rule["direction"]
    if direction == "expense" and amount is not None and amount >= 0:
        return False
    if direction == "income" and amount is not None and amount <= 0:
        return False
    absolute = abs(amount or 0)
    if rule["min_amount"] is not None and absolute < rule["min_amount"]:
        return False
    if rule["max_amount"] is not None and absolute > rule["max_amount"]:
        return False
    return True


def load_rules(conn):
    return conn.execute(
        "SELECT * FROM rules WHERE active = 1 ORDER BY priority, id"
    ).fetchall()


def categorize(rules, description, amount):
    """Return (category_id, rule_id) for the first matching rule, else (None, None)."""
    for rule in rules:
        if rule_matches(rule, description, amount):
            return rule["category_id"], rule["id"]
    return None, None


def apply_rules(conn, scope="unlocked"):
    """Re-categorize stored transactions.

    scope='uncategorized' only fills blanks; scope='unlocked' (default) re-runs rules on
    everything except transactions whose category was set by hand.
    Returns the number of transactions whose category changed.
    """
    rules = load_rules(conn)
    where = "category_id IS NULL" if scope == "uncategorized" else "category_locked = 0"
    changed = 0
    for tx in conn.execute(f"SELECT id, description, amount, category_id FROM transactions WHERE {where}").fetchall():
        cat, rule_id = categorize(rules, tx["description"], tx["amount"])
        if cat is None and scope == "uncategorized":
            continue
        if cat != tx["category_id"]:
            changed += 1
        conn.execute("UPDATE transactions SET category_id = ?, rule_id = ? WHERE id = ?", (cat, rule_id, tx["id"]))
    conn.commit()
    return changed

from datetime import date

import pytest

from app.importers import normalize_table, parse_pdf_text
from app.parsing import best_date_format, normalize_description, parse_amount, parse_date
from app.rules import categorize, rule_matches, validate_rule


@pytest.mark.parametrize("raw,cents", [
    ("12.34", 1234), ("-12.34", -1234), ("$1,234.56", 123456), ("(45.00)", -4500), ("45.00-", -4500),
    ("1.234,56", 123456), ("€ 9,99", 999), ("100", 10000), ("45.10 CR", 4510), ("45.10 DR", -4510),
    (12.5, 1250), (0.1 + 0.2, 30), ("", None), ("abc", None), (None, None), ("+7.00", 700),
])
def test_parse_amount(raw, cents):
    assert parse_amount(raw) == cents


def test_parse_date_formats():
    assert parse_date("2026-03-04") == date(2026, 3, 4)
    assert parse_date("Mar 4, 2026") == date(2026, 3, 4)
    assert parse_date("04 Mar 2026") == date(2026, 3, 4)
    assert parse_date("2026-03-04 00:00:00") == date(2026, 3, 4)


def test_day_month_order_is_chosen_per_column():
    us = ["03/04/2026", "12/31/2026", "01/15/2026"]
    uk = ["04/03/2026", "31/12/2026", "15/01/2026"]
    assert best_date_format(us) == "%m/%d/%Y"
    assert best_date_format(uk) == "%d/%m/%Y"


def test_normalize_description_drops_reference_numbers():
    assert normalize_description("POS PURCHASE STARBUCKS #12345 SEATTLE") == normalize_description("Starbucks #99881 Seattle")


def test_table_with_debit_credit_columns():
    rows = [["Posting Date", "Details", "Withdrawals", "Deposits"],
            ["01/02/2026", "Coffee", "4.50", ""],
            ["01/03/2026", "Salary", "", "1,000.00"],
            ["", "Total", "4.50", "1,000.00"]]
    r = normalize_table(rows)
    assert [(x["date"], x["amount"]) for x in r.records] == [("2026-01-02", -450), ("2026-01-03", 100000)]
    assert r.unparsed == []


def test_table_with_type_column():
    rows = [["Date", "Description", "Amount", "Type"], ["2026-01-02", "Shop", "10.00", "Debit"], ["2026-01-03", "Refund", "5.00", "Credit"]]
    assert [x["amount"] for x in normalize_table(rows).records] == [-1000, 500]


def test_headerless_table_is_guessed_with_lower_confidence():
    rows = [["2026-01-02", "Coffee shop", "-4.50"], ["2026-01-03", "Bookstore", "-12.00"], ["2026-01-04", "Payroll", "900.00"]]
    r = normalize_table(rows)
    assert len(r.records) == 3 and all(x["confidence"] <= 0.7 for x in r.records)
    assert any("guessed" in n for n in r.notes)


def test_pdf_text_uses_running_balance_for_sign():
    text = ["Statement period January 2026",
            "Beginning balance 1,000.00",
            "01/05 GROCERY STORE 50.00 950.00",
            "01/06 REFUND FROM SHOP 20.00 970.00",
            "01/07 MYSTERY 10.00 999.00"]
    r = parse_pdf_text(text)
    amounts = [x["amount"] for x in r.records]
    assert amounts[:2] == [-5000, 2000]
    assert r.records[0]["confidence"] >= 0.9
    assert r.records[2]["confidence"] < 0.8 and r.records[2]["issues"]


def test_pdf_text_uses_sections_and_flags_guesses():
    text = ["Deposits and Additions", "01/03/2026 PAYROLL ACME 1,500.00",
            "Withdrawals", "01/04/2026 ELECTRIC CO 80.00"]
    r = parse_pdf_text(text)
    assert [x["amount"] for x in r.records] == [150000, -8000]
    assert all(x["confidence"] >= 0.8 for x in r.records)
    # no balance, no sign, no section: the reader has to guess, so it asks for review
    odd = parse_pdf_text(["01/09/2026 SOMETHING ODD 12.00"]).records[0]
    assert odd["amount"] == -1200
    assert odd["confidence"] < 0.8 and any("Sign" in i for i in odd["issues"])


def test_rules_priority_and_conditions(conn):
    rules = conn.execute("SELECT * FROM rules WHERE active = 1 ORDER BY priority, id").fetchall()
    names = {r["id"]: r["name"] for r in conn.execute("SELECT id, name FROM categories")}
    cat = lambda d, a: names.get(categorize(rules, d, a)[0])  # noqa: E731
    assert cat("UBER EATS 1234", -2000) == "Dining"          # specific rule beats generic "uber"
    assert cat("UBER *TRIP", -2000) == "Transportation"
    assert cat("AMAZON PRIME*2K", -1499) == "Subscriptions"
    assert cat("AMZN Mktp amazon.com", -2000) == "Shopping"
    assert cat("ACME PAYROLL", 100000) == "Salary"
    assert cat("ACME PAYROLL", -100) is None                  # payroll rule is money-in only
    assert cat("BLUE BOTTLE COFFEE", -500) is None           # "fee" rule must not catch "coffee"
    assert cat("Monthly maintenance fee", -500) == "Fees & Charges"
    assert cat("Parent teacher assoc", -500) is None         # "rent" rule uses word boundaries


def test_rule_amount_range():
    rule = {"pattern": "shop", "match_type": "contains", "direction": "any", "min_amount": 1000, "max_amount": 5000}
    assert rule_matches(rule, "Shop", -2000)
    assert not rule_matches(rule, "Shop", -500)
    assert not rule_matches(rule, "Shop", -9000)


def test_validate_rule():
    assert validate_rule({"pattern": "(", "match_type": "regex"})
    assert validate_rule({"pattern": ""})
    assert validate_rule({"pattern": "ok", "match_type": "contains"}) is None

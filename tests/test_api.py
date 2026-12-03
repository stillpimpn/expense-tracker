"""End-to-end API flows against a throwaway database, using the SAMPLE statements in samples/."""
import io
from collections import Counter

from openpyxl import load_workbook


def upload(client, path):
    with open(path, "rb") as f:
        return client.post("/api/imports", data={"file": (io.BytesIO(f.read()), path.name)}, content_type="multipart/form-data")


def test_csv_import_review_and_commit(client, samples_dir):
    r = upload(client, samples_dir / "sample_statement.csv")
    assert r.status_code == 201
    d = r.json
    assert d["stats"]["total"] == 12
    # the Target charge appears twice in the file: flagged, but kept (it could be real)
    assert Counter(x["duplicate_kind"] for x in d["rows"])["in_file"] == 1
    cats = {x["description"]: x["category"] for x in d["rows"]}
    assert cats["SAMPLE UBER EATS ORDER"] == "Dining"
    assert cats["SAMPLE UBER TRIP"] == "Transportation"
    assert cats["SAMPLE CORNER HARDWARE"] is None

    # edit a row during review: fix the category by hand
    hw = next(x for x in d["rows"] if x["description"] == "SAMPLE CORNER HARDWARE")
    shopping = next(c["id"] for c in client.get("/api/meta").json["categories"] if c["name"] == "Shopping")
    d = client.put(f"/api/imports/{d['id']}/rows/{hw['id']}", json={"category_id": shopping}).json
    assert next(x for x in d["rows"] if x["id"] == hw["id"])["category"] == "Shopping"

    c = client.post(f"/api/imports/{d['id']}/commit", json={"account": "Demo checking"}).json
    assert c["imported"] == 12
    tx = client.get("/api/transactions?month=2026-11").json
    assert tx["total"] == 12
    assert tx["sum"] == 260000 * 2 + 112 - (675 + 5832 + 1549 + 2460 + 1820 + 4199 + 7000 + 6347 * 2)
    hw_tx = next(t for t in tx["items"] if t["description"] == "SAMPLE CORNER HARDWARE")
    assert hw_tx["category_locked"] == 1

    # importing the same statement again: every row is an exact duplicate and excluded by default
    again = upload(client, samples_dir / "sample_statement.csv").json
    assert again["stats"]["included"] == 0
    assert all(x["duplicate_kind"] == "exact" for x in again["rows"])
    assert client.delete(f"/api/imports/{again['id']}").json["ok"]


def test_xlsx_credit_card_export_flip_signs(client, samples_dir):
    d = upload(client, samples_dir / "sample_card_export.xlsx").json
    assert any("positive" in n for n in d["notes"])
    assert all(x["amount"] > 0 for x in d["rows"] if "PAYMENT" not in x["description"])
    d = client.post(f"/api/imports/{d['id']}/action", json={"action": "flip_signs"}).json
    netflix = next(x for x in d["rows"] if "NETFLIX" in x["description"])
    assert netflix["amount"] == -1549 and netflix["category"] == "Subscriptions"
    payment = next(x for x in d["rows"] if "PAYMENT" in x["description"])
    assert payment["amount"] == 30000


def test_pdf_import_flags_uncertain_rows(client, samples_dir):
    d = upload(client, samples_dir / "sample_statement.pdf").json
    assert d["file_type"] == "pdf" and d["stats"]["total"] == 12
    low = [x for x in d["rows"] if x["confidence"] < 0.8]
    assert [x["description"] for x in low] == ["SAMPLE CORNER HARDWARE"]
    assert low[0]["needs_review"] and low[0]["raw"]
    assert any("CHECK #1042" in u for u in d["unparsed"])
    # user adds the unreadable cheque by hand, then fixes the flagged row
    d = client.post(f"/api/imports/{d['id']}/rows", json={"date": "2026-11-20", "description": "SAMPLE CHECK #1042", "amount": -120}).json
    assert d["stats"]["total"] == 13
    d = client.put(f"/api/imports/{d['id']}/rows/{low[0]['id']}", json={"amount": -41.99}).json
    assert next(x for x in d["rows"] if x["id"] == low[0]["id"])["confidence"] == 1.0
    assert client.post(f"/api/imports/{d['id']}/commit", json={}).json["imported"] == 13


def test_scanned_pdf_gets_helpful_message(client, tmp_path):
    from reportlab.pdfgen import canvas
    p = tmp_path / "scan.pdf"
    c = canvas.Canvas(str(p)); c.rect(100, 100, 200, 200, fill=1); c.save()
    d = upload(client, p).json
    assert d["stats"]["total"] == 0 and any("scanned" in n for n in d["notes"])


def test_unsupported_file(client):
    r = client.post("/api/imports", data={"file": (io.BytesIO(b"x"), "statement.docx")}, content_type="multipart/form-data")
    assert r.status_code == 400 and "Unsupported" in r.json["error"]


def test_manual_crud_and_rules(client):
    r = client.post("/api/transactions", json={"date": "2026-11-02", "description": "Spotify family", "amount": -16.99})
    assert r.status_code == 201
    tid = r.json["id"]
    tx = client.get("/api/transactions?q=spotify").json["items"][0]
    assert tx["category"] == "Subscriptions" and tx["amount"] == -1699 and tx["category_locked"] == 0

    assert client.put(f"/api/transactions/{tid}", json={"amount": "-17.99", "notes": "price went up"}).json["ok"]
    tx = client.get("/api/transactions?q=spotify").json["items"][0]
    assert tx["amount"] == -1799 and tx["notes"] == "price went up"

    # new rule + apply to existing
    music = client.post("/api/categories", json={"name": "Music", "kind": "expense", "color": "#123456"}).json["id"]
    rid = client.post("/api/rules", json={"pattern": "spotify", "category_id": music, "priority": 1}).json["id"]
    assert client.post("/api/rules/test", json={"description": "SPOTIFY P1234"}).json["category"] == "Music"
    assert client.post("/api/rules/apply", json={}).json["changed"] == 1
    assert client.get("/api/transactions?q=spotify").json["items"][0]["category"] == "Music"
    assert client.post("/api/rules", json={"pattern": "(", "match_type": "regex", "category_id": music}).status_code == 400
    client.delete(f"/api/rules/{rid}")

    assert client.delete(f"/api/transactions/{tid}").json["ok"]
    assert client.get("/api/transactions").json["total"] == 0
    assert client.post("/api/transactions", json={"date": "nope", "description": "x", "amount": 1}).status_code == 400


def test_hand_set_category_survives_reapplying_rules(client):
    tid = client.post("/api/transactions", json={"date": "2026-11-02", "description": "NETFLIX", "amount": -10}).json["id"]
    other = next(c["id"] for c in client.get("/api/meta").json["categories"] if c["name"] == "Entertainment")
    client.put(f"/api/transactions/{tid}", json={"category_id": other})
    client.post("/api/rules/apply", json={})
    assert client.get("/api/transactions").json["items"][0]["category"] == "Entertainment"


def test_budgets_api(client):
    client.post("/api/sample")
    items = client.get("/api/budgets").json["items"]
    groceries = next(b for b in items if b["name"] == "Groceries")
    assert groceries["budget"] == 35000
    client.put(f"/api/budgets/{groceries['category_id']}", json={"amount": 400})
    assert next(b for b in client.get("/api/budgets").json["items"] if b["name"] == "Groceries")["budget"] == 40000
    client.put(f"/api/budgets/{groceries['category_id']}", json={"amount": None})
    assert next(b for b in client.get("/api/budgets").json["items"] if b["name"] == "Groceries")["budget"] is None


def test_duplicates_resolve(client, conn):
    from app.sample_data import load_sample
    load_sample(conn, "2026-11")
    groups = client.get("/api/duplicates").json
    assert len(groups) == 1
    keep, extra = groups[0]["transactions"]
    client.post("/api/duplicates/resolve", json={"delete_ids": [extra["id"]]})
    assert client.get("/api/duplicates").json == []


def test_sample_load_and_remove_leaves_real_data(client):
    client.post("/api/transactions", json={"date": "2026-11-02", "description": "My real coffee", "amount": -4})
    client.post("/api/sample")
    meta = client.get("/api/meta").json
    assert meta["has_sample"] and meta["transaction_count"] > 100
    removed = client.delete("/api/sample").json["removed"]
    assert removed == meta["transaction_count"] - 1
    left = client.get("/api/transactions").json
    assert left["total"] == 1 and left["items"][0]["description"] == "My real coffee"
    assert all(b["budget"] is None for b in client.get("/api/budgets").json["items"])


def test_exports(client, conn):
    from app.sample_data import load_sample
    load_sample(conn, "2026-11")
    csv_r = client.get("/api/export?format=csv&start=2026-11&end=2026-11")
    assert csv_r.status_code == 200 and "attachment" in csv_r.headers["Content-Disposition"]
    lines = csv_r.data.decode("utf-8-sig").strip().splitlines()
    assert lines[0].startswith("Date,Description,Category") and len(lines) - 1 == 20

    x = client.get("/api/export?format=xlsx&start=2026-06&end=2026-11")
    wb = load_workbook(io.BytesIO(x.data))
    assert wb.sheetnames == ["Summary", "Transactions", "Monthly", "Categories", "Budgets", "Recurring"]
    mo = wb["Monthly"]
    assert mo["A2"].value == "2026-06" and mo["B2"].value.startswith("=SUMIFS(")
    assert mo["A7"].value == "2026-11" and mo["A8"].value == "Total"
    assert "SAMPLE" in wb["Summary"]["A13"].value

    p = client.get("/api/export?format=pdf&start=2026-06&end=2026-11")
    assert p.status_code == 200 and p.data[:4] == b"%PDF"
    import pdfplumber
    with pdfplumber.open(io.BytesIO(p.data)) as pdf:
        text = "\n".join(pg.extract_text() or "" for pg in pdf.pages)
    assert "Contains SAMPLE (demo) data" in text
    assert "$31,200.00" in text and "$13,898.50" in text  # income and expenses for the 6 months
    assert client.get("/api/export?format=doc").status_code == 400

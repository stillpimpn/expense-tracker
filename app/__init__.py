"""Expense Tracker: a private, local-only personal finance app.

The server only listens on 127.0.0.1 and never calls out to the internet.
"""
import json
import os
import re
import threading
from datetime import date
from pathlib import Path

from flask import Flask, Response, g, jsonify, request, send_from_directory

from . import analysis, importers, reports, rules, sample_data
from .db import init_db
from .parsing import parse_amount, parse_date

STATIC = Path(__file__).parent / "static"
CURRENCY_SYMBOLS = {"USD": "$", "CAD": "$", "AUD": "$", "EUR": "€", "GBP": "£", "JPY": "¥", "INR": "₹",
                    "CHF": "CHF ", "NZD": "$", "ZAR": "R", "MXN": "$"}
MAX_UPLOAD_MB = 25


class ApiError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.message, self.status = message, status


def create_app(db_path=None):
    db_path = db_path or os.environ.get("EXPENSE_DB") or Path.cwd() / "data" / "expenses.db"
    app = Flask(__name__, static_folder=None)
    app.config["DB_PATH"] = str(db_path)
    app.config["MAX_CONTENT_LENGTH"] = MAX_UPLOAD_MB * 1024 * 1024
    init_db(db_path).close()
    lock = threading.Lock()  # SQLite + a single local user: serialize writes, keep it simple

    def db():
        if "db" not in g:
            from .db import connect
            g.db = connect(app.config["DB_PATH"])
        return g.db

    @app.teardown_appcontext
    def close_db(_exc):
        conn = g.pop("db", None)
        if conn is not None:
            conn.close()

    @app.errorhandler(ApiError)
    def api_error(e):
        return jsonify({"error": e.message}), e.status

    @app.errorhandler(413)
    def too_large(_e):
        return jsonify({"error": f"File is larger than {MAX_UPLOAD_MB} MB."}), 413

    @app.after_request
    def security_headers(resp):
        # The page may only talk to this local server: no third-party scripts, fonts or beacons.
        resp.headers["Content-Security-Policy"] = (
            "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
            "script-src 'self'; connect-src 'self'; font-src 'self'; frame-ancestors 'none'"
        )
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["Referrer-Policy"] = "no-referrer"
        return resp

    def body():
        return request.get_json(silent=True) or {}

    def money_field(data, key, required=False):
        if key not in data or data[key] in (None, ""):
            if required:
                raise ApiError(f"{key} is required.")
            return None
        v = data[key]
        cents = round(v * 100) if isinstance(v, (int, float)) and not isinstance(v, bool) else parse_amount(v)
        if cents is None:
            raise ApiError(f"{key} is not a valid amount.")
        return cents

    def date_field(data, key="date"):
        d = parse_date(data.get(key))
        if not d:
            raise ApiError("Date is required (YYYY-MM-DD).")
        return d.isoformat()

    def month_arg(name, default=None):
        v = request.args.get(name) or default
        if not v or not re.fullmatch(r"\d{4}-\d{2}", v):
            raise ApiError(f"{name} must look like YYYY-MM.")
        return v

    def latest_month():
        months = analysis.available_months(db())
        today = date.today().strftime("%Y-%m")
        if not months:
            return today
        return today if today in months else months[-1]

    def setting(key, default=None):
        r = db().execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        return r["value"] if r else default

    # ------------------------------------------------------------ pages
    @app.get("/")
    def index():
        return send_from_directory(STATIC, "index.html")

    @app.get("/static/<path:name>")
    def static_files(name):
        return send_from_directory(STATIC, name)

    # ------------------------------------------------------------ meta & settings
    @app.get("/api/meta")
    def meta():
        conn = db()
        cats = [dict(r) for r in conn.execute("SELECT * FROM categories ORDER BY kind, name")]
        return jsonify({
            "categories": cats,
            "months": analysis.available_months(conn),
            "default_month": latest_month(),
            "has_sample": conn.execute("SELECT 1 FROM transactions WHERE is_sample = 1 LIMIT 1").fetchone() is not None,
            "transaction_count": conn.execute("SELECT COUNT(*) FROM transactions").fetchone()[0],
            "pending_imports": conn.execute("SELECT COUNT(*) FROM imports WHERE status = 'pending'").fetchone()[0],
            "currency": setting("currency", "USD"),
            "db_path": app.config["DB_PATH"],
        })

    @app.put("/api/settings")
    def update_settings():
        data = body()
        if "currency" in data:
            cur = str(data["currency"]).upper()
            if cur not in CURRENCY_SYMBOLS:
                raise ApiError("Unsupported currency.")
            with lock:
                db().execute("INSERT OR REPLACE INTO settings(key, value) VALUES ('currency', ?)", (cur,))
                db().commit()
        return jsonify({"ok": True})

    # ------------------------------------------------------------ categories
    @app.post("/api/categories")
    def create_category():
        data = body()
        name = (data.get("name") or "").strip()
        if not name:
            raise ApiError("Name is required.")
        kind = data.get("kind", "expense")
        if kind not in ("expense", "income", "transfer"):
            raise ApiError("Kind must be expense, income or transfer.")
        color = data.get("color") or "#8a8a8a"
        if not re.fullmatch(r"#[0-9a-fA-F]{6}", color):
            raise ApiError("Color must look like #a1b2c3.")
        with lock:
            try:
                cur = db().execute("INSERT INTO categories(name, kind, color) VALUES (?, ?, ?)", (name, kind, color))
            except Exception:
                raise ApiError("A category with that name already exists.")
            db().commit()
        return jsonify({"id": cur.lastrowid}), 201

    @app.put("/api/categories/<int:cid>")
    def update_category(cid):
        data = body()
        fields, vals = [], []
        if "name" in data:
            if not str(data["name"]).strip():
                raise ApiError("Name is required.")
            fields.append("name = ?"); vals.append(str(data["name"]).strip())
        if "kind" in data:
            if data["kind"] not in ("expense", "income", "transfer"):
                raise ApiError("Kind must be expense, income or transfer.")
            fields.append("kind = ?"); vals.append(data["kind"])
        if "color" in data:
            if not re.fullmatch(r"#[0-9a-fA-F]{6}", data["color"] or ""):
                raise ApiError("Color must look like #a1b2c3.")
            fields.append("color = ?"); vals.append(data["color"])
        if fields:
            with lock:
                try:
                    db().execute(f"UPDATE categories SET {', '.join(fields)} WHERE id = ?", (*vals, cid))
                except Exception:
                    raise ApiError("A category with that name already exists.")
                db().commit()
        return jsonify({"ok": True})

    @app.delete("/api/categories/<int:cid>")
    def delete_category(cid):
        with lock:
            n = db().execute("SELECT COUNT(*) FROM transactions WHERE category_id = ?", (cid,)).fetchone()[0]
            db().execute("DELETE FROM categories WHERE id = ?", (cid,))
            db().commit()
        return jsonify({"ok": True, "uncategorized": n})

    # ------------------------------------------------------------ rules
    def rule_payload(data):
        payload = {
            "pattern": (data.get("pattern") or "").strip(),
            "match_type": data.get("match_type", "contains"),
            "category_id": data.get("category_id"),
            "priority": int(data.get("priority") or 100),
            "direction": data.get("direction", "any"),
            "min_amount": abs(money_field(data, "min_amount")) if data.get("min_amount") not in (None, "") else None,
            "max_amount": abs(money_field(data, "max_amount")) if data.get("max_amount") not in (None, "") else None,
            "active": 1 if data.get("active", True) else 0,
        }
        err = rules.validate_rule(payload)
        if err:
            raise ApiError(err)
        if not db().execute("SELECT 1 FROM categories WHERE id = ?", (payload["category_id"],)).fetchone():
            raise ApiError("Choose a category for this rule.")
        return payload

    @app.get("/api/rules")
    def list_rules():
        rows = db().execute(
            """SELECT r.*, c.name AS category, c.color,
                      (SELECT COUNT(*) FROM transactions t WHERE t.rule_id = r.id) AS uses
               FROM rules r JOIN categories c ON c.id = r.category_id ORDER BY r.priority, r.id"""
        ).fetchall()
        return jsonify([dict(r) for r in rows])

    @app.post("/api/rules")
    def create_rule():
        p = rule_payload(body())
        with lock:
            cur = db().execute(
                """INSERT INTO rules(pattern, match_type, category_id, priority, direction, min_amount, max_amount, active)
                   VALUES (:pattern, :match_type, :category_id, :priority, :direction, :min_amount, :max_amount, :active)""", p)
            db().commit()
        return jsonify({"id": cur.lastrowid}), 201

    @app.put("/api/rules/<int:rid>")
    def update_rule(rid):
        p = rule_payload(body())
        with lock:
            db().execute(
                """UPDATE rules SET pattern=:pattern, match_type=:match_type, category_id=:category_id, priority=:priority,
                   direction=:direction, min_amount=:min_amount, max_amount=:max_amount, active=:active WHERE id=:id""",
                {**p, "id": rid})
            db().commit()
        return jsonify({"ok": True})

    @app.delete("/api/rules/<int:rid>")
    def delete_rule(rid):
        with lock:
            db().execute("DELETE FROM rules WHERE id = ?", (rid,))
            db().commit()
        return jsonify({"ok": True})

    @app.post("/api/rules/test")
    def test_rule():
        data = body()
        amount = money_field(data, "amount") or -100
        cat, rid = rules.categorize(rules.load_rules(db()), data.get("description", ""), amount)
        name = db().execute("SELECT name FROM categories WHERE id = ?", (cat,)).fetchone() if cat else None
        return jsonify({"category_id": cat, "category": name["name"] if name else None, "rule_id": rid})

    @app.post("/api/rules/apply")
    def apply_rules():
        scope = body().get("scope", "unlocked")
        with lock:
            changed = rules.apply_rules(db(), "uncategorized" if scope == "uncategorized" else "unlocked")
        return jsonify({"changed": changed})

    # ------------------------------------------------------------ transactions
    @app.get("/api/transactions")
    def list_transactions():
        where, vals = [], []
        if request.args.get("month"):
            where.append("substr(t.date, 1, 7) = ?"); vals.append(request.args["month"])
        cat = request.args.get("category")
        if cat == "none":
            where.append("t.category_id IS NULL")
        elif cat:
            where.append("t.category_id = ?"); vals.append(int(cat))
        if request.args.get("q"):
            where.append("(t.description LIKE ? OR t.notes LIKE ?)")
            vals += [f"%{request.args['q']}%"] * 2
        if request.args.get("ids"):
            ids = [int(x) for x in request.args["ids"].split(",") if x.isdigit()]
            where.append(f"t.id IN ({','.join('?' * len(ids)) or 'NULL'})"); vals += ids
        clause = ("WHERE " + " AND ".join(where)) if where else ""
        limit = min(int(request.args.get("limit", 500)), 5000)
        offset = int(request.args.get("offset", 0))
        rows = db().execute(
            f"""SELECT t.*, c.name AS category, c.color, c.kind, r.pattern AS rule_pattern
                FROM transactions t LEFT JOIN categories c ON c.id = t.category_id
                LEFT JOIN rules r ON r.id = t.rule_id
                {clause} ORDER BY t.date DESC, t.id DESC LIMIT ? OFFSET ?""", (*vals, limit, offset)).fetchall()
        total = db().execute(f"SELECT COUNT(*), COALESCE(SUM(amount), 0) FROM transactions t {clause}", vals).fetchone()
        return jsonify({"items": [dict(r) for r in rows], "total": total[0], "sum": total[1]})

    @app.post("/api/transactions")
    def create_transaction():
        data = body()
        d, amount = date_field(data), money_field(data, "amount", required=True)
        desc = (data.get("description") or "").strip()
        if not desc:
            raise ApiError("Description is required.")
        cat = data.get("category_id") or None
        locked = 1 if cat else 0
        rule_id = None
        if not cat:
            cat, rule_id = rules.categorize(rules.load_rules(db()), desc, amount)
        with lock:
            cur = db().execute(
                """INSERT INTO transactions(date, description, amount, category_id, category_locked, rule_id, account, notes, source)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'manual')""",
                (d, desc, amount, cat, locked, rule_id, data.get("account") or None, data.get("notes") or None))
            db().commit()
        return jsonify({"id": cur.lastrowid, "category_id": cat}), 201

    @app.put("/api/transactions/<int:tid>")
    def update_transaction(tid):
        data = body()
        if not db().execute("SELECT 1 FROM transactions WHERE id = ?", (tid,)).fetchone():
            raise ApiError("Transaction not found.", 404)
        fields, vals = [], []
        if "date" in data:
            fields.append("date = ?"); vals.append(date_field(data))
        if "description" in data:
            if not str(data["description"]).strip():
                raise ApiError("Description is required.")
            fields.append("description = ?"); vals.append(str(data["description"]).strip())
        if "amount" in data:
            fields.append("amount = ?"); vals.append(money_field(data, "amount", required=True))
        if "category_id" in data:
            fields += ["category_id = ?", "category_locked = 1", "rule_id = NULL"]; vals.append(data["category_id"] or None)
        for k in ("account", "notes"):
            if k in data:
                fields.append(f"{k} = ?"); vals.append(data[k] or None)
        if fields:
            with lock:
                db().execute(f"UPDATE transactions SET {', '.join(fields)} WHERE id = ?", (*vals, tid))
                db().commit()
        return jsonify({"ok": True})

    @app.delete("/api/transactions/<int:tid>")
    def delete_transaction(tid):
        with lock:
            db().execute("DELETE FROM transactions WHERE id = ?", (tid,))
            db().commit()
        return jsonify({"ok": True})

    # ------------------------------------------------------------ budgets
    @app.get("/api/budgets")
    def list_budgets():
        month = month_arg("month", latest_month())
        progress = {b["category_id"]: b for b in analysis.budget_progress(db(), month)}
        spent = {r["id"]: r["spent"] for r in analysis.category_spending(db(), month, month)}
        cats = db().execute("SELECT id, name, color FROM categories WHERE kind = 'expense' ORDER BY name").fetchall()
        out = []
        for c in cats:
            p = progress.get(c["id"])
            out.append(p or {"category_id": c["id"], "name": c["name"], "color": c["color"], "budget": None,
                             "spent": spent.get(c["id"], 0), "remaining": None, "percent": None, "status": "none"})
        return jsonify({"month": month, "items": out})

    @app.put("/api/budgets/<int:cid>")
    def set_budget(cid):
        amount = money_field(body(), "amount")
        with lock:
            if not amount:
                db().execute("DELETE FROM budgets WHERE category_id = ?", (cid,))
            else:
                db().execute("INSERT OR REPLACE INTO budgets(category_id, amount) VALUES (?, ?)", (cid, abs(amount)))
            db().commit()
        return jsonify({"ok": True})

    # ------------------------------------------------------------ analysis
    @app.get("/api/dashboard")
    def get_dashboard():
        return jsonify(analysis.dashboard(db(), month_arg("month", latest_month())))

    @app.get("/api/compare")
    def compare():
        b = month_arg("b", latest_month())
        a = month_arg("a", analysis.shift_month(b, -1))
        return jsonify(analysis.compare_months(db(), a, b))

    @app.get("/api/recurring")
    def recurring():
        return jsonify(analysis.find_recurring(db()))

    @app.get("/api/duplicates")
    def duplicates():
        return jsonify(analysis.find_duplicates(db()))

    @app.post("/api/duplicates/resolve")
    def resolve_duplicates():
        data = body()
        with lock:
            for tid in data.get("delete_ids", []):
                db().execute("DELETE FROM transactions WHERE id = ?", (int(tid),))
            for tid in data.get("ok_ids", []):
                db().execute("UPDATE transactions SET dup_ok = 1 WHERE id = ?", (int(tid),))
            db().commit()
        return jsonify({"ok": True})

    # ------------------------------------------------------------ sample data
    @app.post("/api/sample")
    def load_sample():
        with lock:
            # six complete months ending last month, so no sample row is dated in the future
            sample_data.load_sample(db(), analysis.shift_month(date.today().strftime("%Y-%m"), -1))
        return jsonify({"ok": True})

    @app.delete("/api/sample")
    def remove_sample():
        with lock:
            n = sample_data.remove_sample(db())
        return jsonify({"removed": n})

    # ------------------------------------------------------------ imports
    def stage_row(conn, import_id, rec, rule_list):
        cat, rule_id = rules.categorize(rule_list, rec["description"], rec["amount"])
        kind, dup_id = analysis.match_existing(conn, rec["date"], rec["amount"], rec["description"])
        issues = list(rec.get("issues", []))
        include = 1
        if kind == "exact":
            include = 0
            issues.append("Already in your transactions (same date, amount and description).")
        elif kind == "possible":
            issues.append("Similar transaction already recorded within 3 days.")
        conn.execute(
            """INSERT INTO staged_transactions(import_id, row_no, date, description, amount, category_id, rule_id,
                   confidence, issues, include, duplicate_of, duplicate_kind, raw)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (import_id, rec.get("row_no"), rec["date"], rec["description"], rec["amount"], cat, rule_id,
             rec.get("confidence", 1.0), json.dumps(issues), include, dup_id, kind, rec.get("raw")))

    def mark_in_file_duplicates(conn, import_id):
        seen = {}
        for r in conn.execute("SELECT * FROM staged_transactions WHERE import_id = ? ORDER BY id", (import_id,)).fetchall():
            key = (r["date"], r["amount"], analysis.normalize_description(r["description"]))
            if key in seen and not r["duplicate_kind"]:
                issues = json.loads(r["issues"] or "[]") + ["Appears twice in this file. Keep it only if you really paid twice."]
                conn.execute("UPDATE staged_transactions SET duplicate_kind = 'in_file', issues = ? WHERE id = ?",
                             (json.dumps(issues), r["id"]))
            seen.setdefault(key, r["id"])

    @app.post("/api/imports")
    def upload():
        f = request.files.get("file")
        if not f or not f.filename:
            raise ApiError("Choose a file to import.")
        data = f.read()
        try:
            file_type, result = importers.parse_file(f.filename, data)
        except ValueError as e:
            raise ApiError(str(e))
        except Exception as e:  # corrupt or password-protected file
            raise ApiError(f"Could not read this file: {e}")
        conn = db()
        with lock:
            cur = conn.execute(
                "INSERT INTO imports(filename, file_type, method, notes, unparsed) VALUES (?, ?, ?, ?, ?)",
                (f.filename, file_type, result.method, json.dumps(result.notes), json.dumps(result.unparsed[:500])))
            import_id = cur.lastrowid
            rule_list = rules.load_rules(conn)
            for rec in result.records:
                stage_row(conn, import_id, rec, rule_list)
            mark_in_file_duplicates(conn, import_id)
            conn.commit()
        return jsonify(import_detail(import_id)), 201

    def import_detail(import_id):
        conn = db()
        imp = conn.execute("SELECT * FROM imports WHERE id = ?", (import_id,)).fetchone()
        if not imp:
            raise ApiError("Import not found.", 404)
        rows = conn.execute(
            """SELECT s.*, c.name AS category, e.date AS dup_date, e.description AS dup_description, e.amount AS dup_amount
               FROM staged_transactions s LEFT JOIN categories c ON c.id = s.category_id
               LEFT JOIN transactions e ON e.id = s.duplicate_of
               WHERE s.import_id = ? ORDER BY s.date, s.id""", (import_id,)).fetchall()
        items = []
        for r in rows:
            d = dict(r)
            d["issues"] = json.loads(d["issues"] or "[]")
            d["needs_review"] = d["confidence"] < importers.REVIEW_THRESHOLD or bool(d["duplicate_kind"])
            items.append(d)
        return {
            **dict(imp), "notes": json.loads(imp["notes"] or "[]"), "unparsed": json.loads(imp["unparsed"] or "[]"),
            "rows": items,
            "stats": {
                "total": len(items), "included": sum(1 for i in items if i["include"]),
                "needs_review": sum(1 for i in items if i["needs_review"]),
                "low_confidence": sum(1 for i in items if i["confidence"] < importers.REVIEW_THRESHOLD),
                "duplicates": sum(1 for i in items if i["duplicate_kind"]),
            },
        }

    @app.get("/api/imports")
    def list_imports():
        rows = db().execute(
            """SELECT i.*, (SELECT COUNT(*) FROM staged_transactions s WHERE s.import_id = i.id) AS staged,
                      (SELECT COUNT(*) FROM transactions t WHERE t.import_id = i.id) AS committed
               FROM imports i WHERE i.status != 'discarded' ORDER BY i.id DESC LIMIT 50""").fetchall()
        return jsonify([dict(r) for r in rows])

    @app.get("/api/imports/<int:iid>")
    def get_import(iid):
        return jsonify(import_detail(iid))

    def pending(iid):
        imp = db().execute("SELECT status FROM imports WHERE id = ?", (iid,)).fetchone()
        if not imp:
            raise ApiError("Import not found.", 404)
        if imp["status"] != "pending":
            raise ApiError("This import is already finished.")

    @app.put("/api/imports/<int:iid>/rows/<int:rid>")
    def update_staged(iid, rid):
        pending(iid)
        data = body()
        fields, vals = [], []
        if "date" in data:
            fields.append("date = ?"); vals.append(date_field(data))
        if "description" in data:
            fields.append("description = ?"); vals.append(str(data["description"]).strip())
        if "amount" in data:
            fields.append("amount = ?"); vals.append(money_field(data, "amount", required=True))
        if "category_id" in data:
            fields += ["category_id = ?", "category_locked = 1"]; vals.append(data["category_id"] or None)
        if "include" in data:
            fields.append("include = ?"); vals.append(1 if data["include"] else 0)
        if any(k in data for k in ("date", "description", "amount")):
            fields.append("confidence = 1.0")  # a human checked it
        if fields:
            with lock:
                db().execute(f"UPDATE staged_transactions SET {', '.join(fields)} WHERE id = ? AND import_id = ?", (*vals, rid, iid))
                db().commit()
        return jsonify(import_detail(iid))

    @app.post("/api/imports/<int:iid>/rows")
    def add_staged(iid):
        pending(iid)
        data = body()
        rec = {"date": date_field(data), "description": (data.get("description") or "").strip() or "(no description)",
               "amount": money_field(data, "amount", required=True), "confidence": 1.0,
               "issues": ["Added by hand during review."], "raw": data.get("raw")}
        with lock:
            stage_row(db(), iid, rec, rules.load_rules(db()))
            db().commit()
        return jsonify(import_detail(iid)), 201

    @app.post("/api/imports/<int:iid>/action")
    def import_action(iid):
        pending(iid)
        action = body().get("action")
        conn = db()
        with lock:
            if action == "flip_signs":
                conn.execute("UPDATE staged_transactions SET amount = -amount WHERE import_id = ?", (iid,))
                rule_list = rules.load_rules(conn)
                for r in conn.execute("SELECT * FROM staged_transactions WHERE import_id = ? AND category_locked = 0", (iid,)).fetchall():
                    cat, rule_id = rules.categorize(rule_list, r["description"], r["amount"])
                    conn.execute("UPDATE staged_transactions SET category_id = ?, rule_id = ? WHERE id = ?", (cat, rule_id, r["id"]))
            elif action == "reapply_rules":
                rule_list = rules.load_rules(conn)
                for r in conn.execute("SELECT * FROM staged_transactions WHERE import_id = ? AND category_locked = 0", (iid,)).fetchall():
                    cat, rule_id = rules.categorize(rule_list, r["description"], r["amount"])
                    conn.execute("UPDATE staged_transactions SET category_id = ?, rule_id = ? WHERE id = ?", (cat, rule_id, r["id"]))
            elif action == "exclude_duplicates":
                conn.execute("UPDATE staged_transactions SET include = 0 WHERE import_id = ? AND duplicate_kind IS NOT NULL", (iid,))
            elif action == "include_all":
                conn.execute("UPDATE staged_transactions SET include = 1 WHERE import_id = ?", (iid,))
            elif action == "mark_reviewed":
                conn.execute("UPDATE staged_transactions SET confidence = 1.0 WHERE import_id = ? AND include = 1", (iid,))
            else:
                raise ApiError("Unknown action.")
            conn.commit()
        return jsonify(import_detail(iid))

    @app.post("/api/imports/<int:iid>/commit")
    def commit_import(iid):
        pending(iid)
        conn = db()
        imp = conn.execute("SELECT * FROM imports WHERE id = ?", (iid,)).fetchone()
        account = (body().get("account") or "").strip() or None
        with lock:
            rows = conn.execute("SELECT * FROM staged_transactions WHERE import_id = ? AND include = 1", (iid,)).fetchall()
            for r in rows:
                conn.execute(
                    """INSERT INTO transactions(date, description, amount, category_id, category_locked, rule_id, account, source, import_id)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (r["date"], r["description"], r["amount"], r["category_id"], r["category_locked"], r["rule_id"],
                     account, imp["file_type"], iid))
            conn.execute("UPDATE imports SET status = 'committed' WHERE id = ?", (iid,))
            conn.execute("DELETE FROM staged_transactions WHERE import_id = ?", (iid,))
            conn.commit()
        return jsonify({"imported": len(rows)})

    @app.delete("/api/imports/<int:iid>")
    def discard_import(iid):
        pending(iid)
        with lock:
            db().execute("UPDATE imports SET status = 'discarded' WHERE id = ?", (iid,))
            db().execute("DELETE FROM staged_transactions WHERE import_id = ?", (iid,))
            db().commit()
        return jsonify({"ok": True})

    # ------------------------------------------------------------ exports
    @app.get("/api/export")
    def export():
        fmt = request.args.get("format", "pdf")
        end = month_arg("end", latest_month())
        start = month_arg("start", analysis.shift_month(end, -5))
        if start > end:
            start, end = end, start
        symbol = CURRENCY_SYMBOLS.get(setting("currency", "USD"), "$")
        name = f"finance-report_{start}_to_{end}"
        if fmt == "csv":
            return Response(reports.export_csv(db(), start, end), mimetype="text/csv",
                            headers={"Content-Disposition": f'attachment; filename="{name}.csv"'})
        if fmt == "xlsx":
            return Response(reports.export_xlsx(db(), start, end, symbol),
                            mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                            headers={"Content-Disposition": f'attachment; filename="{name}.xlsx"'})
        if fmt == "pdf":
            return Response(reports.export_pdf(db(), start, end, symbol), mimetype="application/pdf",
                            headers={"Content-Disposition": f'attachment; filename="{name}.pdf"'})
        raise ApiError("Format must be pdf, csv or xlsx.")

    return app

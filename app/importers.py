"""Read bank statements (CSV, Excel, PDF) into candidate transactions.

Nothing here touches the database or the network. Each candidate carries a
confidence score (0-1) and a list of issues so the review screen can point the
user at rows that need a second look, especially rows read from PDF text.
"""
import csv
import io
import re
from collections import Counter
from dataclasses import dataclass, field

from .parsing import best_date_format, parse_amount, parse_date

REVIEW_THRESHOLD = 0.8  # rows below this are flagged "needs review"


@dataclass
class ParseResult:
    records: list = field(default_factory=list)   # dicts: date, description, amount, confidence, issues, raw
    notes: list = field(default_factory=list)     # file-level warnings
    unparsed: list = field(default_factory=list)  # source lines/rows we could not read
    method: str = ""


# ---------------------------------------------------------------- tables (CSV/XLSX/PDF tables)

HEADER_SYNONYMS = {
    "date": ["date", "transaction date", "trans date", "posted date", "posting date", "post date",
             "value date", "booking date", "txn date"],
    "description": ["description", "payee", "merchant", "details", "memo", "narrative", "name",
                    "transaction", "particulars", "transaction description", "reference"],
    "amount": ["amount", "transaction amount", "amount usd", "value", "net amount", "sum"],
    "debit": ["debit", "debits", "withdrawal", "withdrawals", "money out", "paid out",
              "debit amount", "charges", "charge", "outflow", "spent"],
    "credit": ["credit", "credits", "deposit", "deposits", "money in", "paid in", "credit amount",
               "payments", "inflow", "received"],
    "balance": ["balance", "running balance", "available balance"],
    "type": ["type", "transaction type", "dr cr", "debit credit", "cr dr"],
}


def _norm_header(h):
    return re.sub(r"[^a-z ]", " ", str(h or "").lower()).strip()


def _norm_header_compact(h):
    return re.sub(r"\s+", " ", _norm_header(h))


def map_header(row):
    """Return {field: column_index} if this row looks like a header, else None."""
    cells = [_norm_header_compact(c) for c in row]
    mapping = {}
    for fld, names in HEADER_SYNONYMS.items():
        for i, c in enumerate(cells):
            if i in mapping.values():
                continue
            if c in names:
                mapping[fld] = i
                break
        if fld not in mapping:
            for i, c in enumerate(cells):
                if i in mapping.values() or not c:
                    continue
                if any(c.startswith(n) for n in names):
                    mapping[fld] = i
                    break
    if "date" in mapping and ("amount" in mapping or "debit" in mapping or "credit" in mapping):
        return mapping
    return None


def _cell(row, idx):
    if idx is None or idx >= len(row):
        return None
    v = row[idx]
    return v.strip() if isinstance(v, str) else v


def _guess_columns(rows):
    """Headerless file: find the date column, the amount column and the longest text column."""
    sample = [r for r in rows[:50] if r and any(c not in (None, "") for c in r)]
    if not sample:
        return None
    width = max(len(r) for r in sample)
    best_date, best_amount, best_text = None, None, None
    date_scores, amount_scores, text_len = {}, {}, {}
    for i in range(width):
        col = [_cell(r, i) for r in sample]
        date_scores[i] = sum(1 for v in col if parse_date(v))
        amount_scores[i] = sum(1 for v in col if parse_amount(v) is not None and not parse_date(v))
        text_len[i] = sum(len(str(v)) for v in col if v not in (None, "") and parse_amount(v) is None)
    best_date = max(date_scores, key=date_scores.get)
    if date_scores[best_date] < len(sample) * 0.6:
        return None
    candidates = {i: s for i, s in amount_scores.items() if i != best_date}
    if not candidates:
        return None
    best_amount = max(candidates, key=candidates.get)
    if candidates[best_amount] < len(sample) * 0.6:
        return None
    texts = {i: s for i, s in text_len.items() if i not in (best_date, best_amount)}
    best_text = max(texts, key=texts.get) if texts else None
    return {"date": best_date, "amount": best_amount, "description": best_text}


def normalize_table(rows, base_confidence=1.0, source_label="row"):
    """Convert a list of rows (lists of cell values) into transaction records."""
    result = ParseResult()
    rows = [list(r) for r in rows if r is not None]
    header_idx, mapping = None, None
    for i, row in enumerate(rows[:25]):
        m = map_header(row)
        if m:
            header_idx, mapping = i, m
            break
    confidence = base_confidence
    if mapping is None:
        mapping = _guess_columns(rows)
        if mapping is None:
            result.notes.append("Could not find date and amount columns.")
            return result
        header_idx = -1
        confidence = min(confidence, 0.7)
        result.notes.append("No header row found; columns were guessed. Please check the review screen.")
        result.method = "guessed-columns"
    else:
        result.method = "header"

    data_rows = rows[header_idx + 1:]
    date_fmt = best_date_format([_cell(r, mapping["date"]) for r in data_rows])

    for n, row in enumerate(data_rows, start=header_idx + 2):
        if not row or all(c in (None, "") for c in row):
            continue
        raw = " | ".join("" if c is None else str(c) for c in row)
        d = parse_date(_cell(row, mapping["date"]), date_fmt) or parse_date(_cell(row, mapping["date"]))
        amount = None
        issues = []
        if "amount" in mapping:
            amount = parse_amount(_cell(row, mapping["amount"]))
            t = str(_cell(row, mapping.get("type")) or "").strip().lower()
            if amount is not None and t:
                if t in ("debit", "dr", "withdrawal", "d") and amount > 0:
                    amount = -amount
                elif t in ("credit", "cr", "deposit", "c") and amount < 0:
                    amount = -amount
        else:
            debit = parse_amount(_cell(row, mapping.get("debit")))
            credit = parse_amount(_cell(row, mapping.get("credit")))
            if debit not in (None, 0) and credit not in (None, 0):
                issues.append("Row has both a debit and a credit; using the difference.")
            if debit is not None or credit is not None:
                amount = abs(credit or 0) - abs(debit or 0)
        desc_idx = mapping.get("description")
        desc = str(_cell(row, desc_idx) or "").strip() if desc_idx is not None else ""
        if d is None or amount is None:
            # ignore obvious summary lines silently, keep the rest for the user to see
            if desc.lower().startswith(("total", "opening balance", "closing balance")) or not raw.strip(" |"):
                continue
            reason = "no date" if d is None else "no amount"
            result.unparsed.append(f"{source_label} {n}: {raw}  ({reason})")
            continue
        if not desc:
            issues.append("Missing description.")
        if amount == 0:
            issues.append("Amount is zero.")
        conf = confidence - (0.15 if issues else 0)
        result.records.append({
            "date": d.isoformat(), "description": desc or "(no description)", "amount": amount,
            "confidence": round(conf, 2), "issues": issues, "raw": raw, "row_no": n,
        })

    if result.records and "amount" in mapping and "type" not in mapping:
        positive = sum(1 for r in result.records if r["amount"] > 0)
        if positive / len(result.records) > 0.7 and len(result.records) >= 3:
            result.notes.append(
                "Most amounts are positive. If this is a credit-card export where purchases are "
                "positive, use “Flip all signs” on the review screen."
            )
    return result


# ---------------------------------------------------------------- CSV

def parse_csv(data: bytes):
    text = None
    for enc in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            text = data.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    try:
        dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t|")
        delimiter = dialect.delimiter
    except csv.Error:
        delimiter = ","
    rows = list(csv.reader(io.StringIO(text), delimiter=delimiter))
    result = normalize_table(rows, 1.0, "Line")
    result.method = f"csv-{result.method}"
    return result


# ---------------------------------------------------------------- Excel

def parse_xlsx(data: bytes):
    from openpyxl import load_workbook

    wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    best = ParseResult(notes=["No sheet with transactions was found."])
    for ws in wb.worksheets:
        rows = [list(r) for r in ws.iter_rows(values_only=True)]
        res = normalize_table(rows, 1.0, f"{ws.title} row")
        if len(res.records) > len(best.records):
            best = res
            best.method = f"xlsx-{res.method} (sheet “{ws.title}”)"
    wb.close()
    return best


def parse_xls(data: bytes):
    return ParseResult(notes=["Old .xls files are not supported. Open it in Excel/LibreOffice and save as .xlsx or .csv."])


# ---------------------------------------------------------------- PDF

_DATE_TOKEN = (
    r"(?:\d{4}-\d{2}-\d{2}|\d{1,2}/\d{1,2}(?:/\d{2,4})?|\d{1,2}-\d{1,2}-\d{2,4}|\d{1,2}\.\d{1,2}\.\d{2,4}"
    r"|[A-Z][a-z]{2}\.? \d{1,2}(?:,? \d{4})?|\d{1,2} [A-Z][a-z]{2}(?: \d{4})?)"
)
_AMOUNT_TOKEN = r"(?:\(?-?[$€£]?\s?-?\d{1,3}(?:,\d{3})*\.\d{2}\)?(?:\s?(?:CR|DR|-))?)"
_LINE = re.compile(
    rf"^\s*(?P<date>{_DATE_TOKEN})\s+(?:(?P<date2>{_DATE_TOKEN})\s+)?(?P<desc>.*?)\s+"
    rf"(?P<a1>{_AMOUNT_TOKEN})(?:\s+(?P<a2>{_AMOUNT_TOKEN}))?\s*$"
)
_DATE_START = re.compile(rf"^\s*{_DATE_TOKEN}\b")
_BALANCE_WORDS = re.compile(r"(beginning|opening|previous|starting|ending|closing|new|daily)\s+balance|balance\s+(forward|brought)", re.I)
_INCOME_WORDS = re.compile(
    r"deposit|payroll|direct dep|salary|refund|interest paid|interest earned|credit\b|transfer from|"
    r"payment received|payment - thank|thank you|reversal|cashback|cash back", re.I)
_SECTION_IN = re.compile(r"^(deposits|credits|deposits and (other )?(additions|credits)|payments and( other)? credits|money in)\b", re.I)
_SECTION_OUT = re.compile(r"^(withdrawals|debits|checks paid|electronic withdrawals|card purchases|purchases|"
                          r"withdrawals and (other )?(subtractions|debits)|fees|money out|atm & debit card)", re.I)


def _statement_year(text):
    years = re.findall(r"\b(20\d{2})\b", text)
    if not years:
        return None
    return int(Counter(years).most_common(1)[0][0])


def _parse_pdf_date(token, year):
    token = token.strip().rstrip(".")
    d = parse_date(token)
    if d:
        return d, False
    if year:
        for candidate in (f"{token}/{year}", f"{token} {year}", f"{token}, {year}"):
            for fmt in ("%m/%d/%Y", "%b %d %Y", "%b %d, %Y", "%d %b %Y"):
                d = parse_date(candidate, fmt)
                if d:
                    return d, True
    return None, False


def parse_pdf_text(pages_text):
    """Line-by-line extraction from statement text. Signs are inferred from (in order of trust):
    running balance changes, explicit signs, section headings, and description keywords."""
    result = ParseResult(method="pdf-text-lines")
    full = "\n".join(pages_text)
    year = _statement_year(full)
    prev_balance = None
    section = None
    years_assumed = set()
    for page_no, text in enumerate(pages_text, start=1):
        for line in (text or "").splitlines():
            stripped = line.strip()
            if not stripped:
                continue
            if _SECTION_IN.match(stripped) and not _DATE_START.match(stripped):
                section = "in"
                continue
            if _SECTION_OUT.match(stripped) and not _DATE_START.match(stripped):
                section = "out"
                continue
            if _BALANCE_WORDS.search(stripped):
                amounts = re.findall(_AMOUNT_TOKEN, stripped)
                if amounts:
                    bal = parse_amount(amounts[-1])
                    if bal is not None:
                        prev_balance = bal
                continue
            m = _LINE.match(stripped)
            if not m:
                if _DATE_START.match(stripped):
                    result.unparsed.append(f"Page {page_no}: {stripped}")
                continue
            d, inferred_year = _parse_pdf_date(m.group("date"), year)
            if d is None:
                result.unparsed.append(f"Page {page_no}: {stripped}  (date not understood)")
                continue
            desc = re.sub(r"\s+", " ", m.group("desc")).strip()
            a1, a2 = m.group("a1"), m.group("a2")
            amount = parse_amount(a1)
            issues = []
            explicit_sign = bool(re.search(r"^\(|-|CR$|DR$", a1.strip()))
            if a2:
                balance = parse_amount(a2)
                if prev_balance is not None and balance is not None:
                    delta = balance - prev_balance
                    if abs(delta) == abs(amount):
                        amount = delta
                        conf = 0.95
                    else:
                        conf = 0.55
                        issues.append("Running balance does not match this amount; check the sign and value.")
                        if not explicit_sign:
                            amount = abs(amount) if _INCOME_WORDS.search(desc) else -abs(amount)
                else:
                    conf = 0.7
                    if not explicit_sign:
                        amount, guessed = _sign_from_context(amount, desc, section)
                        issues.append(guessed)
                prev_balance = balance
            elif explicit_sign:
                conf = 0.85
            elif section:
                amount = abs(amount) if section == "in" else -abs(amount)
                conf = 0.85
            else:
                amount, guessed = _sign_from_context(amount, desc, None)
                conf = 0.6
                issues.append(guessed)
            if inferred_year:
                conf -= 0.05
                years_assumed.add(d.year)
            if len(desc) < 3:
                conf -= 0.2
                issues.append("Description looks incomplete.")
            result.records.append({
                "date": d.isoformat(), "description": desc or "(no description)", "amount": amount,
                "confidence": round(max(conf, 0.1), 2), "issues": issues,
                "raw": f"p{page_no}: {stripped}", "row_no": None,
            })
    if years_assumed:
        result.notes.append(
            f"Transaction lines have no year; assumed {', '.join(map(str, sorted(years_assumed)))} from the statement text.")
    return result


def _sign_from_context(amount, desc, section):
    if section == "in":
        return abs(amount), "Sign taken from the statement section (money in)."
    if section == "out":
        return -abs(amount), "Sign taken from the statement section (money out)."
    if _INCOME_WORDS.search(desc):
        return abs(amount), "Sign guessed from the description (looks like money in)."
    return -abs(amount), "Sign guessed: assumed to be money out."


def parse_pdf(data: bytes):
    import pdfplumber

    pages_text, table_rows = [], []
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        for page in pdf.pages:
            pages_text.append(page.extract_text() or "")
            for table in page.extract_tables() or []:
                table_rows.extend(table)

    if not any(t.strip() for t in pages_text):
        return ParseResult(
            method="pdf-no-text",
            notes=["This PDF has no readable text (it is probably a scanned image). "
                   "Download a CSV/Excel export from your bank, or add the transactions by hand."],
        )

    from_text = parse_pdf_text(pages_text)
    from_tables = normalize_table(table_rows, 0.85, "Table row") if table_rows else ParseResult()
    if from_tables.records:
        from_tables.method = "pdf-tables"
    best = from_tables if len(from_tables.records) >= len(from_text.records) and from_tables.records else from_text
    best.notes.insert(0, "PDF extraction is never perfect. Rows with low confidence are highlighted; please check them.")
    if not best.records:
        best.notes.append("No transaction lines were recognised. The lines starting with a date are listed below.")
    return best


def parse_file(filename, data):
    name = filename.lower()
    if name.endswith(".csv") or name.endswith(".txt"):
        return "csv", parse_csv(data)
    if name.endswith((".xlsx", ".xlsm")):
        return "xlsx", parse_xlsx(data)
    if name.endswith(".xls"):
        return "xls", parse_xls(data)
    if name.endswith(".pdf"):
        return "pdf", parse_pdf(data)
    raise ValueError("Unsupported file type. Use .csv, .xlsx or .pdf")

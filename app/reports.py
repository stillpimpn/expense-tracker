"""Export reports as CSV, Excel (with live formulas) or PDF. Files are generated in memory
and handed straight to the browser; nothing is sent anywhere else."""
import csv
import io
from datetime import datetime

from . import analysis
from .parsing import month_range

TYPE_SQL = """
    CASE WHEN c.kind = 'transfer' THEN 'Transfer'
         WHEN c.kind = 'income' THEN 'Income'
         WHEN c.kind = 'expense' THEN 'Expense'
         WHEN t.amount > 0 THEN 'Income' ELSE 'Expense' END
"""


def _transactions(conn, start, end):
    return conn.execute(
        f"""SELECT t.date, t.description, COALESCE(c.name, 'Uncategorized') AS category, {TYPE_SQL} AS type,
                   t.amount, COALESCE(t.account, '') AS account, t.source, COALESCE(t.notes, '') AS notes, t.is_sample
            FROM transactions t LEFT JOIN categories c ON c.id = t.category_id
            WHERE substr(t.date, 1, 7) BETWEEN ? AND ?
            ORDER BY t.date, t.id""",
        (start, end),
    ).fetchall()


def _has_sample(rows):
    return any(r["is_sample"] for r in rows)


def export_csv(conn, start, end):
    rows = _transactions(conn, start, end)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["Date", "Description", "Category", "Type", "Amount", "Account", "Source", "Notes", "Sample data"])
    for r in rows:
        w.writerow([r["date"], r["description"], r["category"], r["type"], f"{r['amount'] / 100:.2f}",
                    r["account"], r["source"], r["notes"], "yes" if r["is_sample"] else ""])
    return buf.getvalue().encode("utf-8-sig")


# ---------------------------------------------------------------- Excel

def export_xlsx(conn, start, end, currency_symbol="$"):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter

    rows = _transactions(conn, start, end)
    months = month_range(start, end)

    FONT = "Arial"
    money = f'"{currency_symbol}"#,##0.00;("{currency_symbol}"#,##0.00);"-"'
    pct = '0.0%;(0.0%);"-"'
    head_font = Font(name=FONT, bold=True, color="FFFFFF")
    head_fill = PatternFill("solid", fgColor="1F3B2D")
    base = Font(name=FONT)
    bold = Font(name=FONT, bold=True)
    blue = Font(name=FONT, color="0000FF")
    thin = Border(top=Side(style="thin"))

    wb = Workbook()

    def header(ws, cols, widths):
        ws.append(cols)
        for i, w in enumerate(widths, start=1):
            c = ws.cell(row=ws.max_row, column=i)
            c.font, c.fill = head_font, head_fill
            c.alignment = Alignment(vertical="center")
            ws.column_dimensions[get_column_letter(i)].width = w
        ws.freeze_panes = "A2"

    # Transactions (the data every other sheet's formulas read from)
    tx = wb.active
    tx.title = "Transactions"
    header(tx, ["Date", "Month", "Description", "Category", "Type", "Amount", "Account", "Source", "Sample data"],
           [12, 10, 44, 18, 11, 14, 22, 10, 12])
    for r in rows:
        tx.append([datetime.strptime(r["date"], "%Y-%m-%d"), r["date"][:7], r["description"], r["category"], r["type"],
                   r["amount"] / 100, r["account"], r["source"], "yes" if r["is_sample"] else ""])
    last_tx = max(tx.max_row, 2)
    for row in tx.iter_rows(min_row=2, max_row=tx.max_row):
        for c in row:
            c.font = base
        row[0].number_format = "yyyy-mm-dd"
        row[5].number_format = money
    rng = lambda col: f"Transactions!${col}$2:${col}${last_tx}"  # noqa: E731
    AMT, MON, CAT, TYP = rng("F"), rng("B"), rng("D"), rng("E")

    # Monthly
    mo = wb.create_sheet("Monthly")
    header(mo, ["Month", "Income", "Expenses", "Net savings", "Savings rate"], [12, 16, 16, 16, 14])
    for i, m in enumerate(months, start=2):
        mo.append([m,
                   f'=SUMIFS({AMT},{MON},A{i},{TYP},"Income")',
                   f'=-SUMIFS({AMT},{MON},A{i},{TYP},"Expense")',
                   f"=B{i}-C{i}",
                   f"=IF(B{i}>0,D{i}/B{i},0)"])
    end_row = mo.max_row
    mo.append(["Total", f"=SUM(B2:B{end_row})", f"=SUM(C2:C{end_row})", f"=B{end_row + 1}-C{end_row + 1}",
               f"=IF(B{end_row + 1}>0,D{end_row + 1}/B{end_row + 1},0)"])
    for row in mo.iter_rows(min_row=2, max_row=mo.max_row):
        for c in row:
            c.font = base
        for c in row[1:4]:
            c.number_format = money
        row[4].number_format = pct
    for c in mo[mo.max_row]:
        c.font, c.border = bold, thin

    # Categories
    spending = analysis.category_spending(conn, start, end)
    ca = wb.create_sheet("Categories")
    header(ca, ["Category", "Spent", "Share of spending", "Avg per month"], [22, 16, 18, 16])
    n_months_cell = len(months)
    for i, s in enumerate(spending, start=2):
        ca.append([s["name"], f'=-SUMIFS({AMT},{CAT},A{i},{TYP},"Expense")', None, None])
    last_ca = ca.max_row
    total_row = last_ca + 1
    for i in range(2, last_ca + 1):
        ca[f"C{i}"] = f"=IF($B${total_row}>0,B{i}/$B${total_row},0)"
        ca[f"D{i}"] = f"=B{i}/{n_months_cell}"
    ca.append(["Total", f"=SUM(B2:B{last_ca})", f"=SUM(C2:C{last_ca})", f"=B{total_row}/{n_months_cell}"])
    for row in ca.iter_rows(min_row=2, max_row=ca.max_row):
        for c in row:
            c.font = base
        row[1].number_format = money
        row[2].number_format = pct
        row[3].number_format = money
    for c in ca[ca.max_row]:
        c.font, c.border = bold, thin
    ca[f"A{total_row + 2}"] = f"Avg per month divides by the {n_months_cell} month(s) in the report period."
    ca[f"A{total_row + 2}"].font = Font(name=FONT, italic=True, color="666666")

    # Budgets
    bu = wb.create_sheet("Budgets")
    header(bu, ["Category", "Monthly budget", "Months", "Budget for period", "Spent", "Remaining", "Used"],
           [22, 16, 10, 18, 16, 16, 10])
    budgets = conn.execute(
        "SELECT c.name, b.amount FROM budgets b JOIN categories c ON c.id = b.category_id ORDER BY c.name"
    ).fetchall()
    for i, b in enumerate(budgets, start=2):
        bu.append([b["name"], b["amount"] / 100, n_months_cell, f"=B{i}*C{i}",
                   f'=-SUMIFS({AMT},{CAT},A{i},{TYP},"Expense")', f"=D{i}-E{i}", f"=IF(D{i}>0,E{i}/D{i},0)"])
    for row in bu.iter_rows(min_row=2, max_row=bu.max_row):
        for c in row:
            c.font = base
        row[1].font = blue
        row[2].font = blue
        for c in (row[1], row[3], row[4], row[5]):
            c.number_format = money
        row[6].number_format = pct
    note_row = bu.max_row + 2
    bu[f"A{note_row}"] = "Blue cells are inputs copied from the app (monthly budget, months in period); edit them to try other budgets."
    bu[f"A{note_row}"].font = Font(name=FONT, italic=True, color="666666")

    # Recurring
    rec = wb.create_sheet("Recurring")
    header(rec, ["Merchant", "Category", "Cadence", "Typical amount", "Monthly cost", "Yearly cost", "Last charged",
                 "Next expected", "Active"], [36, 18, 11, 15, 14, 14, 13, 14, 8])
    for i, r in enumerate(analysis.find_recurring(conn), start=2):
        rec.append([r["description"], r["category"], r["cadence"], r["typical_amount"] / 100, r["monthly_cost"] / 100,
                    f"=E{i}*12", r["last_date"], r["next_expected"], "yes" if r["active"] else "no"])
    for row in rec.iter_rows(min_row=2, max_row=rec.max_row):
        for c in row:
            c.font = base
        for c in (row[3], row[4], row[5]):
            c.number_format = money

    # Summary (first tab)
    su = wb.create_sheet("Summary", 0)
    su.column_dimensions["A"].width = 30
    su.column_dimensions["B"].width = 20
    su["A1"] = "Personal finance report"
    su["A1"].font = Font(name=FONT, bold=True, size=16)
    su["A2"] = f"Period: {start} to {end}   ·   Generated {datetime.now():%Y-%m-%d %H:%M} on this computer"
    su["A2"].font = Font(name=FONT, color="666666")
    mt = mo.max_row
    lines = [
        ("Total income", f"=Monthly!B{mt}", money),
        ("Total expenses", f"=Monthly!C{mt}", money),
        ("Net savings", f"=Monthly!D{mt}", money),
        ("Savings rate", f"=Monthly!E{mt}", pct),
        ("Average monthly expenses", f"=Monthly!C{mt}/{n_months_cell}", money),
        ("Transactions in period", f"=COUNTA(Transactions!A2:A{last_tx})", "0"),
    ]
    for i, (label, formula, fmt) in enumerate(lines, start=4):
        su[f"A{i}"], su[f"B{i}"] = label, formula
        su[f"A{i}"].font = base
        su[f"B{i}"].font = Font(name=FONT, color="008000")
        su[f"B{i}"].number_format = fmt
    su["A11"] = "Transfers (e.g. to savings or card payments) are excluded from income and expenses."
    su["A11"].font = Font(name=FONT, italic=True, color="666666")
    if _has_sample(rows):
        su["A13"] = "This report includes SAMPLE (demo) data. Remove it in the app before relying on these numbers."
        su["A13"].font = Font(name=FONT, bold=True, color="C00000")
        su["A13"].fill = PatternFill("solid", fgColor="FFF2CC")

    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


# ---------------------------------------------------------------- PDF

def _fmt(cents, symbol="$"):
    v = cents / 100
    s = f"{symbol}{abs(v):,.2f}"
    return f"-{s}" if v < 0 else s


def export_pdf(conn, start, end, currency_symbol="$"):
    from reportlab.graphics.charts.barcharts import VerticalBarChart
    from reportlab.graphics.charts.piecharts import Pie
    from reportlab.graphics.shapes import Drawing, Rect, String
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import letter
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import inch
    from reportlab.platypus import KeepTogether, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    sym = currency_symbol
    f = lambda c: _fmt(c, sym)  # noqa: E731
    rows = _transactions(conn, start, end)
    months = month_range(start, end)
    totals = analysis.month_totals(conn, start, end)
    summ = analysis.summary(conn, start, end)
    spending = analysis.category_spending(conn, start, end)
    budgets = analysis.budget_progress(conn, end)
    recurring = [r for r in analysis.find_recurring(conn) if r["active"]]

    ink = colors.HexColor("#1f3b2d")
    paper = colors.HexColor("#f6f1e7")
    styles = getSampleStyleSheet()
    h1 = ParagraphStyle("h1", parent=styles["Title"], fontName="Times-Bold", fontSize=22, textColor=ink, alignment=0)
    h2 = ParagraphStyle("h2", parent=styles["Heading2"], fontName="Times-Bold", textColor=ink, spaceBefore=14)
    body = ParagraphStyle("b", parent=styles["Normal"], fontName="Helvetica", fontSize=9.5, leading=13)
    small = ParagraphStyle("s", parent=body, fontSize=8, textColor=colors.HexColor("#666666"))
    warn = ParagraphStyle("w", parent=body, textColor=colors.HexColor("#9c2b00"), backColor=colors.HexColor("#fff2cc"),
                          borderPadding=6, spaceBefore=6, spaceAfter=6)

    def table(data, widths, align_right_from=1):
        t = Table(data, colWidths=widths, repeatRows=1)
        t.setStyle(TableStyle([
            ("FONT", (0, 0), (-1, 0), "Helvetica-Bold", 8.5),
            ("FONT", (0, 1), (-1, -1), "Helvetica", 8.5),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("BACKGROUND", (0, 0), (-1, 0), ink),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, paper]),
            ("ALIGN", (align_right_from, 0), (-1, -1), "RIGHT"),
            ("LINEBELOW", (0, -1), (-1, -1), 0.5, ink),
            ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
        ]))
        return t

    story = [
        Paragraph("Personal finance report", h1),
        Paragraph(f"{start} to {end} · generated {datetime.now():%Y-%m-%d %H:%M} on this computer", small),
        Spacer(1, 8),
    ]
    if _has_sample(rows):
        story.append(Paragraph("<b>Contains SAMPLE (demo) data.</b> Remove it in the app before relying on these numbers.", warn))

    rate = f"{summ['savings_rate'] * 100:.1f}%" if summ["savings_rate"] is not None else "-"
    story += [
        Paragraph("Summary", h2),
        table([["Income", "Expenses", "Net savings", "Savings rate", "Avg monthly expenses"],
               [f(summ["income"]), f(summ["expenses"]), f(summ["net"]), rate, f(summ["avg_monthly_expenses"])]],
              [1.4 * inch] * 5, 0),
        Paragraph("Transfers (to savings, card payments) are excluded from income and expenses.", small),
    ]

    # monthly chart + table
    d = Drawing(500, 170)
    bc = VerticalBarChart()
    bc.x, bc.y, bc.width, bc.height = 40, 25, 440, 130
    bc.data = [[totals[m]["income"] / 100 for m in months], [totals[m]["expenses"] / 100 for m in months]]
    bc.categoryAxis.categoryNames = months
    bc.categoryAxis.labels.fontSize = 7
    bc.valueAxis.labels.fontSize = 7
    bc.valueAxis.valueMin = 0
    bc.bars[0].fillColor = colors.HexColor("#3f7d5a")
    bc.bars[1].fillColor = colors.HexColor("#c8553d")
    bc.barSpacing = 1
    d.add(bc)
    d.add(String(40, 160, "Income (green) vs expenses (red)", fontSize=8, fontName="Helvetica", fillColor=colors.HexColor("#555555")))
    mrows = [["Month", "Income", "Expenses", "Net", "Savings rate"]]
    for m in months:
        t = totals[m]
        mrows.append([m, f(t["income"]), f(t["expenses"]), f(t["net"]),
                      f"{t['savings_rate'] * 100:.1f}%" if t["savings_rate"] is not None else "-"])
    story += [Paragraph("Monthly trend", h2), d, table(mrows, [1.2 * inch, 1.3 * inch, 1.3 * inch, 1.3 * inch, 1.1 * inch])]

    # categories
    if spending:
        total_spent = sum(s["spent"] for s in spending) or 1
        pd_ = Drawing(500, 190)
        pie = Pie()
        pie.x, pie.y, pie.width, pie.height = 30, 15, 160, 160
        top = spending[:8]
        rest = sum(s["spent"] for s in spending[8:])
        pie.data = [max(s["spent"], 0) / 100 for s in top] + ([rest / 100] if rest > 0 else [])
        pie.labels = None
        for i, s in enumerate(top):
            pie.slices[i].fillColor = colors.HexColor(s["color"])
            pie.slices[i].strokeColor = colors.white
        if rest > 0:
            pie.slices[len(top)].fillColor = colors.HexColor("#cccccc")
        pd_.add(pie)
        for i, s in enumerate(top):
            y = 165 - i * 18
            pd_.add(Rect(220, y, 9, 9, fillColor=colors.HexColor(s["color"]), strokeColor=None))
            pd_.add(String(235, y + 1, f"{s['name']}  {f(s['spent'])}  ({s['spent'] / total_spent * 100:.1f}%)", fontSize=8.5, fontName="Helvetica"))
        crows = [["Category", "Spent", "Share", "Transactions"]]
        for s in spending:
            crows.append([s["name"], f(s["spent"]), f"{s['spent'] / total_spent * 100:.1f}%", str(s["count"])])
        story += [KeepTogether([Paragraph("Spending by category", h2), pd_]), table(crows, [2.4 * inch, 1.3 * inch, 1 * inch, 1.1 * inch])]

    if budgets:
        brows = [["Category", "Budget", "Spent", "Remaining", "Used"]]
        for b in budgets:
            brows.append([b["name"], f(b["budget"]), f(b["spent"]), f(b["remaining"]), f"{b['percent'] * 100:.0f}%"])
        story += [KeepTogether([Paragraph(f"Budgets for {end}", h2),
                                table(brows, [2 * inch, 1.2 * inch, 1.2 * inch, 1.2 * inch, 0.8 * inch])])]

    if recurring:
        rrows = [["Merchant", "Cadence", "Typical", "Per month", "Next expected"]]
        for r in recurring:
            rrows.append([Paragraph(r["description"], body), r["cadence"], f(r["typical_amount"]), f(r["monthly_cost"]), r["next_expected"]])
        rrows.append(["Total", "", "", f(sum(r["monthly_cost"] for r in recurring)), ""])
        story += [KeepTogether([Paragraph("Recurring payments & subscriptions", h2),
                                table(rrows, [2.6 * inch, 0.9 * inch, 1 * inch, 1 * inch, 1.1 * inch], 2)])]

    story += [PageBreak(), Paragraph("Transactions", h2)]
    trows = [["Date", "Description", "Category", "Amount"]]
    for r in rows:
        trows.append([r["date"], Paragraph(r["description"][:80], body), r["category"], f(r["amount"])])
    story.append(table(trows, [0.9 * inch, 3.4 * inch, 1.4 * inch, 1 * inch], 3))

    def footer(canvas, doc):
        canvas.saveState()
        canvas.setFont("Helvetica", 7.5)
        canvas.setFillColor(colors.HexColor("#888888"))
        canvas.drawString(0.6 * inch, 0.45 * inch, "Generated locally by Expense Tracker · private")
        canvas.drawRightString(letter[0] - 0.6 * inch, 0.45 * inch, f"Page {doc.page}")
        canvas.restoreState()

    out = io.BytesIO()
    doc = SimpleDocTemplate(out, pagesize=letter, leftMargin=0.6 * inch, rightMargin=0.6 * inch,
                            topMargin=0.6 * inch, bottomMargin=0.7 * inch,
                            title=f"Finance report {start} to {end}", author="Expense Tracker (local)")
    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    return out.getvalue()

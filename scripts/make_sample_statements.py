"""Generate the SAMPLE bank statements in samples/ (CSV, Excel, PDF).

All of it is made-up demo data, labeled SAMPLE, used for trying the importer and in tests.
Run:  python scripts/make_sample_statements.py
"""
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "samples"

# date, description, amount (negative = money out)
ROWS = [
    ("2026-11-01", "SAMPLE ACME CORP PAYROLL DIRECT DEP", 2600.00),
    ("2026-11-03", "SAMPLE STARBUCKS STORE #1234", -6.75),
    ("2026-11-04", "SAMPLE TRADER JOE'S #552", -58.32),
    ("2026-11-05", "SAMPLE NETFLIX.COM", -15.49),
    ("2026-11-07", "SAMPLE UBER EATS ORDER", -24.60),
    ("2026-11-07", "SAMPLE UBER TRIP", -18.20),
    ("2026-11-10", "SAMPLE CORNER HARDWARE", -41.99),
    ("2026-11-12", "SAMPLE COMCAST INTERNET", -70.00),
    ("2026-11-15", "SAMPLE ACME CORP PAYROLL DIRECT DEP", 2600.00),
    ("2026-11-18", "SAMPLE TARGET STORE", -63.47),
    ("2026-11-18", "SAMPLE TARGET STORE", -63.47),   # appears twice on purpose
    ("2026-11-22", "SAMPLE INTEREST PAID", 1.12),
]


def write_csv():
    import csv
    with open(OUT / "sample_statement.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["Date", "Description", "Debit", "Credit", "Balance"])
        bal = 3000.00
        for d, desc, amt in ROWS:
            bal += amt
            m, dd, y = d[5:7], d[8:10], d[:4]
            w.writerow([f"{m}/{dd}/{y}", desc, f"{-amt:.2f}" if amt < 0 else "", f"{amt:.2f}" if amt > 0 else "", f"{bal:,.2f}"])


def write_xlsx():
    from datetime import date
    from openpyxl import Workbook
    from openpyxl.styles import Font
    wb = Workbook()
    ws = wb.active
    ws.title = "Transactions"
    ws.append(["SAMPLE CREDIT CARD - DEMO EXPORT (not real data)"])
    ws["A1"].font = Font(name="Arial", bold=True)
    ws.append([])
    ws.append(["Transaction Date", "Merchant", "Amount"])
    # credit-card style: purchases are positive numbers, payments negative
    for d, desc, amt in ROWS:
        if amt > 0:
            continue
        ws.append([date.fromisoformat(d), desc.replace("SAMPLE", "SAMPLE CARD"), round(-amt, 2)])
    ws.append([date(2026, 11, 25), "SAMPLE CARD PAYMENT - THANK YOU", -300.00])
    for row in ws.iter_rows(min_row=4):
        row[0].number_format = "yyyy-mm-dd"
    wb.save(OUT / "sample_card_export.xlsx")


def write_pdf():
    from reportlab.lib.pagesizes import letter
    from reportlab.pdfgen import canvas
    c = canvas.Canvas(str(OUT / "sample_statement.pdf"), pagesize=letter)
    y = 740

    def line(text, font="Helvetica", size=9.5):
        nonlocal y
        c.setFont(font, size)
        c.drawString(54, y, text)
        y -= 16

    line("SAMPLE BANK - DEMO STATEMENT (not real data)", "Helvetica-Bold", 13)
    line("Account: SAMPLE CHECKING ****0000      Statement period: Nov 1, 2026 - Nov 30, 2026")
    y -= 8
    line("Date   Description                                         Amount       Balance", "Helvetica-Bold")
    line("Beginning balance                                                                   3,000.00")
    bal = 3000.00
    for i, (d, desc, amt) in enumerate(ROWS):
        bal += amt
        shown_bal = bal
        if i == 6:
            shown_bal = bal - 100  # deliberately inconsistent: should be flagged for review
        line(f"{d[5:7]}/{d[8:10]}  {desc:<52} {abs(amt):>10,.2f}  {shown_bal:>12,.2f}", "Courier", 9)
        if i == 6:
            bal = shown_bal
    line("11/20  SAMPLE CHECK #1042  (image not available)", "Courier", 9)
    line(f"Ending balance                                                                      {bal:,.2f}")
    y -= 10
    line("This is a SAMPLE statement generated for testing the importer.", "Helvetica-Oblique", 8)
    c.save()


if __name__ == "__main__":
    OUT.mkdir(exist_ok=True)
    write_csv()
    write_xlsx()
    write_pdf()
    print("Wrote sample statements to", OUT)

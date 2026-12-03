# Ledger: a private, local expense tracker

A personal expense tracker and financial dashboard that runs **only on your computer**.
Your statements are read locally, stored in one SQLite file, and never sent anywhere:
no cloud, no accounts, no AI services, no analytics.

![Dashboard](docs/screenshots/01-dashboard.png)

## Start it (one command)

You need **Python 3.10 or newer** ([python.org](https://www.python.org/downloads/)). Then:

**macOS / Linux**

```bash
git clone https://github.com/stillpimpn/expense-tracker.git && cd expense-tracker && ./start.sh
```

**Windows** (PowerShell)

```powershell
git clone https://github.com/stillpimpn/expense-tracker.git; cd expense-tracker; .\start.bat
```

The first run sets up a private Python environment in `.venv` (about a minute). After that, `./start.sh`
(or double-clicking `start.bat`) starts instantly and opens **http://127.0.0.1:5173** in your browser.
Press `Ctrl+C` in the terminal to stop it.

Options: `./start.sh --port 8080`, `./start.sh --db ~/Documents/finances.db`, `./start.sh --no-browser`.

## What it does

| | |
|---|---|
| **Import** | CSV, Excel (.xlsx) and PDF bank or card statements. Columns such as Date / Description / Amount or Debit / Credit are found automatically; US and UK date orders are detected per file. |
| **Review screen** | Nothing is saved until you approve it. Each row shows a confidence score; uncertain PDF rows, duplicates and rows appearing twice are highlighted with the reason and the original PDF line. Edit any field, flip signs (for card exports where purchases are positive), add rows the reader missed, then import. |
| **Rules** | Editable, ordered categorization rules (contains / starts with / exact / regular expression, money in/out, amount range). Test a description against your rules, re-apply them to old transactions. Categories you set by hand are never overwritten. |
| **Manual entry** | Add, edit and delete transactions. |
| **Duplicates** | Detected on import (same date, amount and description, or a similar charge within 3 days) and across your whole ledger, with "keep one" / "not duplicates". |
| **Recurring & subscriptions** | Finds charges from the same merchant at a steady rhythm (weekly, every 2 weeks, monthly, quarterly, yearly) with stable amounts. Shows monthly and yearly cost, next expected date, price changes, and ones that may have been cancelled. |
| **Budgets** | Monthly budget per category with progress bars (green, amber at 85%, red when over). |
| **Income / expenses / savings** | Per month, with savings rate. Transfers between your own accounts are tracked but not counted as income or spending. |
| **Compare months** | Any two months side by side, by category, with the change in money and percent. |
| **Reports** | PDF (charts and tables), Excel (live formulas: Summary, Monthly, Categories, Budgets, Recurring over a Transactions sheet) and CSV. |

### How the numbers are calculated

* Amounts are stored as whole cents, so there are no rounding errors.
* **Expenses** = money out in spending categories (and uncategorized money out). A refund in a spending category lowers that category's spending.
* **Income** = money in to income categories (and uncategorized money in).
* **Transfers** (category type "transfer", e.g. moving money to savings or paying a credit card) are excluded from both, so nothing is counted twice.
* **Net savings** = income − expenses. **Savings rate** = net savings ÷ income.

## Privacy

* The server listens on `127.0.0.1` only, so other devices on your network can't reach it.
* The page is locked by a Content Security Policy to talk to this local server only. Fonts, scripts and the chart library ([Chart.js](https://www.chartjs.org/), MIT) are bundled; nothing loads from the internet.
* Categorization is purely rule based. No paid or free AI APIs are used.
* All data is in `data/expenses.db` (one file). Back it up by copying it. The `data/` folder is in `.gitignore` so it can't be committed by accident.
* Tests in `tests/test_privacy.py` check these guarantees, and the browser test fails if the page makes any request that isn't to the local server.

## Try it with sample data

On first start, click **Load sample data** (also in Settings). It adds six months of made-up transactions,
every one marked **SAMPLE** with a yellow banner on each page. **Remove sample data** deletes only those rows.

The `samples/` folder also has demo statements to try the importer:
`sample_statement.csv`, `sample_card_export.xlsx` (purchases as positive numbers: use "Flip all signs")
and `sample_statement.pdf` (contains one deliberately inconsistent row and one unreadable line, to show the review screen).
Regenerate them with `python scripts/make_sample_statements.py`.

## Tests

```bash
.venv/bin/python -m pip install -r requirements-dev.txt
.venv/bin/python -m playwright install chromium      # only for the browser test
.venv/bin/python -m pytest                            # 54 unit/API tests + 10 browser tests
SCREENSHOTS=1 .venv/bin/python -m pytest tests/e2e    # also refreshes docs/screenshots/
```

* `tests/test_calculations.py` checks income, expenses, net, savings rate, category totals, refunds, budgets,
  month comparison, recurring detection and duplicates against the SAMPLE data, with expected values worked out by hand
  (the working is in the test file's docstring).
* `tests/test_parsing.py` covers amount/date parsing, header detection, PDF sign inference and rule matching.
* `tests/test_api.py` runs full import → review → commit flows for CSV, Excel and PDF, plus exports.
* `tests/e2e/test_ui.py` drives the real app in Chromium (Playwright) and takes the screenshots below.

## Screenshots

| | |
|---|---|
| ![Import review](docs/screenshots/03-import-review-pdf.png) | ![Subscriptions](docs/screenshots/05-subscriptions.png) |
| ![Budgets](docs/screenshots/04-budgets.png) | ![Compare](docs/screenshots/06-compare.png) |
| ![Rules](docs/screenshots/07-rules.png) | ![Mobile](docs/screenshots/10-mobile-dashboard.png) |

## Limits

* Scanned (image-only) PDFs have no text to read; OCR isn't included. Use your bank's CSV/Excel export, or add rows by hand.
* PDF layouts vary a lot between banks. The reader handles the common "date, description, amount, balance" layouts and
  tells you when it's guessing. If a statement reads badly, the CSV export from the same bank will be exact.
* Old `.xls` files: save as `.xlsx` or `.csv` first.
* One currency at a time (choose it in Settings; amounts are not converted).

## Project layout

```
run.py                 start the local server
app/__init__.py        HTTP API (Flask)
app/db.py              SQLite schema, default categories and rules
app/importers.py       CSV / Excel / PDF readers with confidence scores
app/rules.py           rule-based categorization
app/analysis.py        totals, budgets, comparisons, recurring payments, duplicates
app/reports.py         PDF / Excel / CSV exports
app/sample_data.py     the clearly labeled SAMPLE data set
app/static/            the dashboard (HTML, CSS, JS, bundled Chart.js)
```

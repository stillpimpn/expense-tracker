"""Browser test of the real app (Playwright), in the spirit of Anthropic's webapp-testing skill:
start the server, drive the UI like a person would, check what is on screen, take screenshots.

Run:  python -m pytest tests/e2e -q            (needs: pip install playwright && playwright install chromium)
Set SCREENSHOTS=1 to save screenshots into docs/screenshots/.
Set PW_CHROMIUM=/path/to/chrome to use an existing Chromium.
"""
import os
import socket
import subprocess
import sys
import time
import urllib.request
from datetime import date
from pathlib import Path

import pytest

playwright = pytest.importorskip("playwright.sync_api")

ROOT = Path(__file__).resolve().parents[2]
SHOTS = ROOT / "docs" / "screenshots"


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    port = _free_port()
    db = tmp_path_factory.mktemp("e2e") / "e2e.db"
    proc = subprocess.Popen([sys.executable, str(ROOT / "run.py"), "--port", str(port), "--db", str(db), "--no-browser"],
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    url = f"http://127.0.0.1:{port}"
    for _ in range(100):
        try:
            urllib.request.urlopen(url + "/api/meta", timeout=0.5)  # local test server only
            break
        except OSError:
            time.sleep(0.1)
    else:
        proc.kill()
        raise RuntimeError("server did not start")
    yield url
    proc.terminate()
    proc.wait(5)


@pytest.fixture(scope="module")
def page(server):
    with playwright.sync_playwright() as p:
        exe = os.environ.get("PW_CHROMIUM")
        browser = p.chromium.launch(executable_path=exe) if exe else p.chromium.launch()
        ctx = browser.new_context(viewport={"width": 1400, "height": 900}, accept_downloads=True)
        pg = ctx.new_page()
        pg.errors = []
        pg.on("console", lambda m: m.type == "error" and pg.errors.append(m.text))
        pg.on("pageerror", lambda e: pg.errors.append(str(e)))
        outside = []
        pg.on("request", lambda r: not r.url.startswith(server) and not r.url.startswith("data:") and outside.append(r.url))
        pg.outside = outside
        pg.base = server
        yield pg
        browser.close()


def shot(pg, name, full=True):
    if os.environ.get("SCREENSHOTS"):
        SHOTS.mkdir(parents=True, exist_ok=True)
        pg.wait_for_timeout(1200)  # let chart animations finish
        pg.screenshot(path=str(SHOTS / f"{name}.png"), full_page=full, style=".toast{display:none!important}")


def go(pg, hash_):
    pg.goto(f"{pg.base}/#/{hash_}")
    pg.wait_for_load_state("networkidle")


def test_01_empty_state_and_sample_data(page):
    go(page, "dashboard")
    page.get_by_text("No transactions yet").wait_for()
    page.click("#load-sample")
    page.locator("#kpi-expenses").wait_for()
    assert page.locator("#sample-banner").is_visible()
    # sample data ends last month; its last month has expenses 2,415.82 and income 5,200.00
    assert "2,416" in page.inner_text("#kpi-expenses")
    assert "5,200" in page.inner_text("#kpi-income")
    assert "2,784" in page.inner_text("#kpi-net")
    assert "53.5%" in page.inner_text("#kpi-rate")
    assert page.locator("#budget-card .bar-row.over").count() >= 1
    assert "52.47" in page.inner_text("#subs-card")
    shot(page, "01-dashboard")


def test_02_transactions_add_edit_delete(page):
    go(page, "transactions")
    page.click("#add-tx")
    page.fill("dialog input[name=description]", "Farmers market")
    page.fill("dialog input[name=amount]", "23.40")
    page.fill("dialog input[name=date]", date.today().isoformat())
    page.click("#tx-save")
    page.get_by_text("Transaction added").wait_for()
    row = page.locator("#tx-table tr", has_text="Farmers market")
    assert "23.40" in row.inner_text()
    row.get_by_role("button", name="Delete").click()
    page.locator("dialog button[value=yes]").click()
    page.get_by_text("Deleted").first.wait_for()
    assert page.locator("#tx-table tr", has_text="Farmers market").count() == 0
    go(page, "transactions?q=NETFLIX")
    shot(page, "02-transactions", full=False)


def test_03_import_pdf_review_and_commit(page):
    go(page, "import")
    page.set_input_files("#file-input", str(ROOT / "samples" / "sample_statement.pdf"))
    page.locator("#review-table").wait_for()
    text = page.inner_text("main")
    assert "PDF extraction is never perfect" in text
    assert "Running balance does not match" in text
    assert "could not be read automatically" in text
    page.get_by_role("button", name="All (12)").click()
    # the built-in sample data already has the Nov payroll x2, Netflix and Starbucks charges:
    # those rows are recognised as exact duplicates and left out
    assert page.locator("#review-table .pill.dup", has_text="Duplicate").count() == 4
    assert page.locator("#review-table .pill.low").count() == 1
    shot(page, "03-import-review-pdf")
    # the user checks the flagged row against the paper statement (amount is right), then confirms it
    page.get_by_role("button", name="Mark all as checked").click()
    playwright.expect(page.locator("#review-table .pill.low")).to_have_count(0)  # (CSP blocks eval-based waits)
    assert page.inner_text("#commit-import") == "Import 8 transactions"
    page.fill("#account-name", "Sample bank (demo)")
    page.click("#commit-import")
    page.locator("dialog button[value=yes]").click()  # Target appears twice in the file -> confirm
    page.get_by_text("Imported 8 transactions").wait_for()


def test_04_reimport_same_month_as_csv_is_all_duplicates(page):
    go(page, "import")
    page.set_input_files("#file-input", str(ROOT / "samples" / "sample_statement.csv"))
    page.locator("#review-table").wait_for()
    assert page.inner_text("#commit-import") == "Import 0 transactions"
    assert page.locator("#commit-import").is_disabled()
    page.get_by_role("button", name="Discard").click()
    page.locator("dialog button[value=yes]").click()
    page.get_by_text("Import discarded").wait_for()


def test_05_budgets_recurring_compare(page):
    go(page, "budgets")
    page.locator("#budget-table").wait_for()
    shot(page, "04-budgets", full=False)
    go(page, "recurring")
    assert "52.47" in page.inner_text("#subs-monthly")
    assert "SAMPLE NETFLIX.COM" in page.inner_text("#recurring-table")
    shot(page, "05-subscriptions")
    go(page, "compare")
    page.locator("#compare-table").wait_for()
    shot(page, "06-compare")


def test_06_rules(page):
    go(page, "rules")
    page.fill("#rule-test-input", "SQ *BLUE BOTTLE COFFEE")
    page.get_by_role("button", name="Test").click()
    page.get_by_text("No rule matches").wait_for()
    page.click("#add-rule")
    page.locator("dialog input[type=text]").first.fill("blue bottle")
    page.locator("dialog select").nth(1).select_option(label="Dining")
    page.click("#rule-save")
    page.get_by_text("Rule saved").wait_for()
    page.fill("#rule-test-input", "SQ *BLUE BOTTLE COFFEE")
    page.get_by_role("button", name="Test").click()
    page.locator("#rule-test-out", has_text="Dining").wait_for()
    shot(page, "07-rules", full=False)


def test_07_duplicates(page):
    go(page, "duplicates")
    page.locator("#dup-groups").wait_for()
    groups = page.locator("#dup-groups .card")
    assert groups.count() == 2  # sample Chipotle double charge + Target twice in the CSV
    shot(page, "08-duplicates", full=False)
    groups.first.get_by_role("button", name="Keep one, delete the rest").click()
    page.get_by_text("Duplicates removed").wait_for()
    assert page.locator("#dup-groups .card").count() == 1


def test_08_reports_download(page):
    go(page, "reports")
    shot(page, "09-reports", full=False)
    for fmt in ("pdf", "xlsx", "csv"):
        with page.expect_download() as dl:
            page.click(f"#export-{fmt}")
        path = dl.value.path()
        assert Path(path).stat().st_size > 500, fmt
        assert dl.value.suggested_filename.endswith("." + fmt)


def test_09_mobile_layout(page):
    page.set_viewport_size({"width": 390, "height": 844})
    go(page, "dashboard")
    page.locator("#kpi-expenses").wait_for()
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
    shot(page, "10-mobile-dashboard", full=False)
    page.set_viewport_size({"width": 1400, "height": 900})


def test_10_no_errors_and_no_outside_requests(page):
    assert page.errors == []
    assert page.outside == []

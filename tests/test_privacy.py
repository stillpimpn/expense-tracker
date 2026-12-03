"""Guard rails for "never upload my financial information"."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "app" / "static"


def test_page_is_locked_to_this_computer(client):
    r = client.get("/")
    csp = r.headers["Content-Security-Policy"]
    assert "default-src 'self'" in csp and "connect-src 'self'" in csp and "script-src 'self'" in csp
    assert r.headers["Referrer-Policy"] == "no-referrer"


def test_front_end_loads_nothing_from_the_internet():
    for f in [STATIC / "index.html", STATIC / "app.js", STATIC / "styles.css"]:
        text = f.read_text()
        assert not re.search(r"""(src|href)\s*=\s*["']https?://""", text), f
        assert "fetch(\"http" not in text and "@import" not in text, f


def test_server_code_makes_no_outbound_calls():
    banned = re.compile(r"\b(requests|urllib\.request|http\.client|httpx|aiohttp|socket)\b|anthropic|openai")
    for f in (ROOT / "app").glob("*.py"):
        assert not banned.search(f.read_text()), f


def test_server_binds_to_localhost_only():
    src = (ROOT / "run.py").read_text()
    assert 'run_simple("127.0.0.1"' in src and "0.0.0.0" not in src

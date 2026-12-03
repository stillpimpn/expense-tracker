"""Start Expense Tracker:  python run.py   (then open http://127.0.0.1:5173)

Options:  --port 5173   --db path/to/expenses.db   --no-browser
The server listens on 127.0.0.1 only, so nothing on your network (or the internet) can reach it.
"""
import argparse
import threading
import webbrowser
from pathlib import Path

from app import create_app


def main():
    ap = argparse.ArgumentParser(description="Private local expense tracker")
    ap.add_argument("--port", type=int, default=5173)
    ap.add_argument("--db", default=str(Path(__file__).parent / "data" / "expenses.db"))
    ap.add_argument("--no-browser", action="store_true")
    args = ap.parse_args()

    app = create_app(args.db)
    url = f"http://127.0.0.1:{args.port}"
    print(f"\n  Expense Tracker is running at {url}")
    print(f"  Your data is stored in {args.db}")
    print("  Press Ctrl+C to stop.\n")
    if not args.no_browser:
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    import logging
    from werkzeug.serving import run_simple
    # single-user app on localhost: keep the terminal quiet (no request log / dev-server banner)
    logging.getLogger("werkzeug").setLevel(logging.ERROR)
    run_simple("127.0.0.1", args.port, app, threaded=True)


if __name__ == "__main__":
    main()

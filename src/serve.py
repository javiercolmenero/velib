"""Serve the Vélib' multi-section web app locally over HTTP."""

from __future__ import annotations

import argparse
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit
import sys
import webbrowser


SRC_DIR = Path(__file__).resolve().parent
REPORTS_DIR = SRC_DIR.parent / "reports"


class AppRequestHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(SRC_DIR), **kwargs)

    def translate_path(self, path: str) -> str:
        clean_path = unquote(urlsplit(path).path)
        if clean_path.startswith("/reports/"):
            rel = clean_path.removeprefix("/reports/").lstrip("/")
            candidate = (REPORTS_DIR / rel).resolve()
            if candidate.is_relative_to(REPORTS_DIR.resolve()):
                return str(candidate)
        return super().translate_path(path)


def main() -> None:
    parser = argparse.ArgumentParser(description="Serve the Vélib' web app locally.")
    parser.add_argument("--host", default="127.0.0.1", help="Host interface to bind (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8000, help="Port to listen on (default: 8000)")
    parser.add_argument("--no-open", action="store_true", help="Do not open the browser automatically")
    args = parser.parse_args()

    meta_file = SRC_DIR / "dashboard" / "data" / "meta.json"
    if not meta_file.is_file():
        print(
            "Dashboard data not found. Generate it first with:\n"
            "  python3 src/dashboard/export_data.py",
            file=sys.stderr,
        )
        raise SystemExit(1)

    server = ThreadingHTTPServer((args.host, args.port), AppRequestHandler)
    url = f"http://{args.host}:{args.port}/"
    print(f"Serving Vélib' app at {url} (Ctrl+C to stop)")
    if not args.no_open:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()

"""Local web server + JSON API for the dashboard (stdlib only)."""
from __future__ import annotations

import csv
import datetime as dt
import io
import json
import mimetypes
import threading
import time
import traceback
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

from .core import (DB_PATH, WEB_DIR, connect, events, export_rows, get_meta,
                   iso, now_ms, overview, sessions)
from .scan import scan

SCAN_LOCK = threading.Lock()
LAST_SCAN = {"at": 0, "summary": None}
VERSION = "1.1.0"


def _parse_day(value: str, end: bool = False) -> int:
    d = dt.datetime.strptime(value, "%Y-%m-%d")
    if end:
        d = d + dt.timedelta(days=1)
        return int(d.timestamp() * 1000) - 1
    return int(d.timestamp() * 1000)


def _bounds(q: dict) -> dict:
    con = connect()
    row = con.execute("SELECT MIN(day) lo, MAX(day) hi FROM usage_event").fetchone()
    con.close()
    today = dt.date.today()
    lo = row["lo"] or (today - dt.timedelta(days=30)).isoformat()
    hi = row["hi"] or today.isoformat()

    frm = (q.get("from") or [lo])[0]
    to = (q.get("to") or [hi])[0]
    try:
        from_ts = _parse_day(frm)
    except Exception:
        frm = lo
        from_ts = _parse_day(lo)
    try:
        to_ts = _parse_day(to, end=True)
    except Exception:
        to = hi
        to_ts = _parse_day(hi, end=True)

    return {
        "from": frm, "to": to, "from_ts": from_ts, "to_ts": to_ts,
        "tool": (q.get("tool") or [""])[0],
        "provider": (q.get("provider") or [""])[0],
        "model": (q.get("model") or [""])[0],
    }


class Handler(BaseHTTPRequestHandler):
    server_version = f"AIUsageTracker/{VERSION}"

    def log_message(self, fmt, *args):  # quieter console
        if "/api/" in (args[0] if args else ""):
            return
        super().log_message(fmt, *args)

    # ---------------------------------------------------------------- helpers
    def _send(self, status: int, body: bytes, ctype: str,
              extra: dict | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _json(self, obj, status: int = 200) -> None:
        body = json.dumps(obj, ensure_ascii=False, default=str).encode("utf-8")
        self._send(status, body, "application/json; charset=utf-8")

    def _error(self, status: int, message: str) -> None:
        self._json({"error": message}, status)

    # ---------------------------------------------------------------- routing
    def do_GET(self):
        parsed = urlparse(self.path)
        path = unquote(parsed.path)
        q = parse_qs(parsed.query)
        try:
            if path == "/api/health":
                return self._json(self._health())
            if path == "/api/overview":
                args = _bounds(q)
                con = connect()
                try:
                    data = overview(con, args)
                    data["meta"] = {**get_meta(con), **{
                        "generated_at": iso(now_ms()),
                        "version": VERSION,
                        "db_path": str(DB_PATH),
                    }}
                finally:
                    con.close()
                return self._json(data)
            if path == "/api/sessions":
                args = _bounds(q)
                limit = min(int((q.get("limit") or ["100"])[0]), 500)
                con = connect()
                try:
                    return self._json({"rows": sessions(con, args, limit)})
                finally:
                    con.close()
            if path == "/api/events":
                args = _bounds(q)
                limit = min(int((q.get("limit") or ["200"])[0]), 1000)
                offset = max(int((q.get("offset") or ["0"])[0]), 0)
                con = connect()
                try:
                    return self._json({"rows": events(con, args, limit, offset)})
                finally:
                    con.close()
            if path == "/api/export.csv":
                args = _bounds(q)
                return self._export_csv(args)
            if path == "/api/scan" and self.command == "GET":
                return self._error(405, "use POST")
            if path.startswith("/api/"):
                return self._error(404, f"unknown endpoint {path}")
            return self._static(path)
        except Exception as exc:
            traceback.print_exc()
            return self._error(500, f"{type(exc).__name__}: {exc}")

    def do_POST(self):
        path = urlparse(self.path).path
        if path == "/api/scan":
            if not SCAN_LOCK.acquire(blocking=False):
                return self._error(409, "a scan is already running")
            try:
                summary = scan(verbose=False)
                LAST_SCAN["at"] = now_ms()
                LAST_SCAN["summary"] = summary
                return self._json({"ok": True, **summary})
            finally:
                SCAN_LOCK.release()
        return self._error(404, "not found")

    # ---------------------------------------------------------------- static
    def _static(self, path: str) -> None:
        rel = "index.html" if path in ("", "/") else path.lstrip("/")
        target = (WEB_DIR / rel).resolve()
        try:
            target.relative_to(WEB_DIR.resolve())
        except ValueError:
            return self._error(403, "forbidden")
        if target.is_dir():
            target = target / "index.html"
        if not target.exists():
            if path == "/favicon.ico":
                return self._send(204, b"", "image/x-icon")
            return self._error(404, "not found")
        ctype = mimetypes.guess_type(str(target))[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript", "application/json"):
            ctype += "; charset=utf-8"
        self._send(200, target.read_bytes(), ctype)

    # ---------------------------------------------------------------- misc
    def _health(self) -> dict:
        con = connect()
        try:
            n = con.execute("SELECT COUNT(*) FROM usage_event").fetchone()[0]
            meta = get_meta(con)
        finally:
            con.close()
        return {"ok": True, "version": VERSION, "events": n,
                "last_scan": meta.get("last_scan"), "db": str(DB_PATH)}

    def _export_csv(self, args: dict) -> None:
        buf = io.StringIO()
        writer = csv.writer(buf, lineterminator="\n")
        con = connect()
        try:
            for row in export_rows(con, args):
                writer.writerow(row)
        finally:
            con.close()
        body = buf.getvalue().encode("utf-8-sig")
        name = f"ai-usage_{args['from']}_{args['to']}.csv"
        self._send(200, body, "text/csv; charset=utf-8",
                   {"Content-Disposition": f'attachment; filename="{name}"'})


def _auto_scan(interval: int) -> None:
    while True:
        time.sleep(interval)
        if SCAN_LOCK.acquire(blocking=False):
            try:
                scan(verbose=False)
                LAST_SCAN["at"] = now_ms()
            except Exception:
                traceback.print_exc()
            finally:
                SCAN_LOCK.release()


def serve(host: str = "127.0.0.1", port: int = 8787,
          auto: bool = True, interval: int = 300,
          open_browser: bool = False, do_scan: bool = True) -> None:
    if do_scan:
        print("Scanning local AI tool stores ...", flush=True)
        scan(verbose=True)
    if auto and interval > 0:
        threading.Thread(target=_auto_scan, args=(interval,), daemon=True).start()

    httpd = ThreadingHTTPServer((host, port), Handler)
    url = f"http://{host}:{port}/"
    print(f"\n  AI Usage Tracker  ->  {url}")
    print(f"  DB: {DB_PATH}")
    print("  Ctrl+C to stop\n", flush=True)
    if open_browser:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n  stopped")
    finally:
        httpd.server_close()

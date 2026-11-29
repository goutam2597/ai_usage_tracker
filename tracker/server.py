"""Local web server + JSON API for the dashboard (stdlib only)."""
from __future__ import annotations

import base64
import csv
import datetime as dt
import hashlib
import io
import json
import mimetypes
import socket
import struct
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
from .watch import WatchManager

SCAN_LOCK = threading.Lock()
LAST_SCAN = {"at": 0, "summary": None}
VERSION = "1.2.0"
WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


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


def overview_payload(q: dict) -> dict:
    """Build the full dashboard payload for one set of filters."""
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
    return data


# ------------------------------------------------------------------ websocket

def _ws_frame(opcode: int, payload: bytes = b"") -> bytes:
    """Encode one unmasked (server-to-client) WebSocket frame."""
    head = bytearray([0x80 | opcode])
    n = len(payload)
    if n < 126:
        head.append(n)
    elif n < 65536:
        head.append(126)
        head += struct.pack(">H", n)
    else:
        head.append(127)
        head += struct.pack(">Q", n)
    return bytes(head) + payload


def _ws_read(rfile, n: int) -> bytes:
    data = rfile.read(n)
    if not data or len(data) != n:
        raise ConnectionError("websocket closed")
    return data


def _ws_frame_in(rfile) -> tuple[bool, int, bytes]:
    """Read one client frame. Client frames are always masked."""
    b1, b2 = _ws_read(rfile, 2)
    fin = bool(b1 & 0x80)
    opcode = b1 & 0x0F
    masked = bool(b2 & 0x80)
    n = b2 & 0x7F
    if n == 126:
        n = struct.unpack(">H", _ws_read(rfile, 2))[0]
    elif n == 127:
        n = struct.unpack(">Q", _ws_read(rfile, 8))[0]
    if n > 1 << 20:
        raise ConnectionError("websocket frame too large")
    mask = _ws_read(rfile, 4) if masked else b""
    payload = _ws_read(rfile, n) if n else b""
    if mask:
        payload = bytes(c ^ mask[i % 4] for i, c in enumerate(payload))
    return fin, opcode, payload


class WSClient:
    """One live dashboard connection with its own filter subscription."""

    def __init__(self, sock: socket.socket, params: str):
        self.sock = sock
        self.params = params
        self.alive = True
        self._send_lock = threading.Lock()

    def send_frame(self, opcode: int, payload: bytes = b"") -> bool:
        if not self.alive:
            return False
        frame = _ws_frame(opcode, payload)
        with self._send_lock:
            try:
                self.sock.sendall(frame)
                return True
            except OSError:
                self.alive = False
                return False

    def send_json(self, obj) -> bool:
        body = json.dumps(obj, ensure_ascii=False, default=str).encode("utf-8")
        return self.send_frame(0x1, body)

    def push_overview(self, reason: str) -> bool:
        try:
            data = overview_payload(parse_qs(self.params))
        except Exception:
            traceback.print_exc()
            return False
        return self.send_json({
            "type": "overview",
            "reason": reason,
            "params": self.params,
            "data": data,
        })


class WSHub:
    """Tracks live clients and fans fresh data out to each one."""

    def __init__(self):
        self._clients: set[WSClient] = set()
        self._lock = threading.Lock()

    def add(self, client: WSClient) -> None:
        with self._lock:
            self._clients.add(client)

    def remove(self, client: WSClient) -> None:
        with self._lock:
            self._clients.discard(client)

    def _snapshot(self) -> list[WSClient]:
        with self._lock:
            return list(self._clients)

    def broadcast(self, obj: dict) -> None:
        for client in self._snapshot():
            if not client.send_json(obj):
                self.remove(client)

    def broadcast_overview(self, reason: str = "scan") -> None:
        for client in self._snapshot():
            if not client.push_overview(reason):
                self.remove(client)

    def heartbeat(self, seconds: int = 25) -> None:
        while True:
            time.sleep(seconds)
            for client in self._snapshot():
                if not client.send_frame(0x9):  # ping
                    self.remove(client)


HUB = WSHub()


def run_scan(verbose: bool = False) -> dict:
    """Scan every source, then push the new numbers to live dashboards."""
    HUB.broadcast({"type": "scan", "state": "started"})
    try:
        summary = scan(verbose=verbose)
    except Exception:
        HUB.broadcast({"type": "scan", "state": "error"})
        raise
    LAST_SCAN["at"] = now_ms()
    LAST_SCAN["summary"] = summary
    HUB.broadcast({"type": "scan", "state": "finished"})
    HUB.broadcast_overview("scan")
    return summary


class Handler(BaseHTTPRequestHandler):
    server_version = f"AIUsageTracker/{VERSION}"
    protocol_version = "HTTP/1.1"  # required for the websocket upgrade

    def log_message(self, fmt, *args):  # quieter console
        path = args[0] if args else ""
        if "/api/" in path or "/ws" in path:
            return
        super().log_message(fmt, *args)

    # ---------------------------------------------------------------- helpers
    def _send(self, status: int, body: bytes, ctype: str,
              extra: dict | None = None) -> None:
        self.send_response(status)
        if status != 204:
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if status == 204:
            return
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
            if path == "/ws":
                return self._ws(parsed.query)
            if path == "/api/health":
                return self._json(self._health())
            if path == "/api/overview":
                return self._json(overview_payload(q))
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
                summary = run_scan(verbose=False)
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

    # ---------------------------------------------------------------- websocket
    def _ws(self, query: str) -> None:
        if (self.headers.get("Upgrade") or "").lower() != "websocket":
            return self._error(400, "expected websocket upgrade")
        key = self.headers.get("Sec-WebSocket-Key")
        if not key:
            return self._error(400, "missing Sec-WebSocket-Key")
        accept = base64.b64encode(
            hashlib.sha1((key + WS_GUID).encode("ascii")).digest()).decode("ascii")
        self.close_connection = True
        self.send_response(101, "Switching Protocols")
        self.send_header("Upgrade", "websocket")
        self.send_header("Connection", "Upgrade")
        self.send_header("Sec-WebSocket-Accept", accept)
        self.end_headers()

        sock = self.connection
        client = WSClient(sock, query)
        HUB.add(client)
        client.send_json({"type": "hello", "version": VERSION, "params": query})
        client.push_overview("connect")
        message, message_op = b"", 0
        try:
            while client.alive:
                fin, opcode, payload = _ws_frame_in(self.rfile)
                if opcode == 0x8:  # close
                    client.send_frame(0x8, payload)
                    break
                if opcode == 0x9:  # ping
                    client.send_frame(0xA, payload)
                    continue
                if opcode == 0xA:  # pong
                    continue
                if opcode in (0x1, 0x2):
                    message, message_op = payload, opcode
                elif opcode == 0x0:
                    message += payload
                else:
                    continue
                if not fin:
                    continue
                if message_op == 0x1:
                    self._ws_message(client, message)
                message, message_op = b"", 0
        except (ConnectionError, OSError, struct.error):
            pass
        finally:
            client.alive = False
            HUB.remove(client)
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                sock.close()
            except OSError:
                pass

    @staticmethod
    def _ws_message(client: WSClient, payload: bytes) -> None:
        try:
            msg = json.loads(payload.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return
        if not isinstance(msg, dict):
            return
        if msg.get("type") == "filters":
            client.params = str(msg.get("params") or "")
            client.push_overview("filters")
        elif msg.get("type") == "ping":
            client.send_json({"type": "pong"})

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
                run_scan(verbose=False)
            except Exception:
                traceback.print_exc()
            finally:
                SCAN_LOCK.release()


def _watch_triggered_scan() -> None:
    """Fired by WatchManager the moment a tracked tool's store changes.
    Skips (rather than queues) if a scan is already running — the watcher's
    own debouncer will fire again if more changes land meanwhile."""
    if not SCAN_LOCK.acquire(blocking=False):
        return
    try:
        run_scan(verbose=False)
    except Exception:
        traceback.print_exc()
    finally:
        SCAN_LOCK.release()


def serve(host: str = "127.0.0.1", port: int = 8787,
          auto: bool = True, interval: int = 300,
          open_browser: bool = False, do_scan: bool = True) -> None:
    if do_scan:
        print("Scanning local AI tool stores ...", flush=True)
        run_scan(verbose=True)
    if auto and interval > 0:
        threading.Thread(target=_auto_scan, args=(interval,), daemon=True).start()
    threading.Thread(target=HUB.heartbeat, daemon=True).start()

    watcher = WatchManager(_watch_triggered_scan)
    n_watched = watcher.start()
    if n_watched:
        print(f"  watching {n_watched} tool store director{'y' if n_watched == 1 else 'ies'} for live updates", flush=True)
    else:
        print("  no watchable tool stores found; relying on periodic rescan", flush=True)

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
        watcher.stop()
        httpd.server_close()

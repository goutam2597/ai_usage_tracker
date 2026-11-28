"""Core: paths, schema, pricing, and queries for the AI usage tracker."""
from __future__ import annotations

import datetime as dt
import json
import os
import sqlite3
import time
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = APP_DIR / "data"
DB_PATH = DATA_DIR / "ai_usage.db"
PRICING_PATH = APP_DIR / "pricing.json"
WEB_DIR = APP_DIR / "web"

HOME = Path.home()


def now_ms() -> int:
    return int(time.time() * 1000)


def day_of(ts_ms: int) -> str:
    return dt.datetime.fromtimestamp(ts_ms / 1000).strftime("%Y-%m-%d")


def iso(ts_ms: int | None) -> str | None:
    if not ts_ms:
        return None
    return dt.datetime.fromtimestamp(ts_ms / 1000).astimezone().isoformat(timespec="seconds")


def ro_connect(path: str | Path) -> sqlite3.Connection:
    """Read-only connection that tolerates a live WAL database."""
    p = str(Path(path).resolve()).replace("\\", "/")
    con = sqlite3.connect(f"file:{p}?mode=ro", uri=True, timeout=8)
    con.row_factory = sqlite3.Row
    return con


SCHEMA = """
CREATE TABLE IF NOT EXISTS usage_event (
    id                 TEXT PRIMARY KEY,
    ts                 INTEGER NOT NULL,
    day                TEXT NOT NULL,
    tool               TEXT NOT NULL,
    provider           TEXT NOT NULL,
    model              TEXT NOT NULL,
    input_tokens       INTEGER NOT NULL DEFAULT 0,
    output_tokens      INTEGER NOT NULL DEFAULT 0,
    reasoning_tokens   INTEGER NOT NULL DEFAULT 0,
    cache_read_tokens  INTEGER NOT NULL DEFAULT 0,
    cache_write_tokens INTEGER NOT NULL DEFAULT 0,
    cost_usd           REAL NOT NULL DEFAULT 0,
    cost_source        TEXT NOT NULL DEFAULT 'unknown',
    session_id         TEXT,
    project            TEXT,
    request_id         TEXT,
    source             TEXT NOT NULL,
    meta               TEXT
);
CREATE INDEX IF NOT EXISTS idx_ev_ts     ON usage_event(ts);
CREATE INDEX IF NOT EXISTS idx_ev_day    ON usage_event(day);
CREATE INDEX IF NOT EXISTS idx_ev_tool   ON usage_event(tool);
CREATE INDEX IF NOT EXISTS idx_ev_model  ON usage_event(model);
CREATE INDEX IF NOT EXISTS idx_ev_source ON usage_event(source);
CREATE INDEX IF NOT EXISTS idx_ev_sess   ON usage_event(session_id);

CREATE TABLE IF NOT EXISTS source_state (
    key        TEXT PRIMARY KEY,
    tool       TEXT NOT NULL,
    kind       TEXT NOT NULL,
    path       TEXT,
    status     TEXT NOT NULL,
    message    TEXT,
    events     INTEGER NOT NULL DEFAULT 0,
    sessions   INTEGER NOT NULL DEFAULT 0,
    bytes      INTEGER NOT NULL DEFAULT 0,
    last_scan  INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS tool_inventory (
    id            TEXT PRIMARY KEY,
    name          TEXT NOT NULL,
    provider      TEXT,
    category      TEXT NOT NULL,
    status        TEXT NOT NULL,
    events        INTEGER NOT NULL DEFAULT 0,
    note          TEXT,
    paths         TEXT,
    files         INTEGER NOT NULL DEFAULT 0,
    bytes         INTEGER NOT NULL DEFAULT 0,
    last_activity INTEGER,
    last_scan     INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS meta (
    k TEXT PRIMARY KEY,
    v TEXT
);
"""

TOKEN_COLS = ("input_tokens", "output_tokens", "reasoning_tokens",
              "cache_read_tokens", "cache_write_tokens")


def connect() -> sqlite3.Connection:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(DB_PATH, timeout=30)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA synchronous=NORMAL")
    con.executescript(SCHEMA)
    return con


def set_meta(con: sqlite3.Connection, key: str, value) -> None:
    con.execute("INSERT OR REPLACE INTO meta(k, v) VALUES (?, ?)",
                (key, json.dumps(value) if not isinstance(value, str) else value))


def get_meta(con: sqlite3.Connection) -> dict:
    out = {}
    for row in con.execute("SELECT k, v FROM meta"):
        try:
            out[row["k"]] = json.loads(row["v"])
        except Exception:
            out[row["k"]] = row["v"]
    return out


# --------------------------------------------------------------------------- pricing

class Pricing:
    def __init__(self, path: Path = PRICING_PATH):
        self.as_of = "unknown"
        self.rules: list[dict] = []
        self.free_markers: list[str] = []
        self.local_markers: list[str] = []
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
            self.as_of = data.get("as_of", "unknown")
            self.rules = data.get("rules", [])
            self.free_markers = [m.lower() for m in data.get("free_markers", [])]
            self.local_markers = [m.lower() for m in data.get("local_markers", [])]
        except Exception as exc:  # pricing is optional, never fatal
            self.rules = []
            self.as_of = f"unavailable ({exc})"

    def lookup(self, model: str) -> dict | None:
        m = (model or "").lower()
        for rule in self.rules:
            for pat in rule.get("match", []):
                if pat.lower() in m:
                    return rule
        return None

    def is_free(self, model: str) -> bool:
        m = (model or "").lower()
        return any(k in m for k in self.free_markers)

    def is_local(self, model: str) -> bool:
        m = (model or "").lower()
        return any(k in m for k in self.local_markers)

    def estimate(self, model: str, inp: int, out: int, reasoning: int,
                 cache_read: int, cache_write: int) -> tuple[float | None, str]:
        """Return (cost_usd, cost_source). cost_source is estimated/none."""
        if self.is_free(model) or self.is_local(model):
            return 0.0, "estimated"
        rule = self.lookup(model)
        if not rule:
            return None, "none"
        unit = float(rule.get("unit", 1_000_000))
        cost = (
            inp * float(rule.get("input", 0))
            + (out + reasoning) * float(rule.get("output", 0))
            + cache_read * float(rule.get("cache_read", 0))
            + cache_write * float(rule.get("cache_write", 0))
        ) / unit
        return round(cost, 8), "estimated"


# --------------------------------------------------------------------------- ingest

EVENT_FIELDS = ("id", "ts", "day", "tool", "provider", "model",
                "input_tokens", "output_tokens", "reasoning_tokens",
                "cache_read_tokens", "cache_write_tokens",
                "cost_usd", "cost_source", "session_id", "project",
                "request_id", "source", "meta")


def make_event(**kw) -> dict:
    """Normalize an event dict; ts is epoch-ms."""
    ev = {k: kw.get(k) for k in EVENT_FIELDS}
    ev["ts"] = int(ev["ts"] or 0)
    ev["day"] = day_of(ev["ts"]) if ev["ts"] else day_of(now_ms())
    for col in TOKEN_COLS:
        ev[col] = int(ev[col] or 0)
    ev["cost_usd"] = float(ev["cost_usd"] or 0.0)
    ev["cost_source"] = ev.get("cost_source") or "unknown"
    ev["tool"] = ev.get("tool") or "Unknown"
    ev["provider"] = ev.get("provider") or "Unknown"
    ev["model"] = ev.get("model") or "unknown"
    if not ev.get("id"):
        ev["id"] = f"{ev['source']}:{ev['session_id']}:{ev['request_id'] or ev['ts']}"
    if not ev.get("request_id"):
        ev["request_id"] = ev["id"]
    return ev


def replace_source(con: sqlite3.Connection, source_key: str, events: list[dict],
                   state: dict) -> int:
    con.execute("DELETE FROM usage_event WHERE source = ?", (source_key,))
    if events:
        con.executemany(
            f"INSERT OR REPLACE INTO usage_event ({','.join(EVENT_FIELDS)}) "
            f"VALUES ({','.join('?' * len(EVENT_FIELDS))})",
            [tuple(e.get(f) for f in EVENT_FIELDS) for e in events],
        )
    con.execute(
        "INSERT OR REPLACE INTO source_state "
        "(key, tool, kind, path, status, message, events, sessions, bytes, last_scan) "
        "VALUES (?,?,?,?,?,?,?,?,?,?)",
        (source_key, state.get("tool", "?"), state.get("kind", "?"),
         state.get("path", ""), state.get("status", "ok"), state.get("message", ""),
         len(events), int(state.get("sessions", 0)), int(state.get("bytes", 0)), now_ms()),
    )
    con.commit()
    return len(events)


# --------------------------------------------------------------------------- queries

def _filters(args: dict) -> tuple[str, list]:
    where = ["ts >= ?", "ts <= ?"]
    params: list = [int(args["from_ts"]), int(args["to_ts"])]
    for col in ("tool", "provider", "model"):
        val = (args.get(col) or "").strip()
        if val and val != "all":
            where.append(f"{col} = ?")
            params.append(val)
    return " AND ".join(where), params


def overview(con: sqlite3.Connection, args: dict) -> dict:
    where, params = _filters(args)

    def one(sql, extra=()):
        row = con.execute(sql, tuple(params) + tuple(extra)).fetchone()
        return dict(row) if row else {}

    totals = one(f"""
        SELECT COUNT(*) events,
               COALESCE(SUM(input_tokens),0) input,
               COALESCE(SUM(output_tokens),0) output,
               COALESCE(SUM(reasoning_tokens),0) reasoning,
               COALESCE(SUM(cache_read_tokens),0) cache_read,
               COALESCE(SUM(cache_write_tokens),0) cache_write,
               COALESCE(SUM(cost_usd),0) cost,
               COALESCE(SUM(CASE WHEN cost_source = 'reported' THEN cost_usd ELSE 0 END),0) reported_cost,
               COALESCE(SUM(CASE WHEN cost_source = 'estimated' THEN cost_usd ELSE 0 END),0) estimated_cost,
               SUM(CASE WHEN cost_source IN ('reported','estimated') THEN 1 ELSE 0 END) cost_events,
               SUM(CASE WHEN cost_source = 'reported' THEN 1 ELSE 0 END) reported_events,
               SUM(CASE WHEN cost_source = 'included' THEN 1 ELSE 0 END) included_events
        FROM usage_event WHERE {where}
    """)
    for k in ("events", "input", "output", "reasoning", "cache_read",
              "cache_write", "cost_events", "reported_events", "included_events"):
        totals[k] = int(totals.get(k) or 0)
    totals["reported_cost"] = round(float(totals.get("reported_cost") or 0), 6)
    totals["estimated_cost"] = round(float(totals.get("estimated_cost") or 0), 6)
    totals["cost"] = round(float(totals.get("cost") or 0), 6)
    totals["tokens"] = (totals["input"] + totals["output"] + totals["reasoning"]
                        + totals["cache_read"] + totals["cache_write"])

    def grouped(col):
        rows = con.execute(f"""
            SELECT {col} AS name, COUNT(*) events,
                   COALESCE(SUM(input_tokens),0) input,
                   COALESCE(SUM(output_tokens),0) output,
                   COALESCE(SUM(reasoning_tokens),0) reasoning,
                   COALESCE(SUM(cache_read_tokens),0) cache_read,
                   COALESCE(SUM(cache_write_tokens),0) cache_write,
                   COALESCE(SUM(cost_usd),0) cost,
                   MAX(ts) last_ts,
                   SUM(CASE WHEN cost_source IN ('reported','estimated') THEN 1 ELSE 0 END) cost_events
            FROM usage_event WHERE {where}
            GROUP BY {col} ORDER BY cost DESC, events DESC
        """, params).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["cost"] = round(float(d["cost"] or 0), 6)
            d["tokens"] = (d["input"] + d["output"] + d["reasoning"]
                           + d["cache_read"] + d["cache_write"])
            d["last"] = iso(d.pop("last_ts"))
            out.append(d)
        return out

    series = [dict(r) for r in con.execute(f"""
        SELECT day, tool, COUNT(*) events,
               SUM(input_tokens) input, SUM(output_tokens) output,
               SUM(reasoning_tokens) reasoning, SUM(cache_read_tokens) cache_read,
               SUM(cache_write_tokens) cache_write, SUM(cost_usd) cost
        FROM usage_event WHERE {where}
        GROUP BY day, tool ORDER BY day ASC
    """, params).fetchall()]

    heat = [dict(r) for r in con.execute(f"""
        SELECT day, COUNT(*) events,
               SUM(input_tokens + output_tokens + reasoning_tokens
                   + cache_read_tokens + cache_write_tokens) tokens,
               SUM(cost_usd) cost
        FROM usage_event WHERE {where} GROUP BY day ORDER BY day ASC
    """, params).fetchall()]

    by_model = con.execute(f"""
        SELECT model, provider, COUNT(*) events,
               COUNT(DISTINCT tool) tool_count,
               GROUP_CONCAT(DISTINCT tool) tools,
               SUM(input_tokens) input, SUM(output_tokens) output,
               SUM(reasoning_tokens) reasoning, SUM(cache_read_tokens) cache_read,
               SUM(cache_write_tokens) cache_write, SUM(cost_usd) cost,
               SUM(CASE WHEN cost_source IN ('reported','estimated') THEN 1 ELSE 0 END) cost_events,
               MAX(ts) last_ts
        FROM usage_event WHERE {where}
        GROUP BY model, provider ORDER BY cost DESC, events DESC
    """, params).fetchall()
    models = []
    for r in by_model:
        d = dict(r)
        d["cost"] = round(float(d["cost"] or 0), 6)
        d["tokens"] = (d["input"] + d["output"] + d["reasoning"]
                       + d["cache_read"] + d["cache_write"])
        d["last"] = iso(d.pop("last_ts"))
        models.append(d)

    recent = [dict(r) for r in con.execute(f"""
        SELECT id, ts, day, tool, provider, model, input_tokens, output_tokens,
               reasoning_tokens, cache_read_tokens, cache_write_tokens,
               cost_usd, cost_source, session_id, project
        FROM usage_event WHERE {where} ORDER BY ts DESC LIMIT 25
    """, params).fetchall()]

    facets = {
        "tools": [r[0] for r in con.execute("SELECT DISTINCT tool FROM usage_event ORDER BY 1")],
        "providers": [r[0] for r in con.execute("SELECT DISTINCT provider FROM usage_event ORDER BY 1")],
        "models": [r[0] for r in con.execute("SELECT DISTINCT model FROM usage_event ORDER BY 1")],
    }

    sources = [dict(r) for r in con.execute(
        "SELECT * FROM source_state ORDER BY events DESC, tool ASC").fetchall()]
    for s in sources:
        s["last_scan"] = iso(s.get("last_scan"))

    inventory = []
    for r in con.execute(
            "SELECT id, name, provider, category, status, events, note, paths, "
            "files, bytes, last_activity FROM tool_inventory "
            "WHERE status <> 'not-installed' "
            "ORDER BY CASE status WHEN 'tracked' THEN 0 WHEN 'partial' THEN 1 ELSE 2 END, "
            "last_activity DESC").fetchall():
        d = dict(r)
        d["last_activity"] = iso(d.get("last_activity"))
        inventory.append(d)

    meta = get_meta(con)
    return {
        "range": {"from": args.get("from"), "to": args.get("to")},
        "totals": totals,
        "by_tool": grouped("tool"),
        "by_provider": grouped("provider"),
        "by_model": models,
        "series": series,
        "heatmap": heat,
        "recent": recent,
        "facets": facets,
        "sources": sources,
        "inventory": inventory,
        "meta": meta,
    }


def sessions(con: sqlite3.Connection, args: dict, limit: int = 100) -> list[dict]:
    where, params = _filters(args)
    rows = con.execute(f"""
        SELECT session_id, tool, COUNT(*) events,
               MIN(ts) start_ts, MAX(ts) end_ts,
               SUM(input_tokens + output_tokens + reasoning_tokens
                   + cache_read_tokens + cache_write_tokens) tokens,
               SUM(cost_usd) cost,
               GROUP_CONCAT(DISTINCT model) models,
               GROUP_CONCAT(DISTINCT cost_source) cost_sources,
               MAX(project) project
        FROM usage_event
        WHERE {where} AND session_id IS NOT NULL AND session_id <> ''
        GROUP BY session_id, tool
        ORDER BY end_ts DESC LIMIT ?
    """, params + [limit]).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["start"] = iso(d.pop("start_ts"))
        d["end"] = iso(d.pop("end_ts"))
        d["cost"] = round(float(d["cost"] or 0), 6)
        out.append(d)
    return out


def events(con: sqlite3.Connection, args: dict, limit: int = 200,
           offset: int = 0) -> list[dict]:
    where, params = _filters(args)
    rows = con.execute(f"""
        SELECT id, ts, day, tool, provider, model, input_tokens, output_tokens,
               reasoning_tokens, cache_read_tokens, cache_write_tokens,
               cost_usd, cost_source, session_id, project
        FROM usage_event WHERE {where}
        ORDER BY ts DESC LIMIT ? OFFSET ?
    """, params + [limit, offset]).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["ts_iso"] = iso(d["ts"])
        out.append(d)
    return out


def export_rows(con: sqlite3.Connection, args: dict):
    where, params = _filters(args)
    cur = con.execute(f"""
        SELECT ts, day, tool, provider, model, input_tokens, output_tokens,
               reasoning_tokens, cache_read_tokens, cache_write_tokens,
               cost_usd, cost_source, session_id, project
        FROM usage_event WHERE {where} ORDER BY ts ASC
    """, params)
    yield [c[0] for c in cur.description]
    for row in cur:
        r = dict(row)
        r["ts"] = iso(r["ts"])
        yield [r[c] for c in [d[0] for d in cur.description]]

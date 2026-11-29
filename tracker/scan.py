"""Scan orchestration: run every collector, replace its slice of the DB."""
from __future__ import annotations

import sys
import time

from .collectors import COLLECTORS
from .core import DB_PATH, PRICING_PATH, connect, iso, now_ms, replace_source, set_meta
from .registry import refresh_inventory

SOURCE_KEYS = {
    "collect_opencode": "opencode",
    "collect_claude_code": "claude-code",
    "collect_kilo": "kilo",
    "collect_copilot": "copilot",
    "collect_codex": "codex",
    "collect_antigravity": "antigravity",
    "collect_cline": "cline",
    "collect_zcode": "zcode",
    "collect_deepai": "deepai",
    "collect_omniroute": "omniroute",
    "collect_vibe": "vibe",
}


def scan(verbose: bool = True) -> dict:
    started = time.time()
    con = connect()
    summary = {"sources": [], "events": 0, "errors": 0, "seconds": 0.0}

    for fn in COLLECTORS:
        name = fn.__name__
        key = SOURCE_KEYS.get(name, name.replace("collect_", ""))
        t0 = time.time()
        try:
            events, state = fn()
        except Exception as exc:  # collector bug must not stop the scan
            events = []
            state = {
                "tool": key, "kind": "unknown", "path": "",
                "status": "error",
                "message": f"{type(exc).__name__}: {exc}",
            }
        n = replace_source(con, key, events, state)
        summary["events"] += n
        if state.get("status") == "error":
            summary["errors"] += 1
        summary["sources"].append({
            "key": key,
            "tool": state.get("tool", key),
            "status": state.get("status", "ok"),
            "events": n,
            "message": state.get("message", ""),
            "seconds": round(time.time() - t0, 2),
        })
        if verbose:
            flag = {"ok": "ok  ", "partial": "part", "empty": "none",
                    "missing": "none", "error": "ERR "}.get(state.get("status"), "?   ")
            print(f"  [{flag}] {state.get('tool', key):<14} {n:>6,} events  "
                  f"{round(time.time() - t0, 2):>5.2f}s  {state.get('message','')}",
                  flush=True)

    inv = refresh_inventory(con)
    summary["tools_found"] = inv["found"]
    summary["tools_tracked"] = inv["tracked"]
    if verbose:
        print(f"\n  inventory: {inv['found']} AI tools found on this PC "
              f"({inv['tracked']} tracked, {inv['known'] - inv['found']} known but not installed)", flush=True)

    row = con.execute("""
        SELECT COUNT(*) n, COALESCE(SUM(cost_usd),0) c,
               COALESCE(SUM(input_tokens + output_tokens + reasoning_tokens
                            + cache_read_tokens + cache_write_tokens), 0) t
        FROM usage_event
    """).fetchone()
    total, cost, tokens = row["n"], row["c"], row["t"]
    set_meta(con, "tools_found", inv["found"])
    set_meta(con, "tools_tracked", inv["tracked"])
    set_meta(con, "tools_known", inv["known"])
    set_meta(con, "last_scan", iso(now_ms()))
    set_meta(con, "last_scan_ms", now_ms())
    set_meta(con, "event_count", total)
    set_meta(con, "total_cost", round(float(cost), 6))
    set_meta(con, "pricing_as_of", _pricing_as_of())
    set_meta(con, "db_path", str(DB_PATH))
    con.commit()
    con.close()

    summary["seconds"] = round(time.time() - started, 2)
    summary["total_events"] = total
    summary["total_cost"] = round(float(cost), 6)
    summary["total_tokens"] = int(tokens)
    if verbose:
        print(f"\n  {total:,} events  |  ${float(cost):,.2f} tracked  |  "
              f"{summary['seconds']}s  |  {DB_PATH}", flush=True)
    return summary


def _pricing_as_of() -> str:
    try:
        import json
        return json.loads(PRICING_PATH.read_text(encoding="utf-8")).get("as_of", "unknown")
    except Exception:
        return "unknown"

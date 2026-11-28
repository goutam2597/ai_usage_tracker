"""Collectors: read each tool's local store and normalize to usage events.

Every collector is read-only and defensive: a missing/locked/corrupt store
becomes a source row with a status, never a crash.
"""
from __future__ import annotations

import datetime as dt
import glob
import json
import os
import re
import sqlite3
from pathlib import Path

from .core import HOME, Pricing, iso, make_event, now_ms, ro_connect

PRICING = Pricing()

# --------------------------------------------------------------------------- helpers

PROVIDER_MAP = {
    "opencode": "OpenCode Zen",
    "anthropic": "Anthropic",
    "openai": "OpenAI",
    "google": "Google",
    "zai": "Z.ai",
    "z-ai": "Z.ai",
    "deepseek": "DeepSeek",
    "xai": "xAI",
    "minimax": "MiniMax",
    "moonshot": "Moonshot",
    "moonshotai": "Moonshot",
    "qwen": "Alibaba",
    "alibaba": "Alibaba",
    "mistral": "Mistral",
    "meta": "Meta",
    "meta-llama": "Meta",
    "nvidia": "NVIDIA",
    "nvdia": "NVIDIA",
    "modal": "Modal",
    "modalqw": "Modal",
    "cloudflare-workers-ai": "Cloudflare",
    "cloudflare": "Cloudflare",
    "siliconflow": "SiliconFlow",
    "tinfoil": "Tinfoil",
    "merge-gateway": "Merge Gateway",
    "kilo": "Kilo Gateway",
    "db": "Databricks",
    "openrouter": "OpenRouter",
    "github": "GitHub",
    "deepai": "DeepAI",
    "kiro": "Kiro",
    "zai-org": "Z.ai",
    "deepseek-ai": "DeepSeek",
    "agy-cli": "Google",
    "stealth": "Stealth",
    "sensenova": "SenseNova",
    "seekai": "SeekAI",
    "hf": "HuggingFace",
    "huggingface": "HuggingFace",
    "gitlab": "GitLab",
    "cerebras": "Cerebras",
    "groq": "Groq",
    "togetherai": "Together",
    "together": "Together",
    "fireworks": "Fireworks",
    "azure": "Azure",
    "aws": "AWS Bedrock",
    "bedrock": "AWS Bedrock",
    "vertex": "Google Vertex",
}


def provider_from_id(pid: str | None, default: str = "Other") -> str:
    if not pid:
        return default
    return PROVIDER_MAP.get(str(pid).lower().strip(), str(pid))


def provider_from_model(model: str, default: str = "Gateway") -> str:
    m = (model or "").lower()
    checks = [
        (("claude", "sonnet", "opus", "haiku"), "Anthropic"),
        (("glm", "zai", "z-ai"), "Z.ai"),
        (("gemini", "gemma"), "Google"),
        (("gpt", "o1", "o3", "o4", "codex", "davinci"), "OpenAI"),
        (("kimi", "moonshot"), "Moonshot"),
        (("deepseek",), "DeepSeek"),
        (("qwen", "qwq"), "Alibaba"),
        (("grok",), "xAI"),
        (("minimax",), "MiniMax"),
        (("mistral", "magistral", "devstral"), "Mistral"),
        (("llama",), "Meta"),
        (("command-r", "cohere"), "Cohere"),
        (("phi-",), "Microsoft"),
    ]
    for keys, name in checks:
        if any(k in m for k in keys):
            return name
    return default


def parse_iso(value) -> int:
    if not value:
        return 0
    if isinstance(value, (int, float)):
        return int(value if value > 1e12 else value * 1000)
    s = str(value).strip().replace("Z", "+00:00")
    try:
        return int(dt.datetime.fromisoformat(s).timestamp() * 1000)
    except Exception:
        try:
            return int(dt.datetime.strptime(s[:19], "%Y-%m-%dT%H:%M:%S").timestamp() * 1000)
        except Exception:
            return 0


def _dir_size(path: Path) -> int:
    total = 0
    try:
        for root, _dirs, files in os.walk(path):
            for f in files:
                try:
                    total += os.path.getsize(os.path.join(root, f))
                except OSError:
                    pass
    except OSError:
        pass
    return total


# --------------------------------------------------------------------------- OpenCode / Kilo

def _collect_opencode_like(tool: str, source_key: str, db_path: Path,
                           provider_default: str) -> tuple[list[dict], dict]:
    if not db_path.exists():
        return [], {"tool": tool, "kind": "sqlite", "path": str(db_path),
                    "status": "missing", "message": "database not found"}

    events: list[dict] = []
    sessions: set[str] = set()
    try:
        con = ro_connect(db_path)
        rows = con.execute("""
            SELECT m.id, m.session_id, m.time_created, m.data,
                   s.directory, s.title
            FROM message m
            LEFT JOIN session s ON s.id = m.session_id
            ORDER BY m.time_created ASC
        """).fetchall()
        con.close()
    except Exception as exc:
        return [], {"tool": tool, "kind": "sqlite", "path": str(db_path),
                    "status": "error", "message": f"{type(exc).__name__}: {exc}"}

    for row in rows:
        try:
            data = json.loads(row["data"])
        except Exception:
            continue
        if data.get("role") != "assistant":
            continue
        tokens = data.get("tokens") or {}
        inp = int(tokens.get("input") or 0)
        out = int(tokens.get("output") or 0)
        reason = int(tokens.get("reasoning") or 0)
        cache = tokens.get("cache") or {}
        cread = int(cache.get("read") or 0)
        cwrite = int(cache.get("write") or 0)
        if not any((inp, out, reason, cread, cwrite)):
            continue

        model = str(data.get("modelID") or "unknown")
        provider = provider_from_id(data.get("providerID"), provider_default)
        cost = float(data.get("cost") or 0)
        cost_source = "reported" if "cost" in data else "unknown"
        if cost_source != "reported":
            est, src = PRICING.estimate(model, inp, out, reason, cread, cwrite)
            cost, cost_source = (est or 0.0), src

        sid = row["session_id"] or ""
        sessions.add(sid)
        events.append(make_event(
            id=f"{source_key}:{row['id']}",
            ts=int(row["time_created"] or 0),
            tool=tool, provider=provider, model=model,
            input_tokens=inp, output_tokens=out, reasoning_tokens=reason,
            cache_read_tokens=cread, cache_write_tokens=cwrite,
            cost_usd=cost, cost_source=cost_source,
            session_id=sid,
            project=(row["directory"] or "").replace("\\", "/"),
            request_id=row["id"], source=source_key,
            meta=json.dumps({"title": row["title"], "variant": data.get("variant")}),
        ))

    return events, {
        "tool": tool, "kind": "sqlite", "path": str(db_path), "status": "ok",
        "message": f"{len(events):,} assistant messages",
        "sessions": len(sessions), "bytes": db_path.stat().st_size,
    }


def collect_opencode():
    return _collect_opencode_like(
        "OpenCode", "opencode",
        HOME / ".local" / "share" / "opencode" / "opencode.db", "OpenCode Zen")


def collect_kilo():
    return _collect_opencode_like(
        "Kilo Code", "kilo",
        HOME / ".local" / "share" / "kilo" / "kilo.db", "Kilo Gateway")


# --------------------------------------------------------------------------- Claude Code

CLAUDE_COST_WEIGHT = {"in": 1.0, "out": 1.0, "read": 0.1, "write": 1.25}


def _claude_usage_total(ev: dict) -> int:
    return sum(ev[c] for c in ("input_tokens", "output_tokens", "reasoning_tokens",
                               "cache_read_tokens", "cache_write_tokens"))


def _claude_weight(ev: dict) -> float:
    return max(
        1.0,
        ev["input_tokens"] * CLAUDE_COST_WEIGHT["in"]
        + (ev["output_tokens"] + ev["reasoning_tokens"]) * CLAUDE_COST_WEIGHT["out"]
        + ev["cache_read_tokens"] * CLAUDE_COST_WEIGHT["read"]
        + ev["cache_write_tokens"] * CLAUDE_COST_WEIGHT["write"],
    )


def collect_claude_code():
    root = HOME / ".claude" / "projects"
    source_key, tool = "claude-code", "Claude Code"
    if not root.exists():
        return [], {"tool": tool, "kind": "jsonl", "path": str(root),
                    "status": "missing", "message": "~/.claude/projects not found"}

    files = sorted(glob.glob(str(root / "**" / "*.jsonl"), recursive=True))
    by_mid: dict[str, dict] = {}
    session_cost: dict[str, float] = {}
    session_mids: dict[str, set[str]] = {}
    session_first: dict[str, int] = {}
    session_last: dict[str, int] = {}
    bytes_read = 0

    for path in files:
        try:
            bytes_read += os.path.getsize(path)
            with open(path, "r", encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    if '"usage"' not in line and '"cost-state"' not in line:
                        continue
                    try:
                        obj = json.loads(line)
                    except Exception:
                        continue

                    if obj.get("type") == "cost-state":
                        sid = obj.get("sessionId") or ""
                        total = float(obj.get("totalCostUSD") or 0)
                        if total > session_cost.get(sid, 0.0):
                            session_cost[sid] = total
                        continue

                    msg = obj.get("message") or {}
                    usage = msg.get("usage") or {}
                    model = msg.get("model") or ""
                    if not usage or not model or model == "<synthetic>":
                        continue

                    inp = int(usage.get("input_tokens") or 0)
                    out = int(usage.get("output_tokens") or 0)
                    detail = usage.get("output_tokens_details") or {}
                    # Anthropic thinking tokens are a subset of output_tokens;
                    # keep them out of the columns so nothing is counted twice.
                    reason = int(detail.get("thinking_tokens") or 0)
                    cread = int(usage.get("cache_read_input_tokens") or 0)
                    cwrite = int(usage.get("cache_creation_input_tokens") or 0)
                    if not any((inp, out, reason, cread, cwrite)):
                        continue
                    reason = 0

                    sid = obj.get("sessionId") or Path(path).stem
                    mid = msg.get("id") or obj.get("uuid") or obj.get("requestId")
                    if not mid:
                        continue
                    ts = parse_iso(obj.get("timestamp"))
                    session_mids.setdefault(sid, set()).add(mid)
                    if ts:
                        session_first[sid] = min(session_first.get(sid, ts), ts)
                        session_last[sid] = max(session_last.get(sid, ts), ts)

                    ev = make_event(
                        id=f"{source_key}:{sid}:{mid}",
                        ts=ts,
                        tool=tool,
                        provider=provider_from_model(model, "Gateway"),
                        model=model,
                        input_tokens=inp, output_tokens=out, reasoning_tokens=reason,
                        cache_read_tokens=cread, cache_write_tokens=cwrite,
                        cost_usd=0.0, cost_source="none",
                        session_id=sid,
                        project=str(obj.get("cwd") or "").replace("\\", "/"),
                        request_id=str(mid), source=source_key,
                        meta=json.dumps({
                            "branch": obj.get("gitBranch"),
                            "sidechain": bool(obj.get("isSidechain")),
                            "version": obj.get("version"),
                        }),
                    )
                    # Claude Code appends a line per streaming snapshot for the
                    # same message, with usage growing until the final chunk.
                    # Keep the fullest snapshot, not the first (partial) one.
                    prev = by_mid.get(mid)
                    if prev is None or (_claude_usage_total(ev), ev["ts"]) >= (
                            _claude_usage_total(prev), prev["ts"]):
                        by_mid[mid] = ev
        except Exception:
            continue

    # A resumed conversation is written as a new transcript that contains the
    # earlier transcript's messages (same message IDs) and a cumulative
    # cost-state. Fold the earlier prefix into the continuation so tokens and
    # reported dollars are not counted twice.
    dupes: dict[str, str] = {}
    for a, amids in session_mids.items():
        if len(amids) < 5:
            continue
        for b, bmids in session_mids.items():
            if a == b or len(bmids) <= len(amids):
                continue
            inter = len(amids & bmids)
            if inter < int(0.9 * len(amids)):
                continue
            af, al = session_first.get(a, 0), session_last.get(a, 0)
            bf, bl = session_first.get(b, 0), session_last.get(b, 0)
            if not (af and bf and bf <= af and bl >= al):
                continue
            # Never drop a reported total that the continuation does not cover.
            if session_cost.get(b, 0.0) < session_cost.get(a, 0.0):
                continue
            dupes[a] = b
            break

    def _root_session(sid: str) -> str:
        seen: set[str] = set()
        while sid in dupes and sid not in seen:
            seen.add(sid)
            sid = dupes[sid]
        return sid

    events: list[dict] = []
    for ev in by_mid.values():
        sid = _root_session(ev["session_id"])
        if sid != ev["session_id"]:
            ev["session_id"] = sid
            ev["id"] = f"{source_key}:{sid}:{ev['request_id']}"
        events.append(ev)

    for dup in dupes:
        session_cost.pop(dup, None)

    # Attribute reported session cost across that session's messages pro-rata
    # by a token-cost weight, so per-model/per-day costs stay consistent.
    by_session: dict[str, list[dict]] = {}
    for ev in events:
        by_session.setdefault(ev["session_id"], []).append(ev)

    for sid, evs in by_session.items():
        reported = session_cost.get(sid)
        if reported and reported > 0:
            total_w = sum(_claude_weight(e) for e in evs)
            for ev in evs:
                ev["cost_usd"] = round(reported * _claude_weight(ev) / total_w, 8)
                ev["cost_source"] = "reported"
        else:
            for ev in evs:
                est, src = PRICING.estimate(
                    ev["model"], ev["input_tokens"], ev["output_tokens"],
                    ev["reasoning_tokens"], ev["cache_read_tokens"],
                    ev["cache_write_tokens"])
                if est is not None:
                    ev["cost_usd"], ev["cost_source"] = est, src
                else:
                    ev["cost_source"] = "none"

    sessions = {ev["session_id"] for ev in events}
    reported_sessions = sum(1 for s in session_cost if s in by_session)
    msg = f"{len(events):,} assistant calls across {len(files)} transcripts"
    if dupes:
        msg += f"; {len(dupes)} resumed transcript(s) folded into their continuation"
    if reported_sessions:
        msg += (f"; USD cost reported by {reported_sessions} session(s), "
                f"split across messages by token weight")
    return events, {
        "tool": tool, "kind": "jsonl", "path": str(root), "status": "ok",
        "message": msg, "sessions": len(sessions), "bytes": bytes_read,
    }


# --------------------------------------------------------------------------- Copilot

def collect_copilot():
    tool, source_key = "Copilot CLI", "copilot"
    db_path = HOME / ".copilot" / "session-store.db"
    if not db_path.exists():
        return [], {"tool": tool, "kind": "sqlite", "path": str(db_path),
                    "status": "missing", "message": "session-store.db not found"}
    try:
        con = ro_connect(db_path)
        rows = con.execute("""
            SELECT e.session_id, e.model, e.input_tokens, e.output_tokens,
                   e.cache_read_tokens, e.cache_write_tokens, e.reasoning_tokens,
                   e.created_at, s.cwd
            FROM assistant_usage_events e
            LEFT JOIN sessions s ON s.id = e.session_id
            ORDER BY e.created_at ASC
        """).fetchall()
        con.close()
    except Exception as exc:
        return [], {"tool": tool, "kind": "sqlite", "path": str(db_path),
                    "status": "error", "message": f"{type(exc).__name__}: {exc}"}

    events, sessions = [], set()
    for row in rows:
        inp = int(row["input_tokens"] or 0)
        out = int(row["output_tokens"] or 0)
        cread = int(row["cache_read_tokens"] or 0)
        cwrite = int(row["cache_write_tokens"] or 0)
        reason = int(row["reasoning_tokens"] or 0)
        if not any((inp, out, cread, cwrite, reason)):
            continue
        model = row["model"] or "unknown"
        sid = row["session_id"] or ""
        sessions.add(sid)
        events.append(make_event(
            id=f"{source_key}:{sid}:{row['created_at']}:{model}:{inp}:{out}",
            ts=parse_iso(row["created_at"]),
            tool=tool, provider="GitHub", model=model,
            input_tokens=inp, output_tokens=out, reasoning_tokens=reason,
            cache_read_tokens=cread, cache_write_tokens=cwrite,
            cost_usd=0.0, cost_source="included",
            session_id=sid,
            project=str(row["cwd"] or "").replace("\\", "/"),
            request_id="", source=source_key,
            meta=json.dumps({"billing": "subscription / AI credits not exposed locally"}),
        ))
    return events, {
        "tool": tool, "kind": "sqlite", "path": str(db_path), "status": "ok",
        "message": f"{len(events):,} usage events (subscription, cost not billed per token)",
        "sessions": len(sessions), "bytes": db_path.stat().st_size,
    }


# --------------------------------------------------------------------------- Codex

def collect_codex():
    tool, source_key = "Codex CLI", "codex"
    root = HOME / ".codex"
    db_path = root / "state_5.sqlite"
    if not db_path.exists():
        return [], {"tool": tool, "kind": "sqlite", "path": str(root),
                    "status": "missing", "message": "state DB not found"}

    events, sessions = [], set()
    notes = []
    try:
        con = ro_connect(db_path)
        threads = con.execute("""
            SELECT id, rollout_path, created_at, updated_at, model, cwd, title, tokens_used
            FROM threads ORDER BY created_at ASC
        """).fetchall()
        con.close()
    except Exception as exc:
        return [], {"tool": tool, "kind": "sqlite", "path": str(db_path),
                    "status": "error", "message": f"{type(exc).__name__}: {exc}"}

    for th in threads:
        rollout = th["rollout_path"]
        if not rollout or not Path(rollout).exists():
            notes.append("thread without rollout file")
            continue
        model = th["model"] or "unknown"
        prev = (0, 0, 0, 0)
        try:
            with open(rollout, "r", encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    if '"turn_context"' in line:
                        try:
                            obj = json.loads(line)
                            model = (obj.get("payload") or {}).get("model") or model
                        except Exception:
                            pass
                    if '"token_count"' not in line:
                        continue
                    try:
                        obj = json.loads(line)
                    except Exception:
                        continue
                    payload = obj.get("payload") or {}
                    if payload.get("type") != "token_count":
                        continue
                    info = payload.get("info") or {}
                    total = info.get("total_token_usage") or {}
                    cur = (int(total.get("input_tokens") or 0),
                           int(total.get("cached_input_tokens") or 0),
                           int(total.get("output_tokens") or 0),
                           int(total.get("reasoning_output_tokens") or 0))
                    d_in = max(0, cur[0] - prev[0])
                    d_cache = max(0, cur[1] - prev[1])
                    d_out = max(0, cur[2] - prev[2])
                    d_reason = max(0, cur[3] - prev[3])
                    prev = cur
                    if not any((d_in, d_out, d_reason, d_cache)):
                        continue
                    est, src = PRICING.estimate(model, d_in, d_out, d_reason, d_cache, 0)
                    ts = parse_iso(obj.get("timestamp")) or parse_iso(th["created_at"])
                    events.append(make_event(
                        id=f"{source_key}:{th['id']}:{cur[0]}:{cur[2]}",
                        ts=ts, tool=tool,
                        provider=provider_from_model(model, "OpenAI"),
                        model=model,
                        input_tokens=d_in, output_tokens=d_out,
                        reasoning_tokens=d_reason, cache_read_tokens=d_cache,
                        cost_usd=est or 0.0, cost_source=src,
                        session_id=th["id"],
                        project=str(th["cwd"] or "").replace("\\", "/"),
                        request_id="", source=source_key,
                        meta=json.dumps({"title": th["title"]}),
                    ))
                    sessions.add(th["id"])
        except Exception:
            continue

    if not threads:
        msg = "no threads stored (Codex has no session history on this PC)"
    elif not events:
        msg = f"{len(threads)} thread(s) but no token breakdown available"
    else:
        msg = f"{len(events):,} token events from {len(sessions)} thread(s)"
    return events, {
        "tool": tool, "kind": "sqlite", "path": str(db_path),
        "status": "ok" if events else "empty", "message": msg,
        "sessions": len(sessions), "bytes": _dir_size(root),
    }


# --------------------------------------------------------------------------- Antigravity (Gemini)

def collect_antigravity():
    tool, source_key = "Antigravity", "antigravity"
    root = HOME / ".local" / "state" / "magpie-agy-bridge" / "agy-home" / "antigravity-cli" / "conversations"
    alt = HOME / ".gemini" / "antigravity" / "conversations"
    dbs = sorted(glob.glob(str(root / "*.db"))) if root.exists() else []
    if not dbs:
        dbs = sorted(glob.glob(str(alt / "*.db"))) if alt.exists() else []
    if not dbs:
        return [], {"tool": tool, "kind": "protobuf", "path": str(root),
                    "status": "missing", "message": "no Antigravity conversation stores"}

    steps = 0
    last = 0
    for db in dbs:
        try:
            con = ro_connect(db)
            steps += con.execute("SELECT COUNT(*) FROM steps").fetchone()[0]
            con.close()
            last = max(last, int(os.path.getmtime(db) * 1000))
        except Exception:
            continue

    return [], {
        "tool": tool, "kind": "protobuf", "path": str(root), "status": "partial",
        "message": (f"{len(dbs)} conversations / {steps:,} steps found, but Antigravity "
                    f"stores turn data as protobuf without token counts"),
        "sessions": len(dbs), "bytes": sum(os.path.getsize(d) for d in dbs),
    }


# --------------------------------------------------------------------------- Cline

def collect_cline():
    tool, source_key = "Cline", "cline"
    db_path = HOME / ".cline" / "data" / "db" / "sessions.db"
    if not db_path.exists():
        return [], {"tool": tool, "kind": "sqlite", "path": str(db_path),
                    "status": "missing", "message": "sessions.db not found"}
    try:
        con = ro_connect(db_path)
        n = con.execute("SELECT COUNT(*) FROM sessions").fetchone()[0]
        con.close()
    except Exception as exc:
        return [], {"tool": tool, "kind": "sqlite", "path": str(db_path),
                    "status": "error", "message": f"{type(exc).__name__}: {exc}"}
    return [], {
        "tool": tool, "kind": "sqlite", "path": str(db_path),
        "status": "ok" if n else "empty",
        "message": (f"{n} sessions stored" if n else
                    "installed, but no CLI sessions recorded (no token data)"),
        "sessions": n, "bytes": db_path.stat().st_size,
    }


# --------------------------------------------------------------------------- ZCode

def collect_zcode():
    tool, source_key = "ZCode", "zcode"
    db_path = HOME / ".zcode" / "cli" / "db" / "db.sqlite"
    if not db_path.exists():
        return [], {"tool": tool, "kind": "sqlite", "path": str(db_path),
                    "status": "missing", "message": "db.sqlite not found"}
    try:
        con = ro_connect(db_path)
        rows = con.execute("""
            SELECT mu.id, mu.session_id, mu.started_at, mu.model_id, mu.variant,
                   mu.agent, mu.input_tokens, mu.output_tokens, mu.reasoning_tokens,
                   mu.cache_creation_input_tokens, mu.cache_read_input_tokens,
                   s.directory, s.title
            FROM model_usage mu
            LEFT JOIN session s ON s.id = mu.session_id
            ORDER BY mu.started_at ASC
        """).fetchall()
        con.close()
    except Exception as exc:
        return [], {"tool": tool, "kind": "sqlite", "path": str(db_path),
                    "status": "error", "message": f"{type(exc).__name__}: {exc}"}

    events, sessions = [], set()
    for row in rows:
        inp = int(row["input_tokens"] or 0)
        out = int(row["output_tokens"] or 0)
        cread = int(row["cache_read_input_tokens"] or 0)
        cwrite = int(row["cache_creation_input_tokens"] or 0)
        # GLM usage is inclusive: cache sits inside input and reasoning inside
        # output (computed_total = input + output). Store the fresh, uncached
        # input so tokens and cost estimates count each token once.
        fresh = max(0, inp - cread - cwrite)
        if not any((fresh, out, cread, cwrite)):
            continue
        model = str(row["model_id"] or "unknown")
        if "/" in model:
            provider = provider_from_id(model.split("/", 1)[0],
                                        provider_from_model(model, "Z.ai"))
        else:
            provider = provider_from_model(model, "Z.ai")
        est, src = PRICING.estimate(model, fresh, out, 0, cread, cwrite)
        sid = row["session_id"] or ""
        sessions.add(sid)
        events.append(make_event(
            id=f"{source_key}:{row['id']}",
            ts=int(row["started_at"] or 0),
            tool=tool, provider=provider, model=model,
            input_tokens=fresh, output_tokens=out, reasoning_tokens=0,
            cache_read_tokens=cread, cache_write_tokens=cwrite,
            cost_usd=est or 0.0, cost_source=src,
            session_id=sid,
            project=str(row["directory"] or "").replace("\\", "/"),
            request_id=str(row["id"]), source=source_key,
            meta=json.dumps({"agent": row["agent"], "variant": row["variant"]}),
        ))
    skipped = len(rows) - len(events)
    msg = f"{len(events):,} model requests across {len(sessions)} sessions"
    if skipped > 0:
        msg += f" ({skipped:,} zero-token rows skipped)"
    return events, {
        "tool": tool, "kind": "sqlite", "path": str(db_path), "status": "ok",
        "message": msg, "sessions": len(sessions), "bytes": db_path.stat().st_size,
    }


# --------------------------------------------------------------------------- DeepAI Code

def collect_deepai():
    tool, source_key = "DeepAI Code", "deepai"
    root = HOME / ".deepai-code" / "userdata" / "deepai" / "pi" / "deepai" / "sessions"
    if not root.exists():
        return [], {"tool": tool, "kind": "jsonl", "path": str(root),
                    "status": "missing", "message": "session store not found"}
    files = sorted(glob.glob(str(root / "**" / "*.jsonl"), recursive=True))

    events, sessions = [], set()
    for path in files:
        sid, cwd, model, provider = "", "", "unknown", "DeepAI"
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    if not line.strip():
                        continue
                    try:
                        obj = json.loads(line)
                    except Exception:
                        continue
                    typ = obj.get("type")
                    if typ == "session":
                        sid = str(obj.get("id") or Path(path).stem)
                        cwd = str(obj.get("cwd") or "")
                    elif typ == "model_change":
                        model = str(obj.get("modelId") or model)
                        provider = provider_from_id(obj.get("provider"), "DeepAI")
                    elif typ == "message":
                        msg = obj.get("message") or {}
                        usage = msg.get("usage")
                        if msg.get("role") != "assistant" or not usage:
                            continue
                        inp = int(usage.get("input") or 0)
                        out = int(usage.get("output") or 0)
                        reason = int(usage.get("reasoning") or 0)
                        cread = int(usage.get("cacheRead") or 0)
                        cwrite = int(usage.get("cacheWrite") or 0)
                        if not any((inp, out, reason, cread, cwrite)):
                            continue
                        # pi reports OpenAI-style usage: reasoning sits inside
                        # output, cacheRead outside input. Zero the reasoning
                        # column so totals and estimates count it once.
                        reason = 0
                        cost = float((usage.get("cost") or {}).get("total") or 0)
                        sessions.add(sid)
                        events.append(make_event(
                            id=f"{source_key}:{sid}:{obj.get('id')}",
                            ts=parse_iso(obj.get("timestamp")),
                            tool=tool, provider=provider, model=model,
                            input_tokens=inp, output_tokens=out, reasoning_tokens=reason,
                            cache_read_tokens=cread, cache_write_tokens=cwrite,
                            cost_usd=cost, cost_source="reported",
                            session_id=sid,
                            project=cwd.replace("\\", "/"),
                            request_id=str(obj.get("id") or ""), source=source_key,
                            meta=json.dumps({"harness": "pi"}),
                        ))
        except Exception:
            continue

    msg = (f"{len(events):,} assistant calls across {len(files)} session file(s); "
           f"cost reported as $0 by the service")
    return events, {
        "tool": tool, "kind": "jsonl", "path": str(root), "status": "ok",
        "message": msg, "sessions": len(sessions),
        "bytes": sum(os.path.getsize(f) for f in files),
    }


# --------------------------------------------------------------------------- Omniroute

def collect_omniroute():
    tool, source_key = "Omniroute", "omniroute"
    db_path = HOME / ".omniroute" / "storage.sqlite"
    if not db_path.exists():
        return [], {"tool": tool, "kind": "sqlite", "path": str(db_path),
                    "status": "missing", "message": "storage.sqlite not found"}
    try:
        con = ro_connect(db_path)
        rows = con.execute("""
            SELECT id, timestamp, model, requested_model, provider, account,
                   tokens_in, tokens_out, tokens_cache_read, tokens_cache_creation, duration
            FROM call_logs ORDER BY timestamp ASC
        """).fetchall()
        con.close()
    except Exception as exc:
        return [], {"tool": tool, "kind": "sqlite", "path": str(db_path),
                    "status": "error", "message": f"{type(exc).__name__}: {exc}"}

    events = []
    for row in rows:
        inp = int(row["tokens_in"] or 0)
        out = int(row["tokens_out"] or 0)
        cread = int(row["tokens_cache_read"] or 0)
        cwrite = int(row["tokens_cache_creation"] or 0)
        if not any((inp, out, cread, cwrite)):
            continue
        model = str(row["model"] or "unknown")
        provider = provider_from_id(row["provider"], "Omniroute")
        est, src = PRICING.estimate(model, inp, out, 0, cread, cwrite)
        events.append(make_event(
            id=f"{source_key}:{row['id']}",
            ts=parse_iso(row["timestamp"]),
            tool=tool, provider=provider, model=model,
            input_tokens=inp, output_tokens=out,
            cache_read_tokens=cread, cache_write_tokens=cwrite,
            cost_usd=est or 0.0, cost_source=src,
            session_id=f"route:{row['account'] or ''}",
            project="", request_id=str(row["id"]), source=source_key,
            meta=json.dumps({"requested_model": row["requested_model"],
                             "duration_ms": row["duration"]}),
        ))
    msg = (f"{len(events):,} routed calls with token counts"
           if events else "no routed calls with tokens logged (app keeps 7-day retention)")
    return events, {
        "tool": tool, "kind": "sqlite", "path": str(db_path),
        "status": "ok" if events else "empty", "message": msg,
        "sessions": len({e["session_id"] for e in events}),
        "bytes": db_path.stat().st_size,
    }


# --------------------------------------------------------------------------- Vibe (Mistral)

def _vibe_model_labels() -> dict:
    """Vibe's model catalog: alias/id -> human label, e.g. zai-glm-5-3 -> 'GLM 5.3 (Mistral Hosted)'."""
    try:
        data = json.loads(
            (HOME / ".vibe" / "model_catalog_cache.json").read_text(encoding="utf-8"))
        out = {}
        for _key, entry in data.items():
            for m in (entry.get("payload") or {}).get("models") or []:
                mid = str(m.get("id") or "")
                label = str(m.get("label") or "")
                if not mid or not label:
                    continue
                out[mid] = label
                for alias in m.get("aliases") or []:
                    out[str(alias)] = label
        return out
    except Exception:
        return {}


def collect_vibe():
    """Vibe keeps complete per-session token totals in its session index.

    The per-action journal rotates (only recent action_results are retained),
    so the index — which accumulates every request a session made — is the
    source of truth. Vibe models are Mistral-hosted, so provider is Mistral.
    Vibe's usage is inclusive: cachedInputTokens sits inside inputTokens.
    """
    tool, source_key = "Vibe", "vibe"
    idx_path = HOME / ".vibe" / "logs" / "session" / "unified" / ".session-index.json"
    if not idx_path.exists():
        return [], {"tool": tool, "kind": "json", "path": str(idx_path),
                    "status": "missing", "message": "session index not found"}
    try:
        entries = json.loads(idx_path.read_text(encoding="utf-8")).get("entries", [])
    except Exception as exc:
        return [], {"tool": tool, "kind": "json", "path": str(idx_path),
                    "status": "error", "message": f"{type(exc).__name__}: {exc}"}

    events = []
    labels = _vibe_model_labels()
    for e in entries:
        ident = e.get("identity") or {}
        sid = str(ident.get("session_id") or "")
        if not sid or ident.get("depth") not in (None, 0):
            continue
        meta = e.get("metadata") or {}
        sess = e.get("session") or {}
        usage = sess.get("tokenUsage") or {}
        inp = int(usage.get("inputTokens") or 0)
        out = int(usage.get("outputTokens") or 0)
        cached = int(usage.get("cachedInputTokens") or 0)
        if not any((inp, out, cached)):
            continue
        fresh = max(0, inp - cached)
        raw_model = str(meta.get("active_model") or "unknown")
        # Show the catalog label ("GLM 5.3 (Mistral Hosted)") so Vibe rows are
        # unmistakable; price from the raw id, which matches pricing.json rules.
        model = labels.get(raw_model, raw_model)
        ts = parse_iso(sess.get("createdAt")) or parse_iso(sess.get("updatedAt"))
        est, src = PRICING.estimate(raw_model, fresh, out, 0, cached, 0)
        status = sess.get("status") or {}
        events.append(make_event(
            id=f"{source_key}:{sid}",
            ts=ts, tool=tool, provider="Mistral", model=model,
            input_tokens=fresh, output_tokens=out, reasoning_tokens=0,
            cache_read_tokens=cached, cache_write_tokens=0,
            cost_usd=est or 0.0, cost_source=src,
            session_id=sid,
            project=str(meta.get("cwd") or "").replace("\\", "/"),
            request_id=sid, source=source_key,
            meta=json.dumps({"title": sess.get("title"),
                             "status": status.get("type"),
                             "agent": meta.get("agent_name"),
                             "model_id": raw_model}),
        ))

    msg = (f"{len(events)} session(s) with full token totals; per-action journal "
           f"detail rotates, so sessions are the unit tracked")
    return events, {
        "tool": tool, "kind": "json", "path": str(idx_path), "status": "ok",
        "message": msg, "sessions": len(events),
        "bytes": idx_path.stat().st_size,
    }


COLLECTORS = [
    collect_opencode,
    collect_claude_code,
    collect_kilo,
    collect_copilot,
    collect_codex,
    collect_antigravity,
    collect_cline,
    collect_zcode,
    collect_deepai,
    collect_omniroute,
    collect_vibe,
]

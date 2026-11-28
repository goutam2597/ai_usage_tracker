"""Registry of AI tools detectable on this PC + inventory scanning.

Every entry lists the tool's local data directories (relative to the home
directory). The inventory scan checks existence, size and last activity, and
marks tools whose usage a collector parses as "tracked".
"""
from __future__ import annotations

import os
from pathlib import Path

from .core import HOME, now_ms

# (id, name, provider, category, paths under home, note, source-key or None)
TOOLS: list[tuple] = [
    # ------------------------------------------------------- tracked sources
    ("opencode", "OpenCode", "OpenCode Zen", "CLI agent",
     (".opencode", ".local/share/opencode", "AppData/Roaming/ai.opencode.desktop"),
     "CLI + desktop app; assistant messages carry per-request tokens", "opencode"),
    ("claude-code", "Claude Code", "Anthropic", "CLI agent",
     (".claude", ".local/share/claude"),
     "session transcripts with per-message usage and reported session cost", "claude-code"),
    ("kilo", "Kilo Code", "Kilo Gateway", "CLI agent",
     (".local/share/kilo", ".config/kilo"),
     "OpenCode-compatible message store with reported cost", "kilo"),
    ("copilot", "Copilot CLI", "GitHub", "CLI agent",
     (".copilot",),
     "usage events per request (subscription, not billed per token)", "copilot"),
    ("codex", "Codex CLI", "OpenAI", "CLI agent",
     (".codex",),
     "state DB; rollout sessions parsed when present", "codex"),
    ("zcode", "ZCode", "Z.ai", "CLI agent",
     (".zcode", "AppData/Roaming/ZCode"),
     "model_usage table: one row per model request, incl. gateway models", "zcode"),
    ("deepai", "DeepAI Code", "DeepAI", "Desktop app",
     (".deepai-code",),
     "pi-harness session logs with per-message usage (cost reported as $0)", "deepai"),
    ("omniroute", "Omniroute", "Omniroute", "Router",
     (".omniroute",),
     "LLM router; call_logs carry token counts (7-day retention in app)", "omniroute"),
    ("antigravity", "Antigravity", "Google", "CLI agent",
     (".gemini", ".local/state/magpie-agy-bridge", "AppData/Roaming/Antigravity IDE"),
     "conversations stored as protobuf; no token counts on disk", "antigravity"),
    ("cline", "Cline", "Cline", "CLI agent",
     (".cline", "AppData/Local/bot.cline.app"),
     "sessions DB present; no recorded CLI sessions yet", "cline"),

    # ------------------------------------------------------- detected, no token data
    ("vibe", "Vibe", "Mistral", "CLI agent",
     (".vibe",),
     "session token totals from the session index; journal action detail rotates", "vibe"),
    ("copilot-vscode", "Copilot in VS Code / JetBrains", "GitHub", "Extension",
     ("AppData/Local/github-copilot", "AppData/Roaming/Code"),
     "chat / agent sessions stored in Nitrite/xd stores; no per-request tokens"),
    ("muse", "Muse", "Muse", "CLI agent",
     (".local/share/muse",),
     "session event logs without token counts"),
    ("magpie", "Magpie", "Magpie", "Router",
     (".config/magpie", "AppData/Roaming/magpie.exe", "AppData/Roaming/magpie-aws-quick"),
     "model router used by Claude Desktop / Antigravity / Kiro; keeps credit balances, not tokens"),
    ("le-chat", "Le Chat", "Mistral", "Desktop app",
     ("AppData/Roaming/le-chat-desktop", "AppData/Local/le-chat-desktop"),
     "Mistral Le Chat desktop; chats in IndexedDB (binary), no token accounting"),
    ("claude-desktop", "Claude Desktop", "Anthropic", "Desktop app",
     ("AppData/Local/Claude", "AppData/Local/Claude-3p", "AppData/Local/Claude-Data"),
     "desktop app data; no token usage on disk"),
    ("windsurf", "Windsurf / Codeium", "Windsurf", "IDE",
     (".codeium",),
     "engine + Cascade agent data; no readable token logs"),
    ("kiro", "Kiro", "AWS", "IDE",
     ("AppData/Roaming/Kiro",),
     "VS Code-based agent IDE; agent state in internal stores"),
    ("cursor", "Cursor", "Anysphere", "IDE",
     ("AppData/Roaming/Cursor",),
     "installed; no usage data on disk"),
    ("junie", "Junie", "JetBrains", "CLI agent",
     (".junie",),
     "prompt history + run logs; no token counts"),
    ("goose", "Goose", "Block", "CLI agent",
     (".config/goose",),
     "installed; skills cache only, no sessions"),
    ("crush", "Crush", "Charm", "CLI agent",
     (".config/crush",),
     "installed; skills cache only"),
    ("cagent", "cagent", "Conductor", "CLI agent",
     (".config/cagent",),
     "first-run markers only"),
    ("openclaw", "OpenClaw / Autoclaw", "OpenClaw", "Agent gateway",
     (".openclaw", ".openclaw-autoclaw", "AppData/Roaming/autoclaw", "AppData/Local/AutoClaw"),
     "agent gateway; team sessions on disk, no token logs"),
    ("devin", "Devin", "Cognition", "Desktop app",
     (".devin", ".devin-shared", "AppData/Roaming/Devin", "AppData/Local/devin"),
     "cloud-first agent; no local usage data"),
    ("grok-bot", "Grok Bot", "xAI", "Desktop app",
     ("AppData/Roaming/Grok Bot",),
     "desktop app; chats in local storage, no tokens"),
    ("minimax-agent", "MiniMax Agent", "MiniMax", "Desktop app",
     ("AppData/Roaming/MiniMax Agent",),
     "desktop agent app"),
    ("perch", "Perch AI Desktop", "Perch", "Desktop app",
     ("AppData/Roaming/Perch AI Desktop",),
     "desktop AI app"),
    ("verdent", "Verdent", "Verdent", "CLI agent",
     (".verdent",),
     "agent with projects / checkpoints on disk; no token logs"),
    ("ollama", "Ollama", "Local", "Local runtime",
     (".ollama", "AppData/Roaming/ollama app.exe"),
     "local model runner"),
    ("zencoder", "Zencoder", "Zencoder", "CLI agent",
     (".zencoder",), "skills cache only"),
    ("lingma", "Lingma", "Alibaba", "CLI agent",
     (".lingma",), "skills cache only"),
    ("augment", "Augment Code", "Augment", "CLI agent",
     (".augment",), "skills cache only"),
    ("iflow", "iFlow", "Alibaba", "CLI agent",
     (".iflow",), "skills cache only"),
    ("qoder", "Qoder", "Alibaba", "IDE agent",
     (".qoder", ".qoder-cn"), "skills cache only"),
    ("rovodev", "Rovo Dev", "Atlassian", "CLI agent",
     (".rovodev",), "skills cache only"),
    ("openhands", "OpenHands", "All Hands", "CLI agent",
     (".openhands",), "skills cache only"),
    ("continue", "Continue", "Continue", "Extension",
     (".continue",), "skills cache only; no sessions on disk"),
    ("tabnine", "Tabnine", "Tabnine", "Assistant",
     (".tabnine",), "agent data directory"),
    ("hf-cli", "HF CLI", "HuggingFace", "CLI agent",
     (".hf-cli",), "runtime (venv) only"),
    ("codegeex", "CodeGeeX", "CodeGeeX", "Assistant",
     (".codegeex",), "agent / mamba data"),
    ("blackbox-editor", "Blackbox AI Editor", "Blackbox", "IDE",
     (".blackbox-editor",), "VS Code fork"),
    ("codebuddy", "CodeBuddy", "Tencent", "CLI agent",
     (".codebuddy",), "logs + skills cache"),
    ("commandcode", "CommandCode", "CommandCode", "CLI agent",
     (".commandcode",), "cache only"),
    ("codemaker", "CodeMaker", "CodeMaker", "CLI agent",
     (".codemaker",), "skills cache only"),
    ("codestudio", "CodeStudio", "CodeStudio", "CLI agent",
     (".codestudio",), "skills cache only"),
    ("codearts", "CodeArts Doer", "Huawei", "CLI agent",
     (".codeartsdoer",), "skills cache only"),
    ("astrbot", "AstrBot", "AstrBot", "Framework",
     (".astrbot",), "chatbot framework; no local usage store"),
    ("mcpjam", "MCPJam", "MCPJam", "Framework",
     (".mcpjam",), "skills cache only"),
    ("autohand", "AutoHand", "AutoHand", "CLI agent",
     (".autohand",), "skills cache only"),
    ("sheetagent", "SheetAgent", "SheetAgent", "CLI agent",
     (".sheetagent",), "markers only"),
    ("hermes", "Hermes", "Hermes", "CLI agent",
     (".hermes",), "skills cache only"),
    ("jazz", "Jazz", "Jazz", "CLI agent",
     (".jazz",), "skills cache only"),
    ("kode", "Kode", "Kode", "CLI agent",
     (".kode",), "skills cache only"),
    ("moxby", "Moxby", "Moxby", "CLI agent",
     (".moxby",), "skills cache only"),
    ("neovate", "Neovate", "Neovate", "CLI agent",
     (".neovate",), "skills cache only"),
    ("inferencesh", "InferenceSh", "InferenceSh", "CLI agent",
     (".inferencesh",), "skills cache only"),
    ("tinycloud", "TinyCloud", "TinyCloud", "CLI agent",
     (".tinycloud",), "skills cache only"),
    ("ona", "Ona", "Ona", "CLI agent",
     (".ona",), "skills cache only"),
    ("pochi", "Pochi", "Pochi", "CLI agent",
     (".pochi",), "skills cache only"),
    ("posit", "Posit Assistant", "Posit", "Assistant",
     (".posit",), "assistant data"),
    ("terramind", "Terramind", "Terramind", "CLI agent",
     (".terramind",), "skills cache only"),
    ("quickwork", "QuickWork", "QuickWork", "Desktop app",
     (".quickwork", "AppData/Local/quickwork"), "app data"),
    ("reasonix", "Reasonix", "Reasonix", "Desktop app",
     ("AppData/Roaming/reasonix",), "skills cache only"),
    ("warp", "Warp", "Warp", "Terminal",
     ("AppData/Roaming/warp", "AppData/Local/warp"), "AI-enabled terminal; empty local store"),
    ("cloud-code", "Cloud Code", "Google", "Extension",
     ("AppData/Local/cloud-code",), "extension data"),
    ("agent-browser", "Agent Browser", "Agent Browser", "Framework",
     (".agent-browser",), "browser automation runtime"),
    ("ai-completion", "AI Completion", "Unknown", "Assistant",
     (".ai_completion",), "legacy data dir"),
    ("studio", "Studio", "Unknown", "Desktop app",
     ("AppData/Roaming/Studio",), "Electron app data; unidentified AI usage"),
    ("kimchi", "Kimchi", "Kimchi", "CLI agent",
     (".kimchi",), "installed; empty data dir"),
    ("envforge", "EnvForge", "EnvForge", "CLI agent",
     (".envforge",), "installed; empty data dir"),
]

_FILE_CAP = 6000


def _stat_dir(path: Path) -> tuple[int, int, float]:
    files = 0
    size = 0
    newest = 0.0
    try:
        for root, _dirs, fs in os.walk(path):
            for f in fs:
                if files >= _FILE_CAP:
                    break
                files += 1
                try:
                    fp = os.path.join(root, f)
                    size += os.path.getsize(fp)
                    newest = max(newest, os.path.getmtime(fp))
                except OSError:
                    pass
            if files >= _FILE_CAP:
                break
    except OSError:
        pass
    return files, size, newest


def _ollama_note() -> str:
    try:
        manifests = HOME / ".ollama" / "models" / "manifests"
        n = sum(1 for _r, _d, fs in os.walk(manifests) for _f in fs)
        return f"local model runner; {n} model(s) installed; prompt history only, no token logs"
    except Exception:
        return "local model runner; prompt history only, no token logs"


def _vibe_note() -> str:
    try:
        root = HOME / ".vibe" / "logs" / "session" / "unified"
        n = sum(1 for _r, _d, fs in os.walk(root) for f in fs if f.endswith(".jsonl"))
        return f"Mistral's agent; {n} journal segment(s) on disk, sessions tracked from the session index"
    except Exception:
        return "Mistral's agent; sessions tracked from the session index"


_DYNAMIC = {"ollama": _ollama_note, "vibe": _vibe_note}


def refresh_inventory(con) -> dict:
    """Walk every registry entry, store findings in tool_inventory."""
    src = {r["key"]: dict(r) for r in con.execute("SELECT * FROM source_state")}
    rows = []
    tracked = found = 0
    for entry in TOOLS:
        tid, name, provider, category, paths, note = entry[:6]
        source_key = entry[6] if len(entry) > 6 else None
        exist = [p for p in paths if (HOME / p).exists()]
        files = size = 0
        newest = 0.0
        for p in exist:
            f, s, n = _stat_dir(HOME / p)
            files += f
            size += s
            newest = max(newest, n)

        status, events = "not-installed", 0
        if exist:
            status, events = "detected", 0
            if source_key and source_key in src:
                st = src[source_key]
                events = int(st.get("events") or 0)
                if events > 0:
                    status = "tracked"
                elif st.get("status") in ("partial", "ok", "error"):
                    status = "partial" if st.get("status") == "partial" else status
        if status == "tracked":
            tracked += 1
        if exist:
            found += 1
        dyn = _DYNAMIC.get(tid)
        if dyn:
            note = dyn()
        rows.append((tid, name, provider, category, status, events, note,
                     ", ".join("~/" + p for p in exist), files, size,
                     int(newest * 1000) if newest else None, now_ms()))

    con.executemany(
        "INSERT OR REPLACE INTO tool_inventory "
        "(id, name, provider, category, status, events, note, paths, files, bytes, last_activity, last_scan) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", rows)
    con.commit()
    return {"found": found, "tracked": tracked, "known": len(TOOLS)}

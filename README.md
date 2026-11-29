# AI Ledger

Local AI usage and cost tracker for this PC. It reads the logs that AI coding tools
already keep on disk, normalizes them into one SQLite database, and serves a dashboard
at `http://127.0.0.1:8787/`.

Nothing leaves the machine. There are no third-party packages, no pip install, no CDN.

## Quick start

Double-click **`run.bat`**, or from a terminal:

```bat
cd /d E:\ai_usage
python -m tracker serve --open
```

The first scan takes a few seconds. The dashboard receives live updates over a
WebSocket. Changes to a tracked tool's local store (a new session, a new
request) are picked up by a filesystem watcher and pushed to the dashboard
within a second or two — no manual refresh, no waiting on a timer. A
5-minute periodic rescan still runs underneath as a safety net for stores a
watcher can't see (e.g. something written while the dashboard was offline),
but it is no longer what makes the UI feel live.

### CLI

```bat
python -m tracker scan      :: rebuild the database, print per-source status
python -m tracker stats     :: print totals per tool/provider/model in the terminal
python -m tracker serve     :: start the dashboard (scan on startup + auto-rescan)
python -m tracker serve --no-auto --no-scan --port 8787
```

## What it tracks

| Tool | Store | Token detail | Cost basis |
|---|---|---|---|
| OpenCode | `~/.local/share/opencode/opencode.db` | per message: input, output, reasoning, cache read/write | reported per message (`data.cost`) |
| Claude Code | `~/.claude/projects/**/*.jsonl` | per assistant message `usage` | session `cost-state` total, split across messages by token weight; list-price estimate when no cost-state |
| Kilo Code | `~/.local/share/kilo/kilo.db` | per message, same schema as OpenCode | reported per message |
| ZCode | `~/.zcode/cli/db/db.sqlite` (`model_usage`) | one row per model request: input/output/reasoning, cache read/write, 48 models incl. GLM, Gemini, Mistral, DeepSeek gateways | list-price estimate; unknown gateway models left unpriced |
| DeepAI Code | `~/.deepai-code/userdata/**/sessions/*.jsonl` | per assistant message (pi harness) | reported — the service records $0 |
| Copilot CLI | `~/.copilot/session-store.db` | per request tokens | subscription / included — no per-token price locally |
| Omniroute | `~/.omniroute/storage.sqlite` (`call_logs`) | tokens in/out/cache per routed call | list-price estimate; app keeps 7-day log retention |
| Vibe | `~/.vibe/logs/session/unified/.session-index.json` | per session: input/output/cache totals (its per-action journal rotates) | list-price estimate; models labeled from Vibe's catalog, e.g. "GLM 5.3 (Mistral Hosted)" |
| Codex CLI | `~/.codex/state_5.sqlite` | `threads.tokens_used` | list-price estimate if rollout files exist |
| Antigravity | `~/.local/state/.../antigravity-cli/conversations/*.db` | none — protobuf turn payloads | detected, no token data |
| Cline | `~/.cline/data/db/sessions.db` | none recorded here | detected, no token data |

Every source is read-only and defensive: a missing, empty, locked, or unreadable store
becomes a status row on the **Sources** tab instead of a crash.

## Every AI tool on this PC

The **Sources** tab also runs a registry scan over every known AI tool location on this
machine. 71 tools are currently found, from Le Chat (Mistral) and Vibe to Magpie,
Windsurf, Kiro, Cursor, Junie, Goose, OpenClaw, Devin, Ollama and dozens more. Each
row shows data size, last activity, and an honest status:

- **tracked** — usage events are parsed into the dashboard
- **partial** — store exists but the tool keeps no token counts (Antigravity protobuf)
- **detected** — installed, but no usage numbers exist on disk. Le Chat (Mistral)
  keeps chats in binary IndexedDB; Copilot VS Code sessions live in Nitrite stores;
  Magpie tracks credit balances, not tokens.

Nothing is invented for detected tools — they are listed so you can see what is on the
PC and what each one exposes. To cover another tool, add an entry to `TOOLS` in
`tracker/registry.py`; to parse its usage, write a collector.

## Cost methodology

Each event carries `cost_source`:

- **reported** — the tool itself recorded a USD amount (OpenCode, Kilo, Claude Code
  session totals). This is real spend.
- **estimated** — no reported amount, so list prices from `pricing.json` were applied.
  The table is dated and only matches recognizable models. Gateway aliases such as
  `smart`, `balanced`, `fast`, and `mythos-*` are deliberately left unpriced.
- **included** — covered by a subscription (Copilot CLI). Tokens count; cost is not
  invented.
- **none** — tokens exist but no price is known. Shown as `$0.00` with the badge,
  not silently priced.

The dashboard always separates reported from estimated spend, so the two are never
blended without a label. Token semantics are normalized at ingest so every token is
counted once: sources that report cached tokens **inside** input (ZCode/GLM, Vibe,
DeepAI) or reasoning **inside** output (GLM, Vibe, DeepAI, Claude Code thinking) are
reduced to fresh input / plain output before prices are applied. To change prices,
edit `pricing.json` and re-scan.

## Dashboard

- **Overview** — spend/requests/tokens KPIs, stacked daily chart (cost, tokens, or
  requests), spend share by tool, provider bars, activity heatmap, top models, recent
  requests.
- **Models** — every model with requests, input/output/cache tokens, cost, tools, last
  used; sortable and searchable.
- **Tools** — per-tool cards and a tool × model table.
- **Sessions** — conversation totals with duration and project.
- **Events** — raw normalized rows with pagination and cost-source badges.
- **Sources** — what was found, what is missing, and why, plus the full-PC tool
  inventory: every AI tool detected on this machine with status, size and last activity.

Filters: date range (Today/7D/30D/90D/1Y/All or custom), tool, provider, model. **Export**
downloads the filtered rows as CSV.

## Files

```
E:\ai_usage\
  run.bat               start the dashboard
  pricing.json          list-price rules (optional; reported costs win)
  tracker\
    core.py             schema, pricing, queries, normalization
    collectors.py       one read-only collector per tool
    registry.py         full-PC tool registry + inventory scan
    scan.py             scan orchestration + source status
    server.py           stdlib HTTP + WebSocket server + JSON API
    cli.py              scan / serve / stats
  web\
    index.html          dashboard shell
    styles.css          dark ledger theme
    app.js              charts + tables (vanilla JS, custom SVG)
  data\
    ai_usage.db         normalized event store (created on first scan)
```

API: `GET /api/health`, `/api/overview`, `/api/sessions`, `/api/events`,
`/api/export.csv`; `POST /api/scan`; `WS /ws` for live pushed updates.

## Adding a tool or a price

- **New tool with usage data**: write `collect_<tool>()` in `tracker/collectors.py` returning
  `(events, state)`; add it to `COLLECTORS` and `SOURCE_KEYS` in `tracker/scan.py`.
  Use `make_event(...)` so IDs, day buckets, and token columns stay consistent.
- **New tool, detection only**: add an entry to `TOOLS` in `tracker/registry.py`
  (id, name, provider, category, local paths, note). The inventory picks it up.
- **New price**: add a rule to `pricing.json` with `match` substrings and per-1M-token
  rates. Rules are matched in order; free/local markers are checked first.

## Known gaps

- **Antigravity** stores turns as protobuf without token counts. It is detected and
  counted as conversations, but no numbers are invented.
- **Codex** has a state DB but no threads or rollout files on this PC (its
  `logs_2.sqlite` holds transport logs, not token counts).
- **Cline** has a sessions DB but no recorded CLI sessions.
- **Vibe** (Mistral) is tracked from its session index — complete per-session token
  totals; its per-action journal rotates, so sessions are the unit recorded.
  **Le Chat** (Mistral), **Kiro, Cursor, Windsurf, Copilot in VS Code, Magpie, Muse**
  and the other detected tools keep no per-request token data on disk — they appear
  in the inventory with their real status instead.
- Usage history starts 2026-04-27 (Kilo Code); coverage before that is simply absent,
  not zero.
- Claude Code session costs are exact at the session level; the per-model split is a
  token-weight allocation, not a per-model invoice. ZCode costs are list-price
  estimates; DeepAI reports its cost as $0.

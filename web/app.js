/* AI Ledger — dashboard logic. Vanilla JS, no dependencies. */
(() => {
  "use strict";

  // ---------------------------------------------------------------- constants
  const TOOL_COLORS = {
    "OpenCode": "#6ec1ff",
    "Claude Code": "#f2a65a",
    "Kilo Code": "#b08cff",
    "Copilot CLI": "#57d9a3",
    "Codex CLI": "#9aa6b8",
    "Antigravity": "#f2789f",
    "Cline": "#e4d06a",
    "ZCode": "#ff9e64",
    "DeepAI Code": "#7bd1c8",
    "Omniroute": "#d98cf0",
  };
  const PALETTE = ["#6ec1ff", "#f2a65a", "#b08cff", "#57d9a3", "#f2789f",
    "#e4d06a", "#7bd1c8", "#c8f751", "#9aa6b8", "#d98cf0"];
  const PROVIDER_COLORS = {
    "Anthropic": "#f2a65a", "OpenAI": "#57d9a3", "Google": "#6ec1ff",
    "Z.ai": "#b08cff", "DeepSeek": "#7bd1c8", "MiniMax": "#f2789f",
    "GitHub": "#9aa6b8", "Gateway": "#c8f751", "Moonshot": "#d98cf0",
    "Alibaba": "#ffb86b", "OpenCode Zen": "#6ec1ff",
  };

  const state = {
    tab: "overview",
    preset: "1",
    from: isoLocal(new Date()), to: isoLocal(new Date()),
    tool: "", provider: "", model: "",
    metric: "cost",
    hiddenTools: new Set(),
    data: null,
    modelsSort: { key: "cost", dir: -1 },
    modelFilter: "",
    events: [],
    eventsOffset: 0,
    eventsTotalLoaded: 0,
    loading: false,
    dataStamp: "",
  };

  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

  // ---------------------------------------------------------------- format
  const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  const fmtInt = (n) => Math.round(n || 0).toLocaleString("en-US");

  function fmtCompact(n) {
    n = n || 0;
    if (n >= 1e9) return (n / 1e9).toFixed(2) + "B";
    if (n >= 1e6) return (n / 1e6).toFixed(2) + "M";
    if (n >= 1e4) return (n / 1e3).toFixed(1) + "k";
    if (n >= 1e3) return (n / 1e3).toFixed(2) + "k";
    return fmtInt(n);
  }

  function fmtCost(v, forceDecimals) {
    v = Number(v || 0);
    if (v === 0) return "$0.00";
    if (v >= 1000) return "$" + v.toLocaleString("en-US", { maximumFractionDigits: 0 });
    if (v >= 1 || forceDecimals === 2) return "$" + v.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
    if (v >= 0.01) return "$" + v.toFixed(3);
    return "$" + v.toFixed(4);
  }

  const fmtDate = (d) => {
    if (!d) return "—";
    const dt = new Date(d + "T00:00:00");
    return dt.toLocaleDateString("en-US", { month: "short", day: "numeric" });
  };
  const fmtDateLong = (d) => {
    if (!d) return "—";
    return new Date(d + "T00:00:00").toLocaleDateString("en-US",
      { month: "short", day: "numeric", year: "numeric" });
  };
  const fmtTime = (isoStr) => {
    if (!isoStr) return "—";
    const d = new Date(isoStr);
    return d.toLocaleString("en-US", { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
  };
  function fmtDuration(startIso, endIso) {
    if (!startIso || !endIso) return "—";
    const ms = new Date(endIso) - new Date(startIso);
    if (!isFinite(ms) || ms <= 0) return "—";
    const m = Math.round(ms / 60000);
    if (m < 60) return m + "m";
    const h = Math.floor(m / 60), r = m % 60;
    if (h < 24) return h + "h" + (r ? " " + r + "m" : "");
    return Math.floor(h / 24) + "d " + (h % 24) + "h";
  }

  function colorFor(name) {
    if (TOOL_COLORS[name]) return TOOL_COLORS[name];
    let h = 0;
    for (let i = 0; i < (name || "").length; i++) h = (h * 31 + name.charCodeAt(i)) >>> 0;
    return PALETTE[h % PALETTE.length];
  }
  function providerColor(name) {
    if (PROVIDER_COLORS[name]) return PROVIDER_COLORS[name];
    let h = 0;
    for (let i = 0; i < (name || "").length; i++) h = (h * 37 + name.charCodeAt(i)) >>> 0;
    return PALETTE[h % PALETTE.length];
  }

  const tokenTotal = (r) => (r.input || 0) + (r.output || 0) + (r.reasoning || 0)
    + (r.cache_read || 0) + (r.cache_write || 0);
  const billable = (r) => (r.input || 0) + (r.output || 0) + (r.reasoning || 0);

  const shortPath = (p) => {
    const clean = String(p || "").replace(/[\\/]+$/, "");
    return clean.split(/[\\/]/).filter(Boolean).slice(-1)[0] || "—";
  };
  const badges = (sources) => String(sources || "").split(",").filter(Boolean)
    .map((s) => `<span class="badge ${esc(s)}">${esc(s)}</span>`).join("");

  const fmtBytes = (n) => {
    n = Number(n || 0);
    if (n >= 1e9) return (n / 1e9).toFixed(1) + " GB";
    if (n >= 1e6) return (n / 1e6).toFixed(1) + " MB";
    if (n >= 1e3) return (n / 1e3).toFixed(0) + " KB";
    return n + " B";
  };

  function isoLocal(d) {
    const y = d.getFullYear(), m = String(d.getMonth() + 1).padStart(2, "0"), dd = String(d.getDate()).padStart(2, "0");
    return `${y}-${m}-${dd}`;
  }
  function dayRange(from, to) {
    const out = [];
    if (!from || !to) return out;
    let cur = new Date(from + "T00:00:00");
    const end = new Date(to + "T00:00:00");
    let guard = 0;
    while (cur <= end && guard++ < 3000) {
      out.push(isoLocal(cur));
      cur.setDate(cur.getDate() + 1);
    }
    return out;
  }
  const dayIdx = (d) => new Date(d + "T00:00:00").getDay();

  // ---------------------------------------------------------------- api
  function qs() {
    const p = new URLSearchParams();
    if (state.from) p.set("from", state.from);
    if (state.to) p.set("to", state.to);
    if (state.tool) p.set("tool", state.tool);
    if (state.provider) p.set("provider", state.provider);
    if (state.model) p.set("model", state.model);
    return p.toString();
  }

  async function api(path, opts) {
    const res = await fetch(path, opts);
    if (!res.ok) {
      let msg = res.status + " " + res.statusText;
      try { const j = await res.json(); if (j.error) msg = j.error; } catch (e) { /* ignore */ }
      throw new Error(msg);
    }
    return res.json();
  }

  // ---------------------------------------------------------------- live updates
  let ws = null;
  let wsFilters = null;
  let wsRetry = 0;
  let wsTimer = null;

  function setLive(kind, title) {
    const dot = $("#live-dot");
    if (!dot) return;
    dot.classList.toggle("is-off", kind === "off");
    dot.classList.toggle("is-busy", kind === "busy");
    dot.title = title || "";
  }

  function wsSubscribe(force) {
    if (!ws || ws.readyState !== WebSocket.OPEN) return;
    const params = qs();
    if (!force && params === wsFilters) return;
    wsFilters = params;
    try {
      ws.send(JSON.stringify({ type: "filters", params }));
    } catch (e) { /* the next reconnect resubscribes */ }
  }

  function connectWS() {
    clearTimeout(wsTimer);
    if (!("WebSocket" in window)) {
      setLive("off", "live updates unavailable");
      return;
    }
    if (ws && (ws.readyState === WebSocket.OPEN || ws.readyState === WebSocket.CONNECTING)) return;
    const proto = location.protocol === "https:" ? "wss:" : "ws:";
    ws = new WebSocket(`${proto}//${location.host}/ws?${qs()}`);
    ws.onopen = () => {
      wsRetry = 0;
      setLive("on", "live · connected");
      wsSubscribe(true);
    };
    ws.onmessage = (ev) => {
      let msg;
      try { msg = JSON.parse(ev.data); } catch (e) { return; }
      if (msg.type === "overview" && msg.data) {
        // ignore a push computed for filters the user has already moved away from
        if (msg.params !== undefined && msg.params !== wsFilters && msg.params !== qs()) return;
        applyData(msg.data);
      } else if (msg.type === "scan") {
        if (msg.state === "started") {
          setLive("busy", "scanning tool logs…");
          $("#last-scan").textContent = "scanning…";
        } else if (msg.state === "error") {
          setLive("on", "live · last scan failed");
        } else {
          setLive("on", "live · connected");
        }
      }
    };
    ws.onclose = () => {
      setLive("off", "live updates offline — reconnecting…");
      const delay = Math.min(15000, 1000 * Math.pow(2, Math.min(wsRetry++, 4)));
      wsTimer = setTimeout(connectWS, delay);
    };
    ws.onerror = () => {
      try { ws.close(); } catch (e) { /* ignore */ }
    };
  }

  // ---------------------------------------------------------------- tooltip
  const tip = $("#tooltip");
  function showTip(html, x, y) {
    tip.innerHTML = html;
    tip.classList.add("is-on");
    const r = tip.getBoundingClientRect();
    let left = x + 14, top = y + 14;
    if (left + r.width > window.innerWidth - 8) left = x - r.width - 14;
    if (top + r.height > window.innerHeight - 8) top = y - r.height - 14;
    tip.style.left = Math.max(8, left) + "px";
    tip.style.top = Math.max(8, top) + "px";
  }
  function hideTip() { tip.classList.remove("is-on"); }

  let toastTimer = null;
  function toast(msg, isErr) {
    const el = $("#toast");
    el.textContent = msg;
    el.classList.toggle("err", !!isErr);
    el.classList.add("is-on");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => el.classList.remove("is-on"), 4200);
  }

  // ---------------------------------------------------------------- data load
  function applyData(data) {
    const stamp = (data.meta && data.meta.generated_at) || "";
    if (stamp && state.dataStamp && stamp <= state.dataStamp) return;
    state.dataStamp = stamp || state.dataStamp;
    state.data = data;
    state.from = data.range.from;
    state.to = data.range.to;
    syncInputs();
    populateFacets();
    renderAll();
    const scan = data.meta && data.meta.last_scan;
    $("#last-scan").textContent = scan ? "scanned " + new Date(scan).toLocaleTimeString("en-US", { hour: "2-digit", minute: "2-digit" }) : "not scanned";
    $("#foot-meta").textContent = `AI Ledger v${(data.meta && data.meta.version) || "1.0"} · ${fmtInt(data.totals.events)} requests · ${(data.sources || []).length} sources · ${(data.inventory || []).length} tools detected · pricing ${(data.meta && data.meta.pricing_as_of) || "n/a"}`;
  }

  async function load() {
    wsSubscribe();
    if (state.loading) return;
    state.loading = true;
    document.body.style.cursor = "progress";
    try {
      const data = await api("/api/overview?" + qs());
      applyData(data);
    } catch (err) {
      toast("Could not load usage: " + err.message, true);
    } finally {
      state.loading = false;
      document.body.style.cursor = "";
    }
  }

  function syncInputs() {
    $("#f-from").value = state.from || "";
    $("#f-to").value = state.to || "";
    $("#f-tool").value = state.tool;
    $("#f-provider").value = state.provider;
    $("#f-model").value = state.model;
    $$("#presets button").forEach((b) => b.classList.toggle("is-active", b.dataset.preset === state.preset));
  }

  function populateFacets() {
    const f = state.data.facets || { tools: [], providers: [], models: [] };
    const fill = (sel, items, allLabel, current) => {
      const el = $(sel);
      const keep = current || "";
      el.innerHTML = `<option value="">${allLabel}</option>` +
        items.map((v) => `<option value="${esc(v)}"${v === keep ? " selected" : ""}>${esc(v)}</option>`).join("");
    };
    fill("#f-tool", f.tools, "All tools", state.tool);
    fill("#f-provider", f.providers, "All providers", state.provider);
    fill("#f-model", f.models, "All models", state.model);
  }

  // ---------------------------------------------------------------- render
  function renderAll() {
    if (!state.data) return;
    if (state.tab === "overview") renderHeader();
    renderKPIs();
    renderSeries();
    renderDonut();
    renderProviders();
    renderHeatmap();
    renderTopModels();
    renderRecent();
    renderModelsTab();
    renderToolsTab();
    renderSourcesTab();
    if (state.tab === "sessions") loadSessions();
    if (state.tab === "events") loadEvents(true);
  }

  function renderHeader() {
    const t = state.data.totals;
    $("#page-sub").textContent =
      `${fmtDateLong(state.from)} – ${fmtDateLong(state.to)} · ${fmtInt(t.events)} requests · ${state.data.by_tool.length} tools · ${state.data.by_model.length} models`;
  }

  // ---- KPI
  function renderKPIs() {
    const t = state.data.totals;
    const days = state.data.heatmap.filter((d) => d.events > 0).length || 1;
    const costCoverage = t.events ? Math.round((t.cost_events / t.events) * 100) : 0;

    const mainTokens = t.input + t.output + t.reasoning;
    const cachedTokens = t.cache_read + t.cache_write;

    const cards = [
      {
        label: "Tracked spend",
        value: fmtCost(t.cost),
        sub: `<b>${fmtCost(t.reported_cost)}</b> reported · <b>${fmtCost(t.estimated_cost)}</b> estimated` +
          (t.included_events ? ` · <b>${fmtInt(t.included_events)}</b> included` : ""),
        spark: true,
      },
      {
        label: "Requests",
        value: fmtInt(t.events),
        sub: `${fmtInt(t.events / days)} per active day · cost known for ${costCoverage}%`,
      },
      {
        label: "Total tokens",
        value: fmtCompact(t.tokens),
        sub: `cached included · <b>${fmtCompact(mainTokens)}</b> main + <b>${fmtCompact(cachedTokens)}</b> cached`,
      },
      {
        label: "Main tokens",
        value: fmtCompact(mainTokens),
        sub: `fresh input ${fmtCompact(t.input)} · output ${fmtCompact(t.output)}` +
          (t.reasoning ? ` · reasoning ${fmtCompact(t.reasoning)}` : ""),
      },
      {
        label: "Cached tokens",
        value: fmtCompact(cachedTokens),
        sub: `cache read ${fmtCompact(t.cache_read)} · write ${fmtCompact(t.cache_write)}`,
      },
      {
        label: "Active days",
        value: fmtInt(days),
        sub: `${fmtCost(t.cost / days)} average per active day`,
      },
    ];

    $("#kpis").innerHTML = cards.map((c) => `
      <div class="kpi">
        <div class="kpi-label">${c.label}</div>
        <div class="kpi-value">${c.value}</div>
        <div class="kpi-sub">${c.sub}</div>
        ${c.spark ? `<svg class="kpi-spark" viewBox="0 0 74 26" preserveAspectRatio="none" aria-hidden="true">${sparkPath()}</svg>` : ""}
      </div>`).join("");
  }

  function sparkPath() {
    const days = state.data.heatmap.slice(-30);
    if (!days.length) return "";
    const vals = days.map((d) => d.cost || 0);
    const max = Math.max(...vals, 1e-9);
    const step = 74 / Math.max(1, vals.length - 1);
    const pts = vals.map((v, i) => `${(i * step).toFixed(1)},${(24 - (v / max) * 22).toFixed(1)}`);
    return `<polyline points="${pts.join(" ")}" fill="none" stroke="#c8f751" stroke-width="1.3" stroke-opacity=".8"/>`;
  }

  // ---- series
  function seriesValue(r, metric) {
    if (metric === "cost") return r.cost || 0;
    if (metric === "tokens") return billable(r);
    return r.events || 0;
  }

  function niceStep(v) {
    if (!(v > 0) || !isFinite(v)) return 1;
    const exp = Math.floor(Math.log10(v));
    const base = Math.pow(10, exp);
    const f = v / base;
    const nf = f <= 1 ? 1 : f <= 1.5 ? 1.5 : f <= 2 ? 2 : f <= 2.5 ? 2.5
      : f <= 3 ? 3 : f <= 4 ? 4 : f <= 5 ? 5 : f <= 6 ? 6 : f <= 8 ? 8 : 10;
    return nf * base;
  }

  function renderSeries() {
    const el = $("#chart-series");
    const wrap = el;
    const rawDays = dayRange(state.from, state.to);
    if (!rawDays.length) { el.innerHTML = `<div class="empty">No data in this range.</div>`; return; }

    // Long ranges are aggregated so a single spike cannot flatten a year of history.
    const bucketSize = rawDays.length > 420 ? 30 : rawDays.length > 120 ? 7 : 1;
    const buckets = [];
    for (let i = 0; i < rawDays.length; i += bucketSize) {
      const ds = rawDays.slice(i, i + bucketSize);
      buckets.push({ start: ds[0], end: ds[ds.length - 1], days: ds });
    }
    const n = buckets.length;
    const dayToBucket = new Map();
    buckets.forEach((b, bi) => b.days.forEach((d) => dayToBucket.set(d, bi)));

    const rows = state.data.series || [];
    const totals = new Map();
    rows.forEach((r) => totals.set(r.tool, (totals.get(r.tool) || 0) + seriesValue(r, state.metric)));
    const tools = [...totals.keys()].sort((a, b) => totals.get(b) - totals.get(a));
    const visible = tools.filter((t) => !state.hiddenTools.has(t));

    const agg = new Map();
    rows.forEach((r) => {
      const bi = dayToBucket.get(r.day);
      if (bi === undefined) return;
      const key = bi + "|" + r.tool;
      agg.set(key, (agg.get(key) || 0) + seriesValue(r, state.metric));
    });

    const series = visible.map((tool) => buckets.map((_, bi) => agg.get(bi + "|" + tool) || 0));
    const stacked = buckets.map((_, bi) => series.reduce((a, s) => a + s[bi], 0));
    const rawMax = Math.max(...stacked, 0);

    const fmt = state.metric === "cost" ? (v) => fmtCost(v) : state.metric === "tokens" ? fmtCompact : fmtInt;

    // legend is rendered before any early return so tools can always be toggled back on
    $("#legend-series").innerHTML = tools.map((t) => {
      const off = state.hiddenTools.has(t);
      return `<button class="legend-item ${off ? "is-off" : ""}" data-tool="${esc(t)}">
        <span class="swatch" style="background:${colorFor(t)}"></span>${esc(t)}
        <span class="mono" style="color:#667082;font-size:10.5px">${state.metric === "cost" ? fmtCost(totals.get(t)) : fmtCompact(totals.get(t))}</span>
      </button>`;
    }).join("");
    $$("#legend-series .legend-item").forEach((b) => b.addEventListener("click", () => {
      const t = b.dataset.tool;
      if (state.hiddenTools.has(t)) state.hiddenTools.delete(t); else state.hiddenTools.add(t);
      renderSeries();
    }));

    if (!visible.length) {
      el.innerHTML = `<div class="empty">All tools are hidden.<br><b>Click a tool in the legend</b> to show it again.</div>`;
      $("#series-sub").textContent = "No visible series";
      return;
    }

    if (state.metric === "cost" && rawMax === 0) {
      el.innerHTML = `<div class="empty">No cost recorded for these filters.<br><b>Switch to Tokens or Requests</b> — or clear the tool filter.</div>`;
      $("#series-sub").textContent = "No cost data";
      return;
    }

    const hasData = rawMax > 0;
    const step = hasData ? niceStep(rawMax / 3) : 1;
    const max = hasData ? step * 3 : 1;

    const W = Math.max(320, wrap.clientWidth);
    const H = 286;
    const pad = { l: 50, r: 8, t: 10, b: 24 };
    const stepX = (W - pad.l - pad.r) / Math.max(1, n - 1);
    const x = (i) => pad.l + i * stepX;
    const y = (v) => pad.t + (H - pad.t - pad.b) * (1 - v / max);

    // grid + y labels
    let g = "";
    for (let i = 0; i <= 3; i++) {
      const v = step * i;
      const yy = y(v);
      g += `<line x1="${pad.l}" x2="${W - pad.r}" y1="${yy.toFixed(1)}" y2="${yy.toFixed(1)}" stroke="#1e242d" stroke-width="1"/>`;
      g += `<text x="${pad.l - 8}" y="${(yy + 3).toFixed(1)}" text-anchor="end" fill="#667082" font-size="9.5" font-family="Cascadia Mono, Consolas, monospace">${fmt(v)}</text>`;
    }

    // x labels
    const labelEvery = Math.max(1, Math.ceil(n / 6));
    let xl = "";
    buckets.forEach((b, i) => {
      if (i % labelEvery !== 0 && i !== n - 1) return;
      xl += `<text x="${x(i).toFixed(1)}" y="${H - 6}" text-anchor="middle" fill="#667082" font-size="9.5">${fmtDate(b.start)}</text>`;
    });

    let areas = "";
    if (n === 1) {
      // single bucket: draw stacked bars instead of a degenerate area
      const plotW = W - pad.l - pad.r;
      const barW = Math.min(96, plotW * 0.5);
      const bx = pad.l + (plotW - barW) / 2;
      let baseV = 0;
      visible.forEach((tool, ti) => {
        const v = series[ti][0];
        if (v <= 0) return;
        const top = baseV + v;
        areas += `<rect x="${bx.toFixed(1)}" y="${y(top).toFixed(1)}" width="${barW.toFixed(1)}" height="${Math.max(0, y(baseV) - y(top)).toFixed(1)}" fill="${colorFor(tool)}" fill-opacity=".7" rx="2"/>`;
        baseV = top;
      });
    } else {
      let base = buckets.map(() => 0);
      visible.forEach((tool, ti) => {
        const vals = series[ti];
        const top = vals.map((v, i) => base[i] + v);
        let d = `M ${x(0).toFixed(1)},${y(top[0]).toFixed(1)}`;
        for (let i = 1; i < n; i++) d += ` L ${x(i).toFixed(1)},${y(top[i]).toFixed(1)}`;
        for (let i = n - 1; i >= 0; i--) d += ` L ${x(i).toFixed(1)},${y(base[i]).toFixed(1)}`;
        d += " Z";
        const color = colorFor(tool);
        areas += `<path d="${d}" fill="${color}" fill-opacity="0.34" stroke="none"/>`;
        let line = `M ${x(0).toFixed(1)},${y(top[0]).toFixed(1)}`;
        for (let i = 1; i < n; i++) line += ` L ${x(i).toFixed(1)},${y(top[i]).toFixed(1)}`;
        areas += `<path d="${line}" fill="none" stroke="${color}" stroke-width="1.4" stroke-opacity=".95"/>`;
        base = top;
      });
    }

    el.innerHTML = `<svg width="${W}" height="${H}" viewBox="0 0 ${W} ${H}" role="img" aria-label="Usage over time">
      ${g}${areas}
      <line id="hover-line" x1="0" x2="0" y1="${pad.t}" y2="${H - pad.b}" stroke="#8b95a7" stroke-width="1" stroke-dasharray="2 3" opacity="0"/>
      <rect id="hover-rect" x="${pad.l}" y="${pad.t}" width="${W - pad.l - pad.r}" height="${H - pad.t - pad.b}" fill="transparent"/>
      ${xl}
    </svg>`;

    const rect = $("#hover-rect", el);
    const hline = $("#hover-line", el);
    rect.addEventListener("mousemove", (ev) => {
      const box = el.getBoundingClientRect();
      const mx = ev.clientX - box.left;
      const i = Math.max(0, Math.min(n - 1, Math.round((mx - pad.l) / stepX)));
      hline.setAttribute("x1", x(i)); hline.setAttribute("x2", x(i)); hline.setAttribute("opacity", "0.55");
      const parts = visible.map((tool, ti) => ({ tool, v: series[ti][i] }))
        .filter((p) => p.v > 0).sort((a, b) => b.v - a.v).slice(0, 6);
      const total = stacked[i];
      const b = buckets[i];
      const title = bucketSize === 1 ? fmtDateLong(b.start)
        : `${fmtDate(b.start)} – ${fmtDate(b.end)}`;
      const html = `<div class="tt-title">${title}</div>
        <div class="tt-row"><span>Total</span><b>${fmt(total)}</b></div>
        ${parts.map((p) => `<div class="tt-row"><span><i class="swatch" style="display:inline-block;background:${colorFor(p.tool)};margin-right:5px"></i>${esc(p.tool)}</span><b>${fmt(p.v)}</b></div>`).join("")}`;
      showTip(html, ev.clientX, ev.clientY);
    });
    rect.addEventListener("mouseleave", () => { hideTip(); hline.setAttribute("opacity", "0"); });

    // legend
    $("#legend-series").innerHTML = tools.map((t) => {
      const off = state.hiddenTools.has(t);
      return `<button class="legend-item ${off ? "is-off" : ""}" data-tool="${esc(t)}">
        <span class="swatch" style="background:${colorFor(t)}"></span>${esc(t)}
        <span class="mono" style="color:#667082;font-size:10.5px">${state.metric === "cost" ? fmtCost(totals.get(t)) : fmtCompact(totals.get(t))}</span>
      </button>`;
    }).join("");
    $$("#legend-series .legend-item").forEach((b) => b.addEventListener("click", () => {
      const t = b.dataset.tool;
      if (state.hiddenTools.has(t)) state.hiddenTools.delete(t); else state.hiddenTools.add(t);
      renderSeries();
    }));

    const metricLabel = state.metric === "cost" ? "Cost" : state.metric === "tokens" ? "Tokens (excl. cache)" : "Requests";
    const per = bucketSize === 1 ? "day" : bucketSize === 7 ? "week" : "30 days";
    $("#series-sub").textContent = `${metricLabel} per ${per}, stacked by tool`;
  }

  // ---- donut
  function renderDonut() {
    const el = $("#chart-donut");
    const rows = (state.data.by_tool || []).slice();
    const useCost = rows.reduce((a, r) => a + r.cost, 0) > 0;
    const val = (r) => (useCost ? r.cost : r.events);
    rows.sort((a, b) => val(b) - val(a));
    const top = rows.slice(0, 5);
    const restVal = rows.slice(5).reduce((a, r) => a + val(r), 0);
    const items = top.map((r) => ({ name: r.name, value: val(r), color: colorFor(r.name) }));
    if (restVal > 0) items.push({ name: "Other", value: restVal, color: "#4a5464" });
    const total = items.reduce((a, i) => a + i.value, 0);
    if (!total) { el.innerHTML = `<div class="empty">No usage in this range.</div>`; return; }

    const size = 196, cx = size / 2, cy = size / 2, rOut = 78, rIn = 54;
    let a0 = -Math.PI / 2, paths = "";
    items.forEach((it) => {
      const a1 = a0 + (it.value / total) * Math.PI * 2;
      const gap = items.length > 1 ? 0.012 : 0;
      paths += `<path d="${arcPath(cx, cy, rOut, rIn, a0 + gap, a1 - gap)}" fill="${it.color}" fill-opacity=".9"/>`;
      a0 = a1;
    });
    const centerLabel = useCost ? fmtCost(total) : fmtCompact(total);
    const centerSub = useCost ? "total spend" : "requests";

    el.innerHTML = `
      <svg width="${size}" height="${size}" viewBox="0 0 ${size} ${size}" role="img" aria-label="Share by tool">
        ${paths}
        <text x="${cx}" y="${cy - 2}" text-anchor="middle" fill="#e7eaf0" font-size="17" font-family="Cascadia Mono, Consolas, monospace">${centerLabel}</text>
        <text x="${cx}" y="${cy + 15}" text-anchor="middle" fill="#667082" font-size="9.5" letter-spacing=".08em" text-transform="uppercase">${centerSub}</text>
      </svg>
      <div class="donut-legend">
        ${items.map((it) => `
          <div class="donut-row">
            <span class="swatch" style="background:${it.color}"></span>
            <span class="nm" title="${esc(it.name)}">${esc(it.name)}</span>
            <span class="vl">${useCost ? fmtCost(it.value) : fmtInt(it.value)}</span>
            <span class="pc">${((it.value / total) * 100).toFixed(0)}%</span>
          </div>`).join("")}
      </div>`;
  }

  function arcPath(cx, cy, rO, rI, a0, a1) {
    const p = (r, a) => [cx + r * Math.cos(a), cy + r * Math.sin(a)];
    const large = a1 - a0 > Math.PI ? 1 : 0;
    const [x0, y0] = p(rO, a0), [x1, y1] = p(rO, a1);
    const [x2, y2] = p(rI, a1), [x3, y3] = p(rI, a0);
    return `M ${x0.toFixed(2)} ${y0.toFixed(2)} A ${rO} ${rO} 0 ${large} 1 ${x1.toFixed(2)} ${y1.toFixed(2)} L ${x2.toFixed(2)} ${y2.toFixed(2)} A ${rI} ${rI} 0 ${large} 0 ${x3.toFixed(2)} ${y3.toFixed(2)} Z`;
  }

  // ---- providers
  function renderProviders() {
    const el = $("#chart-providers");
    const rows = (state.data.by_provider || []).slice();
    const useCost = rows.reduce((a, r) => a + r.cost, 0) > 0;
    const val = (r) => (useCost ? r.cost : r.events);
    rows.sort((a, b) => val(b) - val(a));
    if (!rows.length) { el.innerHTML = `<div class="empty">No data.</div>`; return; }
    const max = Math.max(...rows.map(val), 1e-9);
    el.innerHTML = rows.slice(0, 8).map((r) => `
      <div class="bar-row">
        <span class="bar-name" title="${esc(r.name)}">${esc(r.name)}</span>
        <span class="bar-track"><span class="bar-fill" style="width:${Math.max(1.5, (val(r) / max) * 100)}%;background:${providerColor(r.name)}"></span></span>
        <span class="bar-val">${useCost ? fmtCost(val(r)) : fmtInt(val(r))}</span>
      </div>`).join("");
  }

  // ---- heatmap
  function renderHeatmap() {
    const el = $("#chart-heat");
    const days = dayRange(state.from, state.to);
    if (!days.length) { el.innerHTML = `<div class="empty">No data.</div>`; return; }
    const map = new Map((state.data.heatmap || []).map((d) => [d.day, d]));
    const max = Math.max(...days.map((d) => (map.get(d) || {}).tokens || 0), 1);
    const lead = (dayIdx(days[0]) + 6) % 7; // Monday-first
    const cells = [];
    for (let i = 0; i < lead; i++) cells.push(null);
    days.forEach((d) => cells.push({ day: d, v: (map.get(d) || {}).tokens || 0, c: (map.get(d) || {}).cost || 0 }));
    while (cells.length % 7 !== 0) cells.push(null);
    const weeks = cells.length / 7;

    let monthRow = "";
    let lastMonth = -1, spans = [];
    for (let w = 0; w < weeks; w++) {
      const first = cells[w * 7];
      const m = first ? new Date(first.day + "T00:00:00").getMonth() : -1;
      if (m !== -1 && m !== lastMonth) { spans.push({ label: new Date(2000, m, 1).toLocaleDateString("en-US", { month: "short" }), weeks: 1 }); lastMonth = m; }
      else if (spans.length) spans[spans.length - 1].weeks++;
    }
    monthRow = `<div class="heat-months" style="grid-template-columns:repeat(${weeks},11px);gap:3px">${spans.map((s) => `<span style="grid-column:span ${s.weeks};${s.weeks < 2 ? "visibility:hidden" : ""}">${s.label}</span>`).join("")}</div>`;

    const grid = cells.map((c) => {
      if (!c) return `<span class="heat-cell" style="visibility:hidden"></span>`;
      const l = c.v === 0 ? 0 : Math.min(4, 1 + Math.floor((Math.log1p(c.v) / Math.log1p(max)) * 3.99));
      return `<span class="heat-cell" data-l="${l}" data-day="${c.day}" data-v="${c.v}" data-c="${c.c}"></span>`;
    }).join("");

    el.innerHTML = `${monthRow}<div class="heat-grid" style="grid-template-columns:repeat(${weeks},11px)">${grid}</div>`;
    $("#heat-sub").textContent = "Tokens per day (incl. cache)";

    $$(".heat-cell[data-day]", el).forEach((cell) => {
      cell.addEventListener("mouseenter", (ev) => {
        const v = Number(cell.dataset.v), c = Number(cell.dataset.c);
        showTip(`<div class="tt-title">${fmtDateLong(cell.dataset.day)}</div>
          <div class="tt-row"><span>Tokens</span><b>${fmtCompact(v)}</b></div>
          <div class="tt-row"><span>Cost</span><b>${fmtCost(c)}</b></div>`, ev.clientX, ev.clientY);
      });
      cell.addEventListener("mouseleave", hideTip);
    });
  }

  // ---- top models table
  function renderTopModels() {
    const rows = (state.data.by_model || []).slice(0, 10);
    const maxTok = Math.max(...rows.map((r) => tokenTotal(r)), 1);
    if (!rows.length) { $("#tbl-top-models").innerHTML = `<div class="empty">No models in this range.</div>`; return; }
    $("#tbl-top-models").innerHTML = tableHTML({
      cols: [
        { label: "Model", cls: "name" },
        { label: "Tool" },
        { label: "Requests", cls: "num" },
        { label: "Tokens", cls: "num" },
        { label: "Cost", cls: "num" },
      ],
      rows: rows.map((r) => `<tr>
        <td class="name"><span class="trunc" title="${esc(r.model)}">${esc(r.model)}</span>
          <span class="sub">${esc(r.provider)}</span>
          <span class="mini-bar"><i style="width:${(tokenTotal(r) / maxTok) * 100}%"></i></span></td>
        <td>${(r.tools || "").split(",").filter(Boolean).map((t) => `<span class="chip">${esc(t)}</span>`).join("")}</td>
        <td class="num">${fmtInt(r.events)}</td>
        <td class="num">${fmtCompact(tokenTotal(r))}</td>
        <td class="num cost">${fmtCost(r.cost)}</td>
      </tr>`),
    });
  }

  // ---- recent
  function renderRecent() {
    const rows = (state.data.recent || []).slice(0, 12);
    if (!rows.length) { $("#tbl-recent").innerHTML = `<div class="empty">No requests in this range.</div>`; return; }
    $("#tbl-recent").innerHTML = tableHTML({
      cols: [
        { label: "Time" }, { label: "Tool" }, { label: "Model" },
        { label: "In", cls: "num" }, { label: "Out", cls: "num" },
        { label: "Cache", cls: "num" }, { label: "Cost", cls: "num" },
      ],
      rows: rows.map((r) => `<tr>
        <td class="muted mono" style="font-size:10.5px">${fmtTime(r.ts ? new Date(r.ts).toISOString() : null)}</td>
        <td><span class="swatch" style="display:inline-block;background:${colorFor(r.tool)};margin-right:6px"></span>${esc(r.tool)}</td>
        <td><span class="trunc" title="${esc(r.model)}">${esc(r.model)}</span></td>
        <td class="num">${fmtCompact(r.input_tokens)}</td>
        <td class="num">${fmtCompact(r.output_tokens)}</td>
        <td class="num dim">${fmtCompact(r.cache_read_tokens)}</td>
        <td class="num cost">${fmtCost(r.cost_usd)}</td>
      </tr>`),
    });
  }

  function tableHTML({ cols, rows }) {
    return `<div class="table-wrap"><table class="tbl"><thead><tr>${cols.map((c) => `<th class="${c.cls || ""}">${c.label}</th>`).join("")}</tr></thead><tbody>${rows.join("")}</tbody></table></div>`;
  }

  // ---- models tab
  function renderModelsTab() {
    const q = state.modelFilter.toLowerCase();
    let rows = (state.data.by_model || []).filter((r) =>
      !q || (r.model || "").toLowerCase().includes(q) || (r.provider || "").toLowerCase().includes(q) || (r.tools || "").toLowerCase().includes(q));
    const { key, dir } = state.modelsSort;
    const val = (r) => key === "model" ? (r.model || "").toLowerCase()
      : key === "provider" ? (r.provider || "").toLowerCase()
      : key === "events" ? r.events
      : key === "tokens" ? tokenTotal(r)
      : key === "input" ? r.input
      : key === "output" ? r.output
      : key === "cache" ? r.cache_read + r.cache_write
      : r.cost;
    rows.sort((a, b) => (val(a) > val(b) ? 1 : val(a) < val(b) ? -1 : 0) * dir);

    $("#models-count").textContent = `${rows.length} model${rows.length === 1 ? "" : "s"} · ${fmtInt(rows.reduce((a, r) => a + r.events, 0))} requests`;
    if (!rows.length) { $("#tbl-models").innerHTML = `<div class="empty">No models match.</div>`; return; }

    const maxTok = Math.max(...rows.map(tokenTotal), 1);
    const arrow = (k) => key === k ? `<span class="arrow">${dir > 0 ? "▲" : "▼"}</span>` : "";
    const th = (k, label, cls = "") => `<th class="sortable ${cls}" data-sort="${k}">${label}${arrow(k)}</th>`;

    $("#tbl-models").innerHTML = `<div class="table-wrap"><table class="tbl">
      <thead><tr>
        ${th("model", "Model")}${th("provider", "Provider")}
        <th>Tools</th>${th("events", "Req", "num")}${th("input", "In", "num")}
        ${th("output", "Out", "num")}${th("cache", "Cache", "num")}${th("cost", "Cost", "num")}
        <th>Last used</th>
      </tr></thead>
      <tbody>${rows.map((r) => `<tr>
        <td class="name"><span class="trunc" title="${esc(r.model)}">${esc(r.model)}</span>
          <span class="mini-bar"><i style="width:${(tokenTotal(r) / maxTok) * 100}%"></i></span></td>
        <td class="muted">${esc(r.provider)}</td>
        <td>${(r.tools || "").split(",").filter(Boolean).map((t) => `<span class="chip">${esc(t)}</span>`).join("")}</td>
        <td class="num">${fmtInt(r.events)}</td>
        <td class="num">${fmtCompact(r.input)}</td>
        <td class="num">${fmtCompact(r.output)}</td>
        <td class="num dim">${fmtCompact(r.cache_read + r.cache_write)}</td>
        <td class="num cost">${fmtCost(r.cost)}</td>
        <td class="muted" style="font-size:11px">${r.last ? fmtTime(r.last) : "—"}</td>
      </tr>`).join("")}</tbody></table></div>`;

    $$("#tbl-models th.sortable").forEach((el) => el.addEventListener("click", () => {
      const k = el.dataset.sort;
      if (state.modelsSort.key === k) state.modelsSort.dir *= -1;
      else state.modelsSort = { key: k, dir: k === "model" || k === "provider" ? 1 : -1 };
      renderModelsTab();
    }));
  }

  // ---- tools tab
  function renderToolsTab() {
    const byTool = state.data.by_tool || [];
    const sources = state.data.sources || [];
    const models = state.data.by_model || [];
    const maxCost = Math.max(...byTool.map((t) => t.cost), 1e-9);
    const totalCost = byTool.reduce((a, t) => a + t.cost, 0) || 1;

    const cards = byTool.map((t) => {
      const mine = models.filter((m) => (m.tools || "").split(",").includes(t.name))
        .sort((a, b) => b.cost - a.cost).slice(0, 4);
      return `<div class="tool-card">
        <div class="tc-head"><span class="dot" style="background:${colorFor(t.name)}"></span>
          <span class="tc-name">${esc(t.name)}</span></div>
        <div class="tc-cost">${fmtCost(t.cost)}</div>
        <div class="tc-req">${fmtInt(t.events)} requests · ${((t.cost / totalCost) * 100).toFixed(1)}% of spend</div>
        <div class="mini-bar" style="margin-top:10px"><i style="width:${(t.cost / maxCost) * 100}%;background:${colorFor(t.name)}"></i></div>
        <div class="tc-rows">
          <div class="tc-row"><span>Tokens</span><b>${fmtCompact(tokenTotal(t))}</b></div>
          <div class="tc-row"><span>In / out</span><b>${fmtCompact(t.input)} / ${fmtCompact(t.output)}</b></div>
          <div class="tc-row"><span>Cache read</span><b>${fmtCompact(t.cache_read)}</b></div>
          <div class="tc-row"><span>Last used</span><b>${t.last ? fmtDateLong(t.last.slice(0, 10)) : "—"}</b></div>
        </div>
        <div class="tc-models">${mine.map((m) => `<div><span title="${esc(m.model)}">${esc(m.model)}</span><span>${fmtCost(m.cost)}</span></div>`).join("")}</div>
      </div>`;
    });

    // tools that are installed but produced no token data
    const known = new Set(byTool.map((t) => t.name));
    sources.filter((s) => !known.has(s.tool)).forEach((s) => {
      cards.push(`<div class="tool-card is-empty">
        <div class="tc-head"><span class="dot" style="background:#59636f"></span>
          <span class="tc-name">${esc(s.tool)}</span></div>
        <div class="tc-cost" style="color:#59636f">—</div>
        <div class="tc-req">detected, no token data</div>
        <div class="tc-rows"><div class="tc-row"><span>${esc(s.message || "")}</span></div></div>
      </div>`);
    });

    $("#tool-cards").innerHTML = cards.join("") || `<div class="empty">No tools found.</div>`;

    // tool × model table
    const rows = models.slice().sort((a, b) => b.cost - a.cost);
    const maxTok = Math.max(...rows.map(tokenTotal), 1);
    $("#tbl-tool-models").innerHTML = tableHTML({
      cols: [{ label: "Tool" }, { label: "Model" }, { label: "Provider" }, { label: "Req", cls: "num" }, { label: "Tokens", cls: "num" }, { label: "Cost", cls: "num" }],
      rows: rows.map((r) => `<tr>
        <td>${(r.tools || "").split(",").filter(Boolean).map((t) => `<span class="chip"><span class="swatch" style="display:inline-block;background:${colorFor(t)};margin-right:4px"></span>${esc(t)}</span>`).join("")}</td>
        <td class="name"><span class="trunc" title="${esc(r.model)}">${esc(r.model)}</span>
          <span class="mini-bar"><i style="width:${(tokenTotal(r) / maxTok) * 100}%"></i></span></td>
        <td class="muted">${esc(r.provider)}</td>
        <td class="num">${fmtInt(r.events)}</td>
        <td class="num">${fmtCompact(tokenTotal(r))}</td>
        <td class="num cost">${fmtCost(r.cost)}</td>
      </tr>`),
    });
  }

  // ---- sources
  function renderSourcesTab() {
    const sources = state.data.sources || [];
    const statusText = { ok: "tracked", partial: "partial", empty: "no data", missing: "not found", error: "error" };
    $("#source-cards").innerHTML = sources.map((s) => `
      <div class="source-card">
        <div class="sc-head">
          <div class="sc-tool"><span class="status-dot status-${esc(s.status)}"></span>${esc(s.tool)}</div>
          <span class="sc-kind">${esc(s.kind)}</span>
        </div>
        <div class="sc-msg">${esc(s.message || statusText[s.status] || s.status)}</div>
        <div class="sc-path">${esc(s.path || "")}</div>
        <div class="sc-stats">
          <div class="sc-stat"><span>events</span><b>${fmtInt(s.events)}</b></div>
          <div class="sc-stat"><span>sessions</span><b>${fmtInt(s.sessions)}</b></div>
          <div class="sc-stat"><span>size</span><b>${s.bytes ? (s.bytes / 1048576).toFixed(1) + " MB" : "—"}</b></div>
          <div class="sc-stat"><span>status</span><b>${statusText[s.status] || esc(s.status)}</b></div>
        </div>
      </div>`).join("") || `<div class="empty">No sources scanned yet.</div>`;
    renderInventory();
  }

  // ---- inventory (every AI tool detected on this PC)
  function renderInventory() {
    const inv = state.data.inventory || [];
    const el = $("#tbl-inventory");
    if (!el) return;
    if (!inv.length) { el.innerHTML = `<div class="empty">Inventory not scanned yet.</div>`; return; }
    const tracked = inv.filter((t) => t.status === "tracked").length;
    const known = (state.data.meta && state.data.meta.tools_known) || inv.length;
    $("#inventory-sub").textContent =
      `${tracked} tracked · ${inv.length - tracked} detected (of ${known} known locations) · no numbers invented where a tool stores none`;
    const label = { tracked: "tracked", partial: "partial", detected: "detected", "not-installed": "not installed" };
    el.innerHTML = tableHTML({
      cols: [{ label: "Tool" }, { label: "Category" }, { label: "Provider" }, { label: "Status" },
        { label: "Events", cls: "num" }, { label: "Data on disk", cls: "num" }, { label: "Last activity" }, { label: "Note" }],
      rows: inv.map((t) => `<tr>
        <td class="name">${esc(t.name)}</td>
        <td class="muted">${esc(t.category)}</td>
        <td class="muted">${esc(t.provider || "—")}</td>
        <td><span class="inv-status st-${esc(t.status)}">${label[t.status] || esc(t.status)}</span></td>
        <td class="num">${t.status === "tracked" ? fmtInt(t.events) : "—"}</td>
        <td class="num">${t.bytes ? fmtBytes(t.bytes) : "—"}</td>
        <td class="muted" style="font-size:11px">${t.last_activity ? fmtTime(t.last_activity) : "—"}</td>
        <td class="muted" style="font-size:11px"><span class="trunc" style="max-width:360px" title="${esc((t.note || "") + "  ·  " + (t.paths || ""))}">${esc(t.note || "")}</span></td>
      </tr>`),
    });
  }

  // ---- sessions
  async function loadSessions() {
    try {
      const data = await api("/api/sessions?limit=200&" + qs());
      const rows = data.rows || [];
      $("#sessions-sub").textContent = `${rows.length} session${rows.length === 1 ? "" : "s"} in range · newest first`;
      if (!rows.length) { $("#tbl-sessions").innerHTML = `<div class="empty">No sessions recorded in this range.</div>`; return; }
      $("#tbl-sessions").innerHTML = tableHTML({
        cols: [{ label: "Tool" }, { label: "Project" }, { label: "Started" }, { label: "Duration" }, { label: "Req", cls: "num" }, { label: "Tokens", cls: "num" }, { label: "Cost", cls: "num" }, { label: "Cost basis" }],
        rows: rows.map((r) => {
          const proj = (r.project || "").replace(/[\\/]+$/, "");
          const short = shortPath(proj);
          return `<tr>
            <td><span class="swatch" style="display:inline-block;background:${colorFor(r.tool)};margin-right:6px"></span>${esc(r.tool)}</td>
            <td class="name"><span class="trunc" title="${esc(proj)}">${esc(short)}</span>
              <span class="sub">${esc((r.models || "").split(",").slice(0, 2).join(" · "))}</span></td>
            <td class="muted" style="font-size:11px">${r.start ? fmtTime(r.start) : "—"}</td>
            <td class="muted">${fmtDuration(r.start, r.end)}</td>
            <td class="num">${fmtInt(r.events)}</td>
            <td class="num">${fmtCompact(r.tokens)}</td>
            <td class="num cost">${fmtCost(r.cost)}</td>
            <td>${badges(r.cost_sources)}</td>
          </tr>`;
        }),
      });
    } catch (e) { toast("Sessions: " + e.message, true); }
  }

  // ---- events
  async function loadEvents(reset) {
    try {
      if (reset) { state.events = []; state.eventsOffset = 0; }
      const data = await api(`/api/events?limit=150&offset=${state.eventsOffset}&` + qs());
      const rows = data.rows || [];
      state.events = state.events.concat(rows);
      state.eventsOffset += rows.length;
      $("#events-sub").textContent = `${fmtInt(state.events.length)} loaded · newest first`;
      $("#btn-more").classList.toggle("hidden", rows.length < 150);
      if (!state.events.length) { $("#tbl-events").innerHTML = `<div class="empty">No events in this range.</div>`; return; }
      $("#tbl-events").innerHTML = tableHTML({
        cols: [{ label: "Time" }, { label: "Tool" }, { label: "Project" }, { label: "Model" }, { label: "In", cls: "num" }, { label: "Out", cls: "num" }, { label: "Cache R", cls: "num" }, { label: "Cache W", cls: "num" }, { label: "Cost", cls: "num" }, { label: "Cost source" }],
        rows: state.events.map((r) => `<tr>
          <td class="muted mono" style="font-size:10.5px">${r.ts_iso ? fmtTime(r.ts_iso) : "—"}</td>
          <td><span class="swatch" style="display:inline-block;background:${colorFor(r.tool)};margin-right:6px"></span>${esc(r.tool)}</td>
          <td><span class="trunc" style="max-width:130px" title="${esc(r.project || "")}">${esc(shortPath(r.project))}</span><span class="sub mono">${esc((r.session_id || "").slice(0, 8))}</span></td>
          <td><span class="trunc" title="${esc(r.model)}">${esc(r.model)}</span><span class="sub">${esc(r.provider)}</span></td>
          <td class="num">${fmtCompact(r.input_tokens)}</td>
          <td class="num">${fmtCompact(r.output_tokens)}</td>
          <td class="num dim">${fmtCompact(r.cache_read_tokens)}</td>
          <td class="num dim">${fmtCompact(r.cache_write_tokens)}</td>
          <td class="num cost">${fmtCost(r.cost_usd)}</td>
          <td><span class="badge ${esc(r.cost_source)}">${esc(r.cost_source)}</span></td>
        </tr>`),
      });
    } catch (e) { toast("Events: " + e.message, true); }
  }

  // ---------------------------------------------------------------- tabs
  const TITLES = {
    overview: ["Overview", ""],
    models: ["Models", "Every model, across every tool"],
    tools: ["Tools", "Usage and spend per application"],
    sessions: ["Sessions", "Conversation-level totals"],
    events: ["Events", "Raw normalized requests"],
    sources: ["Sources", "What is read, what is missing, and every tool detected"],
  };

  function setTab(tab) {
    state.tab = tab;
    if (location.hash !== "#" + tab) history.replaceState(null, "", "#" + tab);
    $$("#nav .nav-item").forEach((b) => b.classList.toggle("is-active", b.dataset.tab === tab));
    $$(".view").forEach((v) => v.classList.toggle("hidden", v.id !== "view-" + tab));
    const [title, sub] = TITLES[tab] || ["", ""];
    $("#page-title").textContent = title;
    if (sub) $("#page-sub").textContent = sub;
    else if (state.data) renderHeader();
    if (tab === "overview" && state.data) requestAnimationFrame(renderSeries);
    if (tab === "sessions") loadSessions();
    if (tab === "events") loadEvents(true);
    window.scrollTo({ top: 0, behavior: "smooth" });
  }

  // ---------------------------------------------------------------- events
  function bind() {
    $$("#nav .nav-item").forEach((b) => b.addEventListener("click", () => setTab(b.dataset.tab)));
    $$("[data-goto]").forEach((b) => b.addEventListener("click", () => setTab(b.dataset.goto)));

    $("#presets").addEventListener("click", (ev) => {
      const btn = ev.target.closest("button[data-preset]");
      if (!btn) return;
      const p = btn.dataset.preset;
      state.preset = p;
      if (p === "all") { state.from = null; state.to = null; }
      else {
        const days = parseInt(p, 10);
        const to = new Date();
        const from = new Date(); from.setDate(from.getDate() - days + 1);
        state.from = isoLocal(from); state.to = isoLocal(to);
      }
      syncInputs();
      load();
    });

    $("#metric").addEventListener("click", (ev) => {
      const btn = ev.target.closest("button[data-metric]");
      if (!btn) return;
      state.metric = btn.dataset.metric;
      $$("#metric button").forEach((b) => b.classList.toggle("is-active", b === btn));
      if (state.data) renderSeries();
    });

    $("#f-from").addEventListener("change", (e) => { state.from = e.target.value; state.preset = ""; syncInputs(); load(); });
    $("#f-to").addEventListener("change", (e) => { state.to = e.target.value; state.preset = ""; syncInputs(); load(); });
    $("#f-tool").addEventListener("change", (e) => { state.tool = e.target.value; load(); });
    $("#f-provider").addEventListener("change", (e) => { state.provider = e.target.value; load(); });
    $("#f-model").addEventListener("change", (e) => { state.model = e.target.value; load(); });

    $("#btn-reset").addEventListener("click", () => {
      state.tool = state.provider = state.model = "";
      state.preset = "all"; state.from = null; state.to = null;
      state.hiddenTools.clear();
      syncInputs();
      load();
    });

    $("#model-search").addEventListener("input", (e) => {
      state.modelFilter = e.target.value;
      if (state.data) renderModelsTab();
    });

    $("#btn-more").addEventListener("click", () => loadEvents(false));

    $("#btn-export").addEventListener("click", () => {
      window.location.href = "/api/export.csv?" + qs();
    });

    $("#btn-scan").addEventListener("click", async () => {
      const btn = $("#btn-scan");
      btn.disabled = true;
      btn.textContent = "Scanning…";
      try {
        const res = await api("/api/scan", { method: "POST" });
        toast(`Scanned ${fmtInt(res.total_events)} events in ${res.seconds}s · ${fmtCost(res.total_cost)} tracked`);
        await load();
      } catch (e) {
        toast("Scan failed: " + e.message, true);
      } finally {
        btn.disabled = false;
        btn.textContent = "Scan now";
      }
    });

    let rT = null;
    window.addEventListener("resize", () => {
      clearTimeout(rT);
      rT = setTimeout(() => { if (state.data && state.tab === "overview") renderSeries(); }, 180);
    });

    document.addEventListener("visibilitychange", () => {
      if (document.hidden) return;
      if (!ws || ws.readyState !== WebSocket.OPEN) {
        connectWS();
        if (state.data) load();
      }
    });
  }

  // ---------------------------------------------------------------- init
  bind();
  setLive("off", "connecting…");
  connectWS();
  const initialTab = (location.hash || "").replace(/^#/, "");
  if (TITLES[initialTab]) setTab(initialTab);
  window.addEventListener("hashchange", () => {
    const h = (location.hash || "").replace(/^#/, "");
    if (TITLES[h] && h !== state.tab) setTab(h);
  });
  load();
})();

#!/usr/bin/env python3
"""Builds dashboard.html from checks_log.jsonl. Run: python3 dashboard.py"""
import json, os, html
from datetime import datetime
from zoneinfo import ZoneInfo
_HERE = os.path.dirname(os.path.realpath(__file__))
REPO = os.environ.get("FD_REPO") or os.path.dirname(_HERE)
D = os.environ.get("FD_DATA_DIR") or os.path.join(REPO, "data")
OUT = os.environ.get("FD_OUT") or os.path.join(REPO, "index.html")
RUN_URL = "https://github.com/DarkJlo/filter-desk-dashboard/actions/workflows/scan.yml"
TZ = ZoneInfo("America/Phoenix")

def load():
    rows = []
    for line in open(os.path.join(D, "checks_log.jsonl")):
        try: e = json.loads(line)
        except Exception: continue
        if e.get("verdict") not in ("PASS", "KILL", "ERROR"): continue  # skip sub-tool runs
        rows.append(e)
    return rows

def load_archive():
    """2026-12-20: rows moved out of checks_log.jsonl by scanner/archive_checks.py (data/archive/*.jsonl).
    Missing archive dir = nothing archived, so old behavior is unchanged."""
    rows = []
    adir = os.path.join(D, "archive")
    if not os.path.isdir(adir): return rows
    for fn in sorted(os.listdir(adir)):
        if not (fn.startswith("checks_log") and fn.endswith(".jsonl")): continue
        for line in open(os.path.join(adir, fn)):
            try: e = json.loads(line)
            except Exception: continue
            if e.get("verdict") not in ("PASS", "KILL", "ERROR"): continue
            rows.append(e)
    return rows

NAMES = os.path.join(D, "names.json")
def find_name(e):
    def walk(o):
        if isinstance(o, dict):
            if isinstance(o.get("symbol"), str) and o["symbol"]: return o["symbol"], o.get("name") or ""
            for v in o.values():
                r = walk(v)
                if r: return r
        elif isinstance(o, list):
            for v in o[:5]:
                r = walk(v)
                if r: return r
    return walk(e.get("metrics") or {})

def names_for(rows):
    try: cache = json.load(open(NAMES))
    except Exception: cache = {}
    for r in rows:
        if r["mint"] not in cache:
            n = find_name(r)
            if n: cache[r["mint"]] = list(n)
    missing = list({r["mint"] for r in rows if r["mint"] not in cache})
    try:
        import requests
        for i in range(0, len(missing), 30):
            for p in requests.get("https://api.dexscreener.com/tokens/v1/solana/" + ",".join(missing[i:i+30]), timeout=10).json() or []:
                b = p.get("baseToken") or {}
                if b.get("address") in missing and b.get("address") not in cache:
                    cache[b["address"]] = [b.get("symbol") or "", b.get("name") or ""]
    except Exception: pass
    json.dump(cache, open(NAMES, "w"))
    return cache

def num(v, f="{:.1f}"):
    try: return f.format(float(v))
    except Exception: return "—"

def filter_version():
    """Current rules version, read from filter_desk.py without importing it (avoids circular import)."""
    import re
    try:
        m = re.search(r'^FILTER_VERSION\s*=\s*"([^"]+)"', open(os.path.join(_HERE, "filter_desk.py")).read(), re.M)
        return m.group(1) if m else "unknown"
    except Exception: return "unknown"

def _fd():
    """filter_desk, imported lazily (it imports this module lazily too). None if unavailable."""
    try:
        import filter_desk
        return filter_desk
    except Exception:
        return None

def action_of(r, m, tt_rec):
    """r10.6 (action, reasons, exit plan text) for a PASS row; legacy rows are re-derived with today's BUY rules."""
    act, ar, ep = m.get("action") or r.get("action"), m.get("action_reasons") or [], (m.get("exit_plan") or {}).get("text")
    fd = _fd()
    if not act and fd:
        act, ar = fd.pass_action(m, tt=tt_rec)
        ar = ar + ["(re-derived with r10.6 rules)"]
    if act == "BUY" and not ep and fd: ep = (fd.exit_plan(m.get("fdv"), r["timestamp"]) or {}).get("text")
    return act, ar, ep

def action_html(act, ar):
    if not act: return ""
    cls = "act-buy" if act == "BUY" else "act-skip"
    tip = html.escape("; ".join(ar or []), quote=True)
    return f'<span class="pill {cls}" title="r10.6 action: {tip}">{act}</span> '

STATUS_COL = {"WINNER": "#26d07c", "RUGGED": "#f6465d", "DEAD": "#f0b90b"}

def oc_badge(OC, mint):
    t = OC["tokens"].get(mint)
    if not t or t.get("cur_mult") is None: return ""
    col = STATUS_COL.get(t["status"], "#9aa4b2")
    return f' <span class="nm" style="color:{col}" title="outcome: peak {t.get("peak_mult",0):.2f}x">{t["status"]} {t["cur_mult"]:.2f}x</span>'

def warn_html(w):
    """Colour a warning; bundler WARN band (10-20%) is highlighted so it is visible before it becomes a KILL."""
    col = "#f0b90b" if w.startswith(("BUNDLER WARN", "BUNDLE WARN", "LOPSIDED WARN", "FUNDING WARN", "bundled launch", "FLAT WARN", "TRADER CLUSTER WARN")) else "#9aa4b2"
    if w.startswith("\U0001F6A9 FUNDER CLUSTER"): col = "#f6465d"
    elif w.startswith("Fresh buyers:"): col = "#b8962e"
    return f'<span style="color:{col}">{html.escape(w)}</span>'

try:
    import sys as _sys
    if _HERE not in _sys.path: _sys.path.insert(0, _HERE)
    import top_traders as _tt   # r10.4 tier helpers (pure functions; no network at import)
except Exception:  # pragma: no cover
    _tt = None
LEGACY_TT_PREFIX = ("TRADER CLUSTER WARN", "\U0001F6A9 FUNDER CLUSTER", "Fresh buyers:")

def record_tier(r, m):
    """r10.4 trader tier of a logged PASS ('funder' | 'fresh' | None), legacy trader_cluster re-read from stored numbers."""
    if not _tt: return None
    tt = r.get("top_traders") or m.get("top_traders")
    tags = m.get("warn_tags")
    if tags is None:
        tags = ["trader_cluster" for w in (m.get("warns") or []) if w.startswith("TRADER CLUSTER WARN")]
    return _tt.trader_tier(tt, tags)

def tier_html(tier, tt):
    """HIGH = red banner at the top of the card; LOW = amber/grey note."""
    if not tier or not _tt: return ""
    txt = html.escape(_tt.tier_warn(tier, tt if (tt and tt.get("n")) else None))
    if tier == _tt.TIER_FUNDER:
        return (f'<div style="background:#3b1216;border:1px solid #f6465d;color:#ff6b7f;font-weight:700;border-radius:6px;'
                f'padding:4px 8px;margin:2px 0 4px" title="r10.4 HIGH tier: shared non-exchange funder among top traders. Verdict stays PASS below 12/15 (r10.5: 12+ of 15 sharing one funder is a KILL); entry-watch alerts are suppressed.">{txt}</div>')
    return f'<div style="color:#c9a227;font-size:12px;margin:2px 0" title="r10.4 LOW tier: fresh wallets but no shared funder (annotation only)">{txt}</div>'

def traders_html(tt, tier=None):
    """r10.2 top-traders line on a PASS (older records have none -> nothing shown)."""
    if not tt or not tt.get("line"): return ""
    hot = tier is not None
    tip = "top 15 traders by USD volume in GeckoTerminal's recent trades (last 300, 24h max); age/funder/balance via Helius"
    if tt.get("shared_funder"): tip += " · biggest shared funder " + tt["shared_funder"]
    if tt.get("helius_credits_est") is not None: tip += f" · ~{tt['helius_credits_est']} Helius credits"
    col = "#f6465d" if tier == "funder" else ("#b8962e" if hot else "#6b7280")
    line = tt["line"]
    if "tier:" not in line and tier: line += " \u00b7 tier: " + ("HIGH (funder cluster)" if tier == "funder" else "LOW (fresh buyers, no shared funder)")
    return f'<br><span class="nm" style="color:{col};font-size:11px" title="{html.escape(tip)}">{html.escape(line)}</span>'

ENTRY_BADGE = {"OK": ("entry-ok", "ENTRY OK"), "WAIT": ("entry-wait", "WAIT"), "UNKNOWN": ("entry-unk", "ENTRY ?")}

def entry_badge(label, reasons):
    """r10 entry-timing badge on a PASS (older records have no label -> nothing shown)."""
    if not label: return ""
    cls, txt = ENTRY_BADGE.get(label, ENTRY_BADGE["UNKNOWN"])
    tip = html.escape("entry timing: " + ("; ".join(reasons or []) or label))
    return f' <span class="pill {cls}" title="{tip}">{txt}</span>'

# ---------------- entry watch (scanner/entry_watch.py, hourly) ----------------
WATCH_STYLE = {"watching": ("entry-unk", "watching"), "flipped": ("entry-ok", "flipped OK"), "expired": ("entry-unk", "watch expired"),
               "killed": ("entry-unk", "watch: killed"), "low_liq": ("entry-wait", "watch: low liq"),
               "suppressed": ("entry-sup", "OK suppressed")}   # r10.3 gate: flip had risk flags, no issue opened

def load_watch():
    try: return json.load(open(os.path.join(D, "entry_watch.json")))
    except Exception: return {}

def _mst(s, fmt="%b %d %H:%M"):
    try: return datetime.fromisoformat(s).astimezone(TZ).strftime(fmt)
    except Exception: return "—"

def watch_badge(rec):
    """Small pill on a WAIT/UNKNOWN pass: watching / flipped OK at <time MST> / expired."""
    if not rec: return ""
    st = rec.get("status") or "watching"
    cls, txt = WATCH_STYLE.get(st, WATCH_STYLE["watching"])
    if st == "flipped": txt = "flipped OK " + _mst(rec.get("flipped_at")) + " MST"
    if st == "suppressed": txt = "OK suppressed " + _mst(rec.get("suppressed_at")) + " MST"
    tip = "entry watch (hourly re-check): " + st + " · now " + str(rec.get("label") or "—") + " · " + "; ".join(rec.get("reasons") or [])
    tip += " · last check " + _mst(rec.get("last_check")) + " MST"
    g = rec.get("gate") or {}
    if g.get("reasons"): tip += " · GATE: " + " | ".join(g["reasons"])
    elif g.get("flags"): tip += " · flags: " + g["flags"]
    return f' <span class="pill {cls}" style="font-weight:500" title="{html.escape(tip)}">{html.escape(txt)}</span>'

def watch_html(W):
    T = W.get("tokens") or {}
    if not T: return ""
    order = {"flipped": 0, "suppressed": 1, "watching": 2, "low_liq": 3, "killed": 4, "expired": 5}
    rows = ""
    for m, r in sorted(T.items(), key=lambda kv: (order.get(kv[1].get("status"), 9), kv[1].get("first_wait") or "")):
        lab = r.get("label")
        lab_html = entry_badge(lab, r.get("reasons")) if lab else '<span class="nm">—</span>'
        iss = r.get("issue")
        iss_html = f'<a href="https://github.com/DarkJlo/filter-desk-dashboard/issues/{iss}" target="_blank">#{iss}</a>' if iss else ""
        flip = ""
        if r.get("flipped_at"):
            flip = _mst(r["flipped_at"]) + " · FDV $" + num(r.get("fdv_at_flip"), "{:,.0f}") + " · liq $" + num(r.get("liq_at_flip"), "{:,.0f}")
        g = r.get("gate") or {}
        if r.get("status") == "suppressed":
            flip += ' <span style="color:#f6465d">no issue: ' + html.escape("; ".join(r.get("suppressed_reasons") or g.get("reasons") or [])) + "</span>"
        elif g.get("block"):
            flip += ' <span style="color:#f6465d">gate would block now: ' + html.escape("; ".join(g.get("reasons") or [])) + "</span>"
        elif g.get("flags"):
            flip += ' <span style="color:#f0b90b">flags: ' + html.escape(g["flags"]) + "</span>"
        rows += (f'<tr><td><a href="https://dexscreener.com/solana/{m}" target="_blank" title="{m}"><b>{html.escape(r.get("symbol") or m[:6])}</b></a></td>'
                 f'<td>{watch_badge(r)}</td><td>{lab_html}</td><td class="r">{html.escape("; ".join(r.get("reasons") or []))}</td>'
                 f'<td>{_mst(r.get("first_wait"))}</td><td>{_mst(r.get("last_check"))}</td><td>{flip or "—"} {iss_html}</td></tr>')
    upd = _mst(W.get("updated"), "%b %d %H:%M MST")
    return (f'<h2>Entry watch <span class="nm" style="font-size:12px">updated {upd} · hourly at :47 · WAIT/ENTRY ? passes from the last 24h are re-checked; '
            f'first flip to ENTRY OK opens a GitHub issue that @mentions DarkJlo, only when the PASS action is BUY (r10.6 gate: SKIP = funder cluster, top traders unchecked, flat holders unless fresh-only, liquidity under $30K; also 3+ prior KILLs)</span></h2>'
            f'<table class="small" style="margin-bottom:22px"><thead><tr><th>Token</th><th>Watch</th><th>Label now</th><th>Reasons</th>'
            f'<th>First WAIT (MST)</th><th>Last check</th><th>Flipped (MST) · at flip</th></tr></thead><tbody>{rows}</tbody></table>')

SRC_SHORT = {"jup-trend-1h": "jupT1h", "jup-trend-6h": "jupT6h", "jup-traded-1h": "jupV1h",
             "gecko-trend-5m": "gkT5m", "gecko-trend-1h": "gkT1h", "gecko-trend-6h": "gkT6h", "gecko-trend-24h": "gkT24h",
             "gecko-new": "gkNew", "gecko-top-vol": "gkVol", "dex-search": "dxSearch", "dex-profiles": "dxProfile",
             "dex-boosts-latest": "dxBoost", "dex-boosts-top": "dxBoostTop"}

def src_html(r, m):
    """r10.1 feed tags under the token name. Older records: fall back to metrics.source (new/older) or nothing."""
    tags = r.get("sources") or m.get("sources")
    if not tags:
        s0 = m.get("source")
        return f'<br><span class="src">src {html.escape(s0)}</span>' if isinstance(s0, str) and s0 else ""
    trend = sum(1 for t in tags if t.startswith(("jup-", "gecko-trend")))
    short = " ".join(SRC_SHORT.get(t, t) for t in tags[:4]) + (f" +{len(tags)-4}" if len(tags) > 4 else "")
    tip = html.escape("sources: " + ", ".join(tags))
    hot = ' class="src hot"' if trend >= 2 else ' class="src"'
    return f'<br><span{hot} title="{tip}">src {html.escape(short)}</span>'

def load_all():
    """Every log entry incl. sub-tool runs (BUNDLERS/TRACE/BUNDLE) grouped by mint, oldest first."""
    by = {}
    lines = []
    adir = os.path.join(D, "archive")   # 2026-12-20: include rows archived by scanner/archive_checks.py
    if os.path.isdir(adir):
        for fn in sorted(os.listdir(adir)):
            if fn.startswith("checks_log") and fn.endswith(".jsonl"):
                lines += open(os.path.join(adir, fn)).readlines()
    lines += open(os.path.join(D, "checks_log.jsonl")).readlines()
    for line in lines:
        try: e = json.loads(line)
        except Exception: continue
        by.setdefault(e.get("mint"), []).append(e)
    for m in by: by[m].sort(key=lambda e: e.get("timestamp") or "")
    return by

LOPSIDED_SOFT_MIN_AGE_H, LOPSIDED_SOFT_MIN_RATIO = 4.0, 0.38   # mirror of filter_desk r8 gate

def today_rules(t, entries):
    """Would the CURRENT rules kill this pass? Inferred from later check logs (bundler %, bundle, rechecks)."""
    t0 = t["t0"]; later = [e for e in entries if e["timestamp"] >= t0]
    if not later: return ""
    notes, kill = [], False
    bp = [((e.get("metrics") or {}).get("bundler") or {}).get("bundler_pct") for e in later]
    bp = [(x, e["timestamp"]) for x, e in zip(bp, later) if x is not None]
    if bp:
        x, when = max(bp)
        dh = (datetime.fromisoformat(when) - datetime.fromisoformat(t0)).total_seconds() / 3600
        lag = f" ({dh:.0f}h after pass)" if dh >= 1 else ""
        if x >= 20: notes.append(f"KILL: bundlers {x:.0f}% ≥ 20%{lag}"); kill = True
        elif x >= 10: notes.append(f"warn: bundlers {x:.0f}%{lag}")
    full = [e for e in later if e.get("verdict") in ("PASS", "KILL") and e["timestamp"] > t0]
    if full:
        e = full[-1]; m = e.get("metrics") or {}
        rs = [r for r in e.get("reasons") or [] if not r.startswith("missing data")]
        b, s_ = m.get("buys_h24"), m.get("sells_h24"); age = (m.get("pair_age_min") or 0) / 60
        if b and s_ is not None and age >= LOPSIDED_SOFT_MIN_AGE_H and LOPSIDED_SOFT_MIN_RATIO <= s_ / b < 0.5:
            if any(r.startswith("lopsided") for r in rs): notes.append("lopsided → WARN under r8")
            rs = [r for r in rs if not r.startswith("lopsided")]   # r8 turns this into a WARN
        rs = [r for r in rs if not r.startswith("bundlers")]
        when = datetime.fromisoformat(e["timestamp"]).astimezone(TZ).strftime("%b %d %H:%M")
        if rs: notes.append(f"recheck {when}: KILL ({'; '.join(rs[:2])})"); kill = True
        elif e.get("verdict") == "KILL" and not rs:
            notes.append(f"recheck {when}: would PASS under r8" if (e.get("reasons") or [None])[0] and
                         not all(r.startswith("missing data") for r in e["reasons"]) else f"recheck {when}: data gap only")
    col = "#f6465d" if kill else "#9aa4b2"
    return f'<span style="color:{col}">{html.escape(" · ".join(notes))}</span>' if notes else ""

def _age(t0):
    h = (datetime.now().astimezone() - datetime.fromisoformat(t0)).total_seconds() / 3600
    return f"{h:.0f}h" if h < 48 else f"{h/24:.1f}d"

def outcomes_html(OC):
    S = OC.get("summary") or {}
    if not S: return ""
    P, K = S.get("pass") or {}, S.get("kill_control") or {}
    pct = lambda v: "—" if v is None else f"{v}%"
    mx = lambda v: "—" if v is None else f"{v:.2f}x"
    def card(label, val, sub, col="#fff"):
        return f'<div class="card"><span>{label}</span><b style="color:{col}">{val}</b><div class="nm">{sub}</div></div>'
    cards = (card("Pass hit 2x", pct(P.get("hit2x")), f'n={P.get("tracked",0)} strict passes', "#26d07c")
             + card("Pass rug/dead", pct(P.get("rugged_or_dead")), f'rugged {pct(P.get("rugged"))}', "#f6465d")
             + card("Kill-control hit 2x", pct(K.get("hit2x")), f'n={K.get("tracked",0)} random kills')
             + card("Kill-control rug/dead", pct(K.get("rugged_or_dead")), f'rugged {pct(K.get("rugged"))}')
             + card("Median peak", f'{mx(P.get("median_peak"))}', f'control {mx(K.get("median_peak"))}')
             + card("Median now", f'{mx(P.get("median_cur"))}', f'control {mx(K.get("median_cur"))}'))
    seg = []
    for g, lab in (("pass_clean", "clean at entry"), ("pass_warn", "warn at entry"), ("pass_never_warn", "never warned"),
                   ("pass_warn_any", "warned on any pass check"), ("pass_degraded", "RugCheck-down pass"),
                   ("pass_high_risk", "HIGH RISK (funder cluster)"), ("pass_entry_ok", "entry OK"), ("pass_entry_wait", "entry WAIT"), ("pass_entry_unknown", "entry ?")):
        x = S.get(g) or {}
        if x.get("tracked"): seg.append(f'{lab}: n={x["tracked"]} · 2x {x["hit2x"]}% · rug/dead {x["rugged_or_dead"]}% · med peak {mx(x.get("median_peak"))}')
    by = load_all()
    f = lambda t, k: (f'{t[k]:.2f}x' if t.get(k) is not None else "—")
    TAGS = [("BUNDLER WARN", "bundler"), ("BUNDLE WARN", "bundle"), ("FUNDING WARN", "funding"), ("LOPSIDED WARN", "lopsided"),
            ("bundled launch", "bundled launch"), ("FLAT WARN", "flat"),
            ("\U0001F6A9 FUNDER CLUSTER", "\U0001F6A9 FUNDER CLUSTER"), ("Fresh buyers:", "fresh buyers"), ("TRADER CLUSTER WARN", "trader cluster (legacy)"),
            ("rugcheck unavailable", "RC down"), ("LP lock unverified", "LP unverified")]
    rows = ""
    for m, t in sorted(OC["tokens"].items(), key=lambda kv: kv[1]["t0"], reverse=True):
        if t["group"] != "pass": continue
        when = datetime.fromisoformat(t["t0"]).astimezone(TZ).strftime("%b %d %H:%M")
        col = STATUS_COL.get(t.get("status"), "#9aa4b2")
        ws = t.get("warns_at_entry") or []
        wtxt = ", ".join(lab for pfx, lab in TAGS if any(w.startswith(pfx) for w in ws)) or "none"
        tier = t.get("pass_tier") or "—"
        rows += (f'<tr><td><a href="https://gmgn.ai/sol/token/{m}" target="_blank" title="{m}"><b>{html.escape(t.get("symbol") or m[:6])}</b></a>{entry_badge(t.get("entry_label"), t.get("entry_reasons"))}</td>'
                 f'<td>{when}</td><td>{_age(t["t0"])}</td><td>${num(t.get("entry_mcap"),"{:,.0f}")}{"*" if t.get("entry_approx") else ""}</td>'
                 f'<td>{f(t,"m1h")}</td><td>{f(t,"m24h")}</td><td><b>{f(t,"peak_mult")}</b></td><td>{f(t,"cur_mult")}</td>'
                 f'<td style="color:{col}">{t.get("status")}{" (final)" if t.get("final") else ""}</td>'
                 f'<td class="r" title="{html.escape(" | ".join(ws))}">{html.escape(wtxt)} <span class="nm">[{html.escape(tier)} · {html.escape(t.get("rules_version") or "?")}]</span></td>'
                 f'<td class="r">{today_rules(t, by.get(m, []))}</td><td class="r">{html.escape(t.get("note",""))}</td></tr>')
    krows = ""
    for m, t in sorted(OC["tokens"].items(), key=lambda kv: (-(kv[1].get("peak_mult") or 0))):
        if t["group"] != "kill_control": continue
        col = STATUS_COL.get(t.get("status"), "#9aa4b2")
        krows += (f'<tr><td><a href="https://gmgn.ai/sol/token/{m}" target="_blank" title="{m}">{html.escape(t.get("symbol") or m[:6])}</a></td>'
                  f'<td>${num(t.get("entry_mcap"),"{:,.0f}")}</td><td>{f(t,"peak_mult")}</td><td>{f(t,"cur_mult")}</td>'
                  f'<td style="color:{col}">{t.get("status")}</td><td class="r">{html.escape((t.get("kill_reason") or "")[:90])}</td></tr>')
    upd = datetime.fromisoformat(OC["updated"]).astimezone(TZ).strftime("%b %d %H:%M MST") if OC.get("updated") else "—"
    return (f'<h2>Outcomes <span class="nm" style="font-size:12px">updated {upd} · hourly · 7-day window · multiples vs price the scanner saw at check time · 2x = peak ≥ 2x</span></h2>'
            f'<div class="cards">{cards}</div>'
            + (f'<div class="nm" style="margin:-10px 0 14px">Segments: {" &nbsp;|&nbsp; ".join(seg)}</div>' if seg else "")
            + f'<table style="margin-bottom:8px"><thead><tr><th>Token</th><th>Passed (MST)</th><th>Age</th><th>Entry mcap</th><th>+1h</th><th>+24h</th><th>Peak</th><th>Now</th><th>Status</th>'
            f'<th>Warns at pass [tier · rules]</th><th>Would today\'s rules kill?</th><th>Note</th></tr></thead>'
            f'<tbody>{rows or "<tr><td colspan=12>No passes tracked yet.</td></tr>"}</tbody></table>'
            f'<div class="nm" style="margin-bottom:18px">* entry approximated from first observation · "Would today\'s rules kill?" is inferred from later check logs (bundler %, rechecks); missing-data kills are ignored.</div>'
            f'<details style="margin-bottom:26px"><summary class="nm" style="cursor:pointer">Kill control group ({K.get("tracked",0)} random kills, 5/scan) — sorted by peak</summary>'
            f'<table class="small"><thead><tr><th>Token</th><th>Entry mcap</th><th>Peak</th><th>Now</th><th>Status</th><th>Kill reason</th></tr></thead>'
            f'<tbody>{krows or "<tr><td colspan=6>None yet.</td></tr>"}</tbody></table></details>')

def build():
    rows = load() + load_archive()
    rows.sort(key=lambda r: r.get("timestamp") or "")
    try: OC = json.load(open(os.path.join(D, "outcomes.json")))
    except Exception: OC = {"tokens": {}, "summary": {}}
    kills = sum(r["verdict"] == "KILL" for r in rows); passes = sum(r["verdict"] == "PASS" for r in rows)
    total = len(rows); rate = f"{100*kills/total:.1f}%" if total else "—"
    names = names_for(rows)
    W = load_watch(); WT = W.get("tokens") or {}
    trs = []
    order = list(reversed(rows))
    order.sort(key=lambda r: r["verdict"] != "PASS")  # stable: passes first, newest first within each
    for r in order:
        m = r.get("metrics") or {}
        ts = datetime.fromisoformat(r["timestamp"]).astimezone(TZ).strftime("%b %d %H:%M")
        mint = r["mint"]; short = mint[:4] + "…" + mint[-4:]
        reasons = r.get("reasons") or []
        warns = m.get("warns") or []
        main = html.escape("; ".join(reasons[:3]) + (f" (+{len(reasons)-3})" if len(reasons) > 3 else ""))
        ebadge = abadge = ""
        if r["verdict"] == "PASS":
            tier = record_tier(r, m); tt_rec = r.get("top_traders") or m.get("top_traders")
            rest = [w for w in warns if not (tier and w.startswith(LEGACY_TT_PREFIX))]   # tier text replaces old cluster warn
            main = "; ".join(warn_html(w) for w in rest[:4]) or ("" if tier else "clean")
            main = tier_html(tier, tt_rec) + main
            el, er = r.get("entry") or m.get("entry"), r.get("entry_reasons") or m.get("entry_reasons") or []
            ebadge = entry_badge(el, er)
            wr = WT.get(mint)
            if wr and r["timestamp"] >= (wr.get("first_wait") or ""): ebadge += watch_badge(wr)
            if el and er: main = f'<span class="nm">entry: {html.escape("; ".join(er))}</span><br>' + main
            main += traders_html(tt_rec, tier)
            act, ar, ep = action_of(r, m, tt_rec)   # r10.6 BUY / SKIP, shown first
            abadge = action_html(act, ar)
            if act:
                head = f'<b class="{"act-buy-t" if act == "BUY" else "act-skip-t"}">{act}</b>: {html.escape("; ".join(ar))}'
                if ep: head += f'<br><b class="act-buy-t">Exit plan:</b> {html.escape(ep)}'
                main = head + "<br>" + main
            if "traders_unchecked" in set(m.get("warn_tags") or []) and tier != "funder":
                ebadge = ' <span class="pill entry-sup" title="r10.6 HIGH: top-traders data missing">\u26a0 HIGH RISK</span>' + ebadge
            if tier == "funder": ebadge = ' <span class="pill entry-sup" title="r10.4 HIGH tier: funder cluster">\U0001F6A9 HIGH RISK</span>' + ebadge
        score = r.get("score", m.get("rc_score")); norm = r.get("score_normalised", m.get("rc_score_norm"))
        lp = r.get("lpLockedPct", m.get("rc_lpLockedPct", m.get("lp_locked_pct")))
        liq = m.get("liquidity_usd") or m.get("dex_liquidity_usd")
        v = r["verdict"]
        sym, nm = (names.get(mint) or ["", ""])
        tok = f'<b>{html.escape(sym)}</b> <span class="nm">{html.escape(nm if nm != sym else "")}</span>' if sym else '<span class="nm">unknown</span>'
        tok += src_html(r, m)
        trs.append(f'<tr class="{v.lower()}"><td>{ts}</td><td><a href="https://gmgn.ai/sol/token/{mint}" target="_blank" title="{mint}">{short}</a></td>'
                   f'<td>{tok}</td><td>{abadge}<span class="pill {v.lower()}" title="rules {html.escape(m.get("rules_version") or "pre-r8")}">{v}</span>{ebadge}{oc_badge(OC, mint)}</td><td class="r">{main}</td>'
                   f'<td>{num(score,"{:.0f}")} / {num(norm,"{:.0f}")} / {num(lp)}</td><td>{"$"+num(liq,"{:,.0f}") if liq else "—"}</td></tr>')
    now = datetime.now(TZ).strftime("%b %d, %Y %H:%M MST")
    last = datetime.fromisoformat(max(r["timestamp"] for r in rows)).astimezone(TZ).strftime("%b %d, %Y %H:%M MST") if rows else "never"
    page = f"""<!doctype html><html><head><meta charset="utf-8"><meta http-equiv="refresh" content="60">
<title>Filter Desk</title><style>
body{{background:#0b0e11;color:#d1d4dc;font:13px/1.4 -apple-system,Segoe UI,Roboto,monospace;margin:0;padding:24px}}
h1{{font-size:18px;margin:0 0 4px;color:#fff}} .sub{{color:#6b7280;margin-bottom:18px}}
.cards{{display:flex;gap:12px;margin-bottom:20px;flex-wrap:wrap}}
.card{{background:#151a21;border:1px solid #232a33;border-radius:8px;padding:12px 16px;min-width:120px}}
.card b{{display:block;font-size:22px;color:#fff}} .card span{{color:#6b7280;font-size:11px;text-transform:uppercase}}
button{{background:#1f2630;color:#d1d4dc;border:1px solid #2d3643;border-radius:6px;padding:4px 10px;margin-left:10px;cursor:pointer}} button:hover{{background:#2a3340}}
input{{background:#151a21;border:1px solid #232a33;color:#d1d4dc;padding:6px 10px;border-radius:6px;margin-bottom:10px;width:260px}}
table{{width:100%;border-collapse:collapse}} th{{text-align:left;color:#6b7280;font-weight:500;border-bottom:1px solid #232a33;padding:8px}}
td{{padding:7px 8px;border-bottom:1px solid #161b22;white-space:nowrap}} td.r{{white-space:normal;color:#9aa4b2;max-width:520px}}
.nm{{color:#6b7280}} a{{color:#8ab4f8;text-decoration:none}} .pill{{padding:2px 8px;border-radius:10px;font-weight:600;font-size:11px}}
h2{{font-size:15px;color:#fff;margin:6px 0 8px}} table.small td,table.small th{{padding:4px 8px;font-size:12px}} .ver{{background:#1f2630;border:1px solid #2d3643;border-radius:10px;padding:1px 8px;font-size:11px;color:#8ab4f8;margin-left:8px;vertical-align:middle}}
.pill.entry-ok{{background:#0e3b2a;color:#26d07c;border:1px solid #26d07c;cursor:help}} .pill.entry-wait{{background:#3a2f0b;color:#f0b90b;border:1px solid #f0b90b;cursor:help}} .pill.entry-unk{{background:#1f2630;color:#9aa4b2;border:1px solid #4b5563;cursor:help}} .pill.entry-sup{{background:#3b1216;color:#f6465d;border:1px solid #f6465d;cursor:help}}
.pill.act-buy{{background:#26d07c;color:#0b0e11;font-size:13px;padding:3px 12px;cursor:help}} .pill.act-skip{{background:#2a3038;color:#9aa4b2;font-size:13px;padding:3px 12px;cursor:help}}
.act-buy-t{{color:#26d07c}} .act-skip-t{{color:#9aa4b2}}
.src{{color:#6b7280;font-size:10px;cursor:help}} .src.hot{{color:#c792ea}}
.pill.pass{{background:#0e3b2a;color:#26d07c}} .pill.kill{{background:#3b1216;color:#f6465d}} .pill.error{{background:#3a2f0b;color:#f0b90b}}
</style></head><body><h1>Filter Desk <span class="ver" title="current filter rules version (docs/RULES_CHANGELOG.md)">rules {filter_version()}</span></h1><div class="sub">Updated {now} · auto-refreshes every 60s <button onclick="location.href=location.pathname+'?t='+Date.now()">↻ Refresh</button>
<a href="{RUN_URL}" target="_blank"><button>▶ Run scan</button></a></div>
<div class="sub">Last scan: <b style="color:#d1d4dc">{last}</b> · Auto-scan 3×/day (8:00, 14:00 &amp; 20:00 MST). ▶ Run scan still works on demand. Takes a few minutes; then ↻ Refresh (Pages may lag ~1 min).</div>
<div class="cards"><div class="card"><span>Checked</span><b>{total}</b></div><div class="card"><span>Kills</span><b style="color:#f6465d">{kills}</b></div>
<div class="card"><span>Passes</span><b style="color:#26d07c">{passes}</b></div><div class="card"><span>Kill rate</span><b>{rate}</b></div></div>
{watch_html(W)}
{outcomes_html(OC)}
<input id="q" placeholder="Filter by mint, verdict, reason…" oninput="for(const t of document.querySelectorAll('tbody tr'))t.style.display=t.innerText.toLowerCase().includes(this.value.toLowerCase())?'':'none'">
<table><thead><tr><th>Time (MST)</th><th>Mint</th><th>Token</th><th>Verdict</th><th>Main reasons / warnings</th><th>Score / Norm / LP%</th><th>Liquidity</th></tr></thead>
<tbody>{''.join(trs) or '<tr><td colspan=7>No checks yet.</td></tr>'}</tbody></table></body></html>"""
    open(OUT, "w").write(page)
    return total, kills, passes

if __name__ == "__main__":
    print(build())

def _git(*a):
    import subprocess
    return subprocess.run(["git", "-C", REPO, *a], capture_output=True, text=True)

def git_sync_pull():
    _git("config", "merge.ours.driver", "true")
    r = _git("pull", "-q", "--rebase", "--autostash")
    return "pulled" if r.returncode == 0 else "pull failed: " + r.stderr[-200:]

def publish():
    """Commit data/ + index.html and push (pull --rebase first, retry once)."""
    _git("config", "merge.ours.driver", "true")
    _git("add", "data", "index.html")
    if not _git("diff", "--cached", "--quiet").returncode: return "no change"
    _git("-c", "user.name=DarkJlo", "-c", "user.email=DarkJlo@users.noreply.github.com", "commit", "-qm", "box scan update")
    for attempt in range(2):
        p = _git("pull", "-q", "--rebase", "--autostash")
        if p.returncode != 0:
            _git("rebase", "--abort")
            continue
        build()  # regenerate page from merged log
        _git("add", "index.html")
        if _git("diff", "--cached", "--quiet").returncode:
            _git("-c", "user.name=DarkJlo", "-c", "user.email=DarkJlo@users.noreply.github.com", "commit", "-qm", "rebuild page")
        if _git("push", "-q").returncode == 0: return "pushed"
    return "push failed after retry"

if __name__ == "__main__" and "--publish" in __import__("sys").argv:
    print(publish())

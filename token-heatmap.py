#!/usr/bin/env python3
"""Render a GitHub-contribution-style calendar for coding agent token usage.

Reads ~/.pi/agent/token-usage.json (maintained by the Pi agent) and merges in
Claude Code's daily usage extracted from ~/.local/share/claude/ (see
claude_usage.py), ZCode's daily usage from its local telemetry db (see
zcode_usage.py), Qwen Code's daily usage from its chat transcripts (see
qwen_usage.py), and Gemini CLI's daily usage from its session transcripts
(see gemini_usage.py), then writes a self-contained SVG with light/dark
support.

Usage:
    python3 token-heatmap.py --output token-heatmap.svg
    python3 token-heatmap.py --today 2026-10-29 --theme dark --output /tmp/preview.svg
    python3 token-heatmap.py --no-claude --no-zcode --no-qwen --no-gemini \
        --no-opencode --no-codex   # Pi data only

Day-by-day chart (per-day bars + cumulative total, goal progress):
    python3 token-heatmap.py --series daily.json --output token-heatmap.svg \
        --chart-output token-chart.svg                  # default goal: 1 trillion
    python3 token-heatmap.py --series daily.json --chart-output token-chart.svg \
        --goal 1000000000000 --since 2026-11-01         # chart window from Nov 1

CI modes (used by the profile-repo workflow, where no local telemetry exists):
    python3 token-heatmap.py --emit-series daily.json      # local: collect + dump
    python3 token-heatmap.py --series daily.json --output token-heatmap.svg
"""

from __future__ import annotations

import argparse
import datetime as dt
import html
import json
import math
import os
import sys

WEEKS = 53
CELL = 10
GAP = 2
PITCH = CELL + GAP
PAD = 22
GRID_X = 48
GRID_Y = 134
CARD_W = 700
CARD_H = 264

# levels are fixed token-count buckets so the map is stable over time
LEVELS = (20_000_000, 100_000_000, 400_000_000, 1_000_000_000)

GOAL_TOKENS = 1_000_000_000_000  # 1 trillion tokens burned
CHART_H = 404

DARK = {
    "card": "#0d1117",
    "border": "#21262d",
    "fg": "#e6edf3",
    "muted": "#7d8590",
    "nodata": "#11161d",
    "nodata_stroke": "#11161d",
    "c0": "#161b22",
    "c1": "#3d1a06",
    "c2": "#7a2c0b",
    "c3": "#c2410c",
    "c4": "#f97316",
    "c5": "#fde047",
    "record": "#fde047",
    "divider": "#21262d",
    "bar": "#f97316",
    "grid": "#21262d",
}

LIGHT = {
    "card": "#ffffff",
    "border": "#d0d7de",
    "fg": "#1f2328",
    "muted": "#656d76",
    "nodata": "#f1f3f6",
    "nodata_stroke": "#f1f3f6",
    "c0": "#eff2f5",
    "c1": "#ffe3c2",
    "c2": "#ffc078",
    "c3": "#fd8a3b",
    "c4": "#e8590c",
    "c5": "#a3340b",
    "record": "#7c2d12",
    "divider": "#d8dee4",
    "bar": "#e8590c",
    "grid": "#d8dee4",
}


def compact(n: float) -> str:
    if n >= 1_000_000_000_000:
        return f"{n / 1_000_000_000_000:.2f}T"
    if n >= 1_000_000_000:
        return f"{n / 1_000_000_000:.2f}B"
    if n >= 1_000_000:
        return f"{n / 1_000_000:.0f}M"
    if n >= 1_000:
        return f"{n / 1_000:.0f}K"
    return str(int(n))


def level(tokens: float) -> int:
    if tokens <= 0:
        return 0
    for i, edge in enumerate(LEVELS, start=1):
        if tokens < edge:
            return i
    return 5


def _updated_text(data: dict) -> str:
    updated = data.get("updatedAt")
    if isinstance(updated, (int, float)) and updated > 0:
        return dt.datetime.fromtimestamp(updated / 1000, dt.timezone.utc).strftime("%H:%M UTC")
    return ""


def _nice_ceil(value: float) -> float:
    """Round up to a 1/2/5 x 10^n ceiling so axis ticks stay readable."""
    if value <= 0:
        return 1.0
    exp = math.floor(math.log10(value))
    frac = value / 10**exp
    for step in (1, 2, 5, 10):
        if frac <= step:
            return float(step * 10**exp)
    return float(10 ** (exp + 1))


def palette_rules(p: dict) -> str:
    return (
        f".card{{fill:{p['card']};stroke:{p['border']};stroke-width:1}}"
        f".fg{{fill:{p['fg']}}}"
        f".muted{{fill:{p['muted']}}}"
        f".divider{{stroke:{p['divider']};stroke-width:1}}"
        f".nodata{{fill:{p['nodata']};stroke:{p['nodata_stroke']};stroke-width:1}}"
        f".c0{{fill:{p['c0']}}}.c1{{fill:{p['c1']}}}.c2{{fill:{p['c2']}}}"
        f".c3{{fill:{p['c3']}}}.c4{{fill:{p['c4']}}}.c5{{fill:{p['c5']}}}"
        f".record{{stroke:{p['record']};stroke-width:1.5}}"
        f".glow{{fill:{p['record']}}}"
        f".bar{{fill:{p['bar']}}}"
        f".recordbar{{fill:{p['record']}}}"
        f".grid{{stroke:{p['grid']};stroke-width:1}}"
        f".cumline{{fill:none;stroke:{p['bar']};stroke-width:2}}"
        f".avgline{{stroke:{p['muted']};stroke-width:1;stroke-dasharray:4,3}}"
    )


def css(p: dict, auto: bool) -> str:
    base = (
        "text{font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Helvetica,Arial,sans-serif}"
        ".mono{font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,'Liberation Mono',monospace}"
        + palette_rules(p)
        + ".glow{opacity:.12;animation:heatpulse 3s ease-in-out infinite}"
        "@keyframes heatpulse{0%,100%{opacity:.06}50%{opacity:.34}}"
        "@media (prefers-reduced-motion:reduce){.glow{animation:none;opacity:.12}}"
    )
    if not auto:
        return base
    # GitHub flips prefers-color-scheme with the reader's theme.
    return base + "@media (prefers-color-scheme: light){" + palette_rules(LIGHT) + "}"


def merge_claude_usage(data: dict, claude_dir: str | None = None) -> None:
    """Fold Claude Code daily usage into the Pi byDay/total structures.

    claude_dir=None uses the default set: the local dir plus archive dirs
    from other machines (see claude_usage.py).
    """
    import claude_usage  # imported lazily: --series mode runs without collectors

    try:
        if claude_dir:
            claude = claude_usage.claude_daily(claude_dir)
        else:
            claude = claude_usage.claude_daily_all()
    except Exception as exc:  # claude data is optional; never fail the render
        print(f"claude usage unavailable ({exc}); using Pi data only", file=sys.stderr)
        return
    by_day = data.setdefault("byDay", {})
    for date, usage in claude.items():
        day = by_day.setdefault(date, {})
        day["total"] = day.get("total", 0) + usage["total"]
        day["requests"] = day.get("requests", 0) + usage["requests"]
    total = data.get("total")
    if isinstance(total, dict):
        total["requests"] = total.get("requests", 0) + sum(u["requests"] for u in claude.values())


def merge_zcode_usage(data: dict, db_path: str | None = None) -> None:
    """Fold ZCode daily usage into the Pi byDay/total structures.

    db_path=None uses the default set: the live db plus archive dbs from
    previous installs (see zcode_usage.py).
    """
    import zcode_usage  # imported lazily: --series mode runs without collectors

    try:
        if db_path:
            zcode = zcode_usage.zcode_daily(db_path)
        else:
            zcode = zcode_usage.zcode_daily_all()
    except Exception as exc:  # zcode data is optional; never fail the render
        print(f"zcode usage unavailable ({exc}); continuing without it", file=sys.stderr)
        return
    by_day = data.setdefault("byDay", {})
    for date, usage in zcode.items():
        day = by_day.setdefault(date, {})
        day["total"] = day.get("total", 0) + usage["total"]
        day["requests"] = day.get("requests", 0) + usage["requests"]
    total = data.get("total")
    if isinstance(total, dict):
        total["requests"] = total.get("requests", 0) + sum(u["requests"] for u in zcode.values())


def merge_qwen_usage(data: dict, qwen_root: str | None = None) -> None:
    """Fold Qwen Code daily usage into the Pi byDay/total structures.

    qwen_root=None uses the default set: the live home plus archive homes from
    other installs (see qwen_usage.py).
    """
    import qwen_usage  # imported lazily: --series mode runs without collectors

    try:
        if qwen_root:
            qwen = qwen_usage.qwen_daily(qwen_root)
        else:
            qwen = qwen_usage.qwen_daily_all()
    except Exception as exc:  # qwen data is optional; never fail the render
        print(f"qwen usage unavailable ({exc}); continuing without it", file=sys.stderr)
        return
    by_day = data.setdefault("byDay", {})
    for date, usage in qwen.items():
        day = by_day.setdefault(date, {})
        day["total"] = day.get("total", 0) + usage["total"]
        day["requests"] = day.get("requests", 0) + usage["requests"]
    total = data.get("total")
    if isinstance(total, dict):
        total["requests"] = total.get("requests", 0) + sum(u["requests"] for u in qwen.values())


def merge_gemini_usage(data: dict, gemini_root: str | None = None) -> None:
    """Fold Gemini CLI daily usage into the Pi byDay/total structures.

    gemini_root=None uses the default set: the live home plus archive homes
    from other installs, with one shared message-id dedup set (see
    gemini_usage.py).
    """
    import gemini_usage  # imported lazily: --series mode runs without collectors

    try:
        if gemini_root:
            gemini = gemini_usage.gemini_daily(gemini_root)
        else:
            gemini = gemini_usage.gemini_daily_all()
    except Exception as exc:  # gemini data is optional; never fail the render
        print(f"gemini usage unavailable ({exc}); continuing without it", file=sys.stderr)
        return
    by_day = data.setdefault("byDay", {})
    for date, usage in gemini.items():
        day = by_day.setdefault(date, {})
        day["total"] = day.get("total", 0) + usage["total"]
        day["requests"] = day.get("requests", 0) + usage["requests"]
    total = data.get("total")
    if isinstance(total, dict):
        total["requests"] = total.get("requests", 0) + sum(u["requests"] for u in gemini.values())


def merge_opencode_usage(data: dict, db_path: str | None = None) -> None:
    """Fold OpenCode daily usage into the Pi byDay/total structures.

    db_path=None uses ~/.local/share/opencode/opencode.db (see
    opencode_usage.py).
    """
    import opencode_usage  # imported lazily: --series mode runs without collectors

    try:
        opencode = opencode_usage.opencode_daily(db_path or opencode_usage.DEFAULT_DB)
    except Exception as exc:  # opencode data is optional; never fail the render
        print(f"opencode usage unavailable ({exc}); continuing without it", file=sys.stderr)
        return
    by_day = data.setdefault("byDay", {})
    for date, usage in opencode.items():
        day = by_day.setdefault(date, {})
        day["total"] = day.get("total", 0) + usage["total"]
        day["requests"] = day.get("requests", 0) + usage["requests"]
    total = data.get("total")
    if isinstance(total, dict):
        total["requests"] = total.get("requests", 0) + sum(u["requests"] for u in opencode.values())


def merge_codex_usage(data: dict, codex_root: str | None = None) -> None:
    """Fold Codex CLI daily usage into the Pi byDay/total structures.

    codex_root=None uses ~/.codex/sessions (see codex_usage.py).
    """
    import codex_usage  # imported lazily: --series mode runs without collectors

    try:
        codex = codex_usage.codex_daily_all([codex_root] if codex_root else None)
    except Exception as exc:  # codex data is optional; never fail the render
        print(f"codex usage unavailable ({exc}); continuing without it", file=sys.stderr)
        return
    by_day = data.setdefault("byDay", {})
    for date, usage in codex.items():
        day = by_day.setdefault(date, {})
        day["total"] = day.get("total", 0) + usage["total"]
        day["requests"] = day.get("requests", 0) + usage["requests"]
    total = data.get("total")
    if isinstance(total, dict):
        total["requests"] = total.get("requests", 0) + sum(u["requests"] for u in codex.values())


def merge_freebuff_usage(data: dict, series_path: str | None = None) -> None:
    """Fold the static Freebuff export into the Pi byDay/total structures.

    series_path=None uses freebuff-usage-daily.json next to this script, so the
    graph keeps counting after Freebuff is removed from the machine.
    """
    path = series_path or os.path.join(os.path.dirname(os.path.abspath(__file__)), "freebuff-usage-daily.json")
    try:
        with open(path, encoding="utf-8") as fh:
            freebuff = json.load(fh)
        by_day_src = freebuff["byDay"]
        if not isinstance(by_day_src, dict):
            raise ValueError("missing byDay object")
    except Exception as exc:  # freebuff data is optional; never fail the render
        print(f"freebuff usage unavailable ({exc}); continuing without it", file=sys.stderr)
        return
    by_day = data.setdefault("byDay", {})
    for date, usage in by_day_src.items():
        day = by_day.setdefault(date, {})
        day["total"] = day.get("total", 0) + (usage.get("total", 0) or 0)
        day["requests"] = day.get("requests", 0) + (usage.get("requests", 0) or 0)
    total = data.get("total")
    if isinstance(total, dict):
        total["requests"] = total.get("requests", 0) + sum((u.get("requests", 0) or 0) for u in by_day_src.values())


def build(data: dict, today: dt.date, theme: str) -> str:
    by_day: dict[str, dict] = data.get("byDay", {})
    days = {dt.date.fromisoformat(k): v for k, v in by_day.items() if v.get("total", 0) >= 0}
    first_day = min(days) if days else today

    total = sum(v.get("total", 0) for v in days.values())
    requests = sum(v.get("requests", 0) for v in days.values())
    requests = data.get("total", {}).get("requests", requests) or requests
    active = sum(1 for v in days.values() if v.get("total", 0) > 0)
    # recent burn rate: last 30 days, counted over days with any usage
    recent = [days[d] for d in (today - dt.timedelta(days=i) for i in range(30)) if d in days]
    recent_active = sum(1 for v in recent if v.get("total", 0) > 0)
    avg = sum(v.get("total", 0) for v in recent) / recent_active if recent_active else 0
    record_day, record = max(days.items(), key=lambda kv: kv[1].get("total", 0)) if days else (today, {"total": 0, "requests": 0})

    # streak ending today (or last recorded day if today is missing)
    streak = 0
    cursor = today if today in days else max(days) if days else today
    while cursor in days and days[cursor].get("total", 0) > 0:
        streak += 1
        cursor -= dt.timedelta(days=1)

    updated_txt = _updated_text(data)

    # calendar: 53 columns of weeks starting on Monday, ending with the current week
    start = today - dt.timedelta(days=(WEEKS - 1) * 7 + today.weekday())

    p = DARK if theme != "light" else LIGHT
    auto = theme == "auto"

    cells: list[str] = []
    grid_marks: list[str] = []

    for col in range(WEEKS):
        for row in range(7):
            d = start + dt.timedelta(days=col * 7 + row)
            if d > today:
                continue
            x = GRID_X + col * PITCH
            y = GRID_Y + row * PITCH
            if d < first_day or d not in days:
                cls, label = "nodata", "no data"
            else:
                tokens = days[d].get("total", 0)
                reqs = days[d].get("requests", 0)
                cls = f"c{level(tokens)}"
                reqs_txt = f", {reqs:,} requests" if reqs else ""
                label = f"{d:%b} {d.day}, {d.year}: {compact(tokens)} tokens{reqs_txt}"
                if d == record_day and tokens > 0:
                    cls += " record"
                    grid_marks.append(
                        f'<rect class="glow" x="{x - 2}" y="{y - 2}" width="{CELL + 4}" '
                        f'height="{CELL + 4}" rx="3"/>'
                    )
            cells.append(
                f'<rect class="{cls}" x="{x}" y="{y}" width="{CELL}" height="{CELL}" rx="2">'
                f"<title>{html.escape(label)}</title></rect>"
            )

    # month labels on the first week of each month
    months: list[str] = []
    last_month = None
    last_col = -99
    for col in range(WEEKS):
        d = start + dt.timedelta(days=col * 7)
        if d.month != last_month and col - last_col >= 3:
            months.append(
                f'<text class="mono muted" x="{GRID_X + col * PITCH}" y="{GRID_Y - 8}" '
                f'font-size="9.5">{d:%b}</text>'
            )
            last_month = d.month
            last_col = col

    # weekday labels
    weekday_labels = []
    for row, name in ((0, "Mon"), (2, "Wed"), (4, "Fri")):
        y = GRID_Y + row * PITCH + CELL - 1
        weekday_labels.append(
            f'<text class="mono muted" x="{PAD}" y="{y}" font-size="9.5">{name}</text>'
        )

    # legend, right-aligned: LESS [ ][ ][ ][ ][ ] MORE
    legend_y = CARD_H - 36
    more_w, less_w, cells_w = 27, 25, 5 * CELL + 4 * 2
    legend_x = CARD_W - PAD - more_w - 7 - cells_w
    legend = []
    for i in range(5):
        legend.append(
            f'<rect class="c{i + 1}" x="{legend_x + i * (CELL + 2)}" y="{legend_y}" '
            f'width="{CELL}" height="{CELL}" rx="2"/>'
        )
    legend_txt = (
        f'<text class="mono muted" x="{legend_x - 7}" y="{legend_y + CELL - 1}" '
        f'font-size="9" text-anchor="end">LESS</text>'
        f'<text class="mono muted" x="{legend_x + cells_w + 7}" y="{legend_y + CELL - 1}" '
        f'font-size="9">MORE</text>'
    )

    streak_label = "DAY STREAK"
    record_label = f"RECORD DAY · {record_day:%b} {record_day.day}".upper()

    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="{CARD_W}" height="{CARD_H}" viewBox="0 0 {CARD_W} {CARD_H}" role="img" aria-label="Coding agent token usage (OpenCode + ZCode + Pi), last 12 months">
<title>Coding agent token usage (OpenCode + ZCode + Pi) — {compact(total)} tokens over {active} days</title>
<defs>
<linearGradient id="flare" x1="0" y1="0" x2="1" y2="0">
<stop offset="0" stop-color="#fb923c"/><stop offset=".55" stop-color="#f97316"/><stop offset="1" stop-color="#fde047"/>
</linearGradient>
<style>{css(p, auto)}</style>
</defs>
<rect class="card" x="0.5" y="0.5" width="{CARD_W - 1}" height="{CARD_H - 1}" rx="14"/>
<g class="mono">
<rect x="{PAD}" y="18" width="8" height="8" rx="2" fill="url(#flare)"/>
<text class="muted" x="{PAD + 14}" y="26" font-size="10.5" letter-spacing="2">OPENCODE+ZCODE+PI // TOKEN BURN</text>
<text class="muted" x="{CARD_W - PAD}" y="26" font-size="9.5" text-anchor="end" letter-spacing="1.2">{f"UPDATED {updated_txt}" if updated_txt else "LAST 12 MONTHS"}</text>
</g>
<g>
<text class="fg" x="{PAD}" y="78" font-size="32" font-weight="700" fill="url(#flare)">{compact(total)}</text>
<text class="mono muted" x="{PAD}" y="96" font-size="9" letter-spacing="1.4">TOTAL TOKENS</text>
<text class="fg" x="{PAD + 168}" y="78" font-size="32" font-weight="700">{compact(record.get("total", 0))}</text>
<text class="mono muted" x="{PAD + 168}" y="96" font-size="9" letter-spacing="1.4">{record_label}</text>
<text class="fg" x="{PAD + 336}" y="78" font-size="32" font-weight="700">{streak}</text>
<text class="mono muted" x="{PAD + 336}" y="96" font-size="9" letter-spacing="1.4">{streak_label}</text>
<text class="fg" x="{PAD + 504}" y="78" font-size="32" font-weight="700">{compact(avg)}</text>
<text class="mono muted" x="{PAD + 504}" y="96" font-size="9" letter-spacing="1.4">AVG / DAY · 30D</text>
</g>
<line class="divider" x1="{PAD}" y1="110" x2="{CARD_W - PAD}" y2="110"/>
<g class="mono">
{"".join(months)}
{"".join(weekday_labels)}
</g>
<g>
{"".join(grid_marks)}
{"".join(cells)}
</g>
<g class="mono">
<text class="muted" x="{PAD}" y="{CARD_H - 27}" font-size="9">{active} active days · {requests:,} requests · tracking since {first_day:%Y-%m-%d}</text>
{"".join(legend)}
{legend_txt}
</g>
</svg>
"""


def build_chart(
    data: dict,
    today: dt.date,
    theme: str,
    goal: int = GOAL_TOKENS,
    since: dt.date | None = None,
) -> str:
    """Day-by-day chart: per-day bars (bottom) + cumulative total (top).

    Both panels share one continuous calendar axis from the first tracked
    day to the last tracked day (zero-usage days included, so gaps show).
    `since` windows the chart: bars start at `since`, but the cumulative
    line keeps the pre-window total as its baseline, so the total and the
    goal progress always reflect all-time burn.
    """
    days: dict[dt.date, dict] = {}
    for key, val in data.get("byDay", {}).items():
        try:
            day = dt.date.fromisoformat(key)
        except (TypeError, ValueError):
            continue
        if day <= today and val.get("total", 0) >= 0:
            days[day] = val
    if days:
        first_all, last = min(days), max(days)
    else:
        first_all = last = today
    total_all = sum(v.get("total", 0) for v in days.values())
    requests_all = sum(v.get("requests", 0) for v in days.values())
    active_all = sum(1 for v in days.values() if v.get("total", 0) > 0)

    start = max(first_all, since) if since is not None else first_all
    if start > last:
        start = last
    baseline = sum(v.get("total", 0) for d, v in days.items() if d < start)

    series: list[tuple[dt.date, float, float, float]] = []
    cum = baseline
    cursor = start
    while cursor <= last:
        entry = days.get(cursor, {})
        tokens = entry.get("total", 0) or 0
        cum += tokens
        series.append((cursor, tokens, entry.get("requests", 0) or 0, cum))
        cursor += dt.timedelta(days=1)
    if not series:
        series = [(today, 0, 0, 0)]
        start = last = today
    total = series[-1][3]

    record_day, record_tokens = max(series, key=lambda s: s[1])[0], max(s[1] for s in series)
    # 30d pace over calendar days (zero days count), for an honest ETA
    window_first = max(first_all, last - dt.timedelta(days=29))
    window_days = (last - window_first).days + 1
    window_total = sum(v.get("total", 0) for d, v in days.items() if window_first <= d <= last)
    avg30 = window_total / window_days if window_days else 0

    remaining = max(goal - total, 0) if goal > 0 else 0
    pct = (total / goal * 100) if goal > 0 else 0.0
    pct_txt = f"{pct:.2f}%" if pct < 10 else f"{pct:.1f}%"
    if goal > 0 and remaining == 0:
        eta_txt = "GOAL REACHED"
    elif avg30 > 0 and remaining > 0:
        eta_date = last + dt.timedelta(days=math.ceil(remaining / avg30))
        eta_txt = f"ETA {eta_date:%b %Y} AT 30D PACE".upper()
    else:
        eta_txt = ""

    p = DARK if theme != "light" else LIGHT
    auto = theme == "auto"
    updated_txt = _updated_text(data)

    plot_x, plot_w = 58, CARD_W - PAD - 58
    plot_r = plot_x + plot_w
    cum_top, cum_h = 148, 104
    cum_base = cum_top + cum_h
    day_top, day_h = 286, 80
    day_base = day_top + day_h
    n_days = (last - start).days + 1
    slot = plot_w / n_days if n_days else plot_w

    def x_at(day: dt.date) -> float:
        if n_days <= 1:
            return float(plot_x)
        return plot_x + (day - start).days / (n_days - 1) * plot_w

    # month gridlines + labels, thinned so adjacent labels never collide
    month_marks: list[str] = []
    month_labels: list[str] = []
    last_label_x = -999.0
    mcursor = start.replace(day=1)
    if mcursor < start:
        mcursor = (mcursor + dt.timedelta(days=32)).replace(day=1)
    while mcursor <= last:
        x = x_at(mcursor)
        month_marks.append(
            f'<line class="grid" x1="{x:.1f}" y1="{cum_top}" x2="{x:.1f}" y2="{day_base}" '
            f'stroke-dasharray="2,3" opacity=".55"/>'
        )
        if x - last_label_x >= 30:
            month_labels.append(
                f'<text class="mono muted" x="{x:.1f}" y="{day_base + 16}" font-size="9.5" '
                f'text-anchor="middle">{mcursor:%b}</text>'
            )
            last_label_x = x
        mcursor = (mcursor + dt.timedelta(days=32)).replace(day=1)

    def panel_ticks(ceil: float, top: int, height: int, base: int) -> tuple[list[str], list[str]]:
        grid, labels = [], []
        for i in range(5):
            val = ceil * i / 4
            y = base - height * i / 4
            if i:
                grid.append(
                    f'<line class="grid" x1="{plot_x}" y1="{y:.1f}" x2="{plot_r}" y2="{y:.1f}" opacity=".55"/>'
                )
            labels.append(
                f'<text class="mono muted" x="{plot_x - 8}" y="{y + 3:.1f}" font-size="9" '
                f'text-anchor="end">{compact(val)}</text>'
            )
        return grid, labels

    cum_ceil = _nice_ceil(total)
    cum_grid, cum_tick_labels = panel_ticks(cum_ceil, cum_top, cum_h, cum_base)
    day_ceil = _nice_ceil(record_tokens)
    day_grid, day_tick_labels = panel_ticks(day_ceil, day_top, day_h, day_base)

    def cum_y(value: float) -> float:
        return cum_base - cum_h * value / cum_ceil if cum_ceil else cum_base

    points = " ".join(f"{x_at(d):.1f},{cum_y(c):.1f}" for d, _, _, c in series)
    area = (
        f'<polygon points="{plot_x},{cum_base} {points} {plot_r},{cum_base}" fill="url(#flare)" opacity=".16"/>'
        if len(series) > 1
        else ""
    )
    last_cum_y = cum_y(total)
    cum_marks = (
        f'<circle cx="{plot_r:.1f}" cy="{last_cum_y:.1f}" r="3.5" fill="{p["bar"]}" stroke="{p["card"]}" stroke-width="1.5"/>'
        f'<text class="fg" x="{plot_r}" y="{max(last_cum_y - 10, cum_top + 14):.1f}" font-size="13" font-weight="700" '
        f'text-anchor="end">{compact(total)}</text>'
    )

    bars: list[str] = []
    for day, tokens, reqs, cum_now in series:
        bx = plot_x + (day - start).days * slot
        bh = day_h * tokens / day_ceil if day_ceil else 0
        by = day_base - bh
        cls = "recordbar" if day == record_day and tokens > 0 else "bar"
        stroke = f' stroke="{p["fg"]}" stroke-width="1"' if day == last else ""
        reqs_txt = f", {int(reqs):,} requests" if reqs else ""
        label = (
            f"{day:%b} {day.day}, {day.year}: {compact(tokens)} tokens{reqs_txt} "
            f"· cumulative {compact(cum_now)}"
        )
        bars.append(
            f'<rect class="{cls}" x="{bx:.1f}" y="{by:.1f}" width="{max(1.0, slot - 0.5):.1f}" '
            f'height="{max(bh, 1.0) if tokens > 0 else 1.0:.1f}" rx="1"{stroke}>'
            f"<title>{html.escape(label)}</title></rect>"
        )
    record_x = plot_x + (record_day - start).days * slot + slot / 2
    record_lbl_x = min(max(record_x, plot_x + 34), plot_r - 34)
    record_ann = ""
    if record_tokens > 0:
        record_bar_top = day_base - day_h * record_tokens / day_ceil if day_ceil else day_base
        record_lbl_y = max(record_bar_top - 5, day_top + 11)
        record_ann = (
            f'<text class="mono muted" x="{record_lbl_x:.1f}" y="{record_lbl_y:.1f}" font-size="9" '
            f'text-anchor="middle">RECORD {compact(record_tokens)} · {record_day:%b} {record_day.day}</text>'
        )
    avg_y = day_base - day_h * avg30 / day_ceil if day_ceil else day_base
    avg_line = (
        f'<line class="avgline" x1="{plot_x}" y1="{avg_y:.1f}" x2="{plot_r}" y2="{avg_y:.1f}"/>'
        if 0 < avg30 <= day_ceil
        else ""
    )

    bar_w = CARD_W - 2 * PAD
    fill_w = bar_w * min(pct, 100.0) / 100 if goal > 0 else 0
    goal_label = f"TO {compact(goal)} GOAL" if goal > 0 else "GOAL"
    window_txt = (
        f"SHOWING SINCE {start:%Y-%m-%d} · INCLUDES {compact(baseline)} BEFORE"
        if since is not None and baseline
        else f"TRACKING SINCE {first_all:%Y-%m-%d}"
    )
    footer = (
        f"{active_all} active days · {int(requests_all):,} requests · "
        f"{first_all:%Y-%m-%d} to {last:%Y-%m-%d} · per-day bars + cumulative total"
    )
    if since is not None:
        footer += f" · chart window from {start:%Y-%m-%d}"

    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="{CARD_W}" height="{CHART_H}" viewBox="0 0 {CARD_W} {CHART_H}" role="img" aria-label="Day-by-day coding agent token usage: tokens per day and cumulative total, goal {compact(goal)} tokens">
<title>Coding agent token usage day by day - {compact(total)} of {compact(goal)} tokens ({pct_txt}) since {first_all:%Y-%m-%d}</title>
<defs>
<linearGradient id="flare" x1="0" y1="0" x2="1" y2="0">
<stop offset="0" stop-color="#fb923c"/><stop offset=".55" stop-color="#f97316"/><stop offset="1" stop-color="#fde047"/>
</linearGradient>
<style>{css(p, auto)}</style>
</defs>
<rect class="card" x="0.5" y="0.5" width="{CARD_W - 1}" height="{CHART_H - 1}" rx="14"/>
<g class="mono">
<rect x="{PAD}" y="18" width="8" height="8" rx="2" fill="url(#flare)"/>
<text class="muted" x="{PAD + 14}" y="26" font-size="10.5" letter-spacing="2">OPENCODE+ZCODE+PI // DAY BY DAY</text>
<text class="muted" x="{CARD_W - PAD}" y="26" font-size="9.5" text-anchor="end" letter-spacing="1.2">{f"UPDATED {updated_txt}" if updated_txt else "DAY BY DAY"}</text>
</g>
<g>
<text class="fg" x="{PAD}" y="70" font-size="32" font-weight="700" fill="url(#flare)">{compact(total)}</text>
<text class="mono muted" x="{PAD}" y="88" font-size="9" letter-spacing="1.4">TOTAL TOKENS</text>
<text class="fg" x="{PAD + 168}" y="70" font-size="32" font-weight="700">{compact(record_tokens)}</text>
<text class="mono muted" x="{PAD + 168}" y="88" font-size="9" letter-spacing="1.4">{f"RECORD DAY · {record_day:%b} {record_day.day}".upper()}</text>
<text class="fg" x="{PAD + 336}" y="70" font-size="32" font-weight="700">{compact(avg30)}</text>
<text class="mono muted" x="{PAD + 336}" y="88" font-size="9" letter-spacing="1.4">AVG / DAY · 30D</text>
<text class="fg" x="{PAD + 504}" y="70" font-size="32" font-weight="700">{compact(remaining)}</text>
<text class="mono muted" x="{PAD + 504}" y="88" font-size="9" letter-spacing="1.4">{goal_label} · {pct_txt}</text>
</g>
<g>
<rect class="nodata" x="{PAD}" y="98" width="{bar_w}" height="8" rx="4"/>
<rect x="{PAD}" y="98" width="{fill_w:.1f}" height="8" rx="4" fill="url(#flare)"/>
<text class="mono muted" x="{PAD}" y="118" font-size="9">{pct_txt} OF {compact(goal)}</text>
<text class="mono muted" x="{CARD_W - PAD}" y="118" font-size="9" text-anchor="end">{html.escape(eta_txt)}</text>
</g>
<line class="divider" x1="{PAD}" y1="128" x2="{CARD_W - PAD}" y2="128"/>
<g class="mono">
<text class="muted" x="{plot_x}" y="{cum_top - 8}" font-size="9" letter-spacing="1.2">CUMULATIVE TOTAL</text>
<text class="muted" x="{plot_r}" y="{cum_top - 8}" font-size="9" text-anchor="end">{window_txt}</text>
<text class="muted" x="{plot_x}" y="{day_top - 8}" font-size="9" letter-spacing="1.2">TOKENS PER DAY</text>
<text class="muted" x="{plot_r}" y="{day_top - 8}" font-size="9" text-anchor="end">30D AVG {compact(avg30)} (DASHED)</text>
</g>
<g>
{"".join(month_marks)}
{"".join(cum_grid)}
{"".join(day_grid)}
{area}
<polyline class="cumline" points="{points}"/>
{cum_marks}
{avg_line}
{"".join(bars)}
<line class="divider" x1="{plot_x}" y1="{cum_base}" x2="{plot_r}" y2="{cum_base}"/>
<line class="divider" x1="{plot_x}" y1="{day_base}" x2="{plot_r}" y2="{day_base}"/>
</g>
<g class="mono">
{"".join(cum_tick_labels)}
{"".join(day_tick_labels)}
{record_ann}
{"".join(month_labels)}
<text class="muted" x="{PAD}" y="{CHART_H - 10}" font-size="9">{footer}</text>
</g>
</svg>
"""


def _norm_day_key(key: str) -> str:
    """Normalize a byDay key to ISO YYYY-MM-DD.

    pi 0.12.14's embedded JS engine drops the en-CA locale arg in the
    extension's dayKey() and falls back to en-US, so live stores can carry
    'M/D/YYYY' keys alongside the ISO ones written by older versions.
    """
    if "/" not in key:
        return key
    month, day, year = (part.strip() for part in key.split("/"))
    return f"{year}-{int(month):02d}-{int(day):02d}"


def collect(args: argparse.Namespace) -> dict:
    """Load Pi usage and fold in the optional external collectors."""
    with open(args.input, encoding="utf-8") as fh:
        data = json.load(fh)

    by_day = data.get("byDay")
    if isinstance(by_day, dict) and any("/" in k for k in by_day):
        merged: dict[str, dict] = {}
        for key, entry in by_day.items():
            norm = _norm_day_key(key)
            target = merged.setdefault(norm, {"total": 0, "requests": 0})
            target["total"] = target.get("total", 0) + (entry.get("total", 0) or 0)
            target["requests"] = target.get("requests", 0) + (entry.get("requests", 0) or 0)
        data["byDay"] = merged

    if not args.no_claude:
        merge_claude_usage(data, args.claude_input)
    if not args.no_zcode:
        merge_zcode_usage(data, args.zcode_input)
    if not args.no_qwen:
        merge_qwen_usage(data, args.qwen_input)
    if not args.no_gemini:
        merge_gemini_usage(data, args.gemini_input)
    if not args.no_opencode:
        merge_opencode_usage(data, args.opencode_input)
    if not args.no_codex:
        merge_codex_usage(data, args.codex_input)
    if not args.no_freebuff:
        merge_freebuff_usage(data, args.freebuff_input)
    return data


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", default=os.path.expanduser("~/.pi/agent/token-usage.json"))
    ap.add_argument(
        "--claude-input",
        default=None,
        help="Claude Code data dir (default: local dir + ~/.local/share/claude-archive* dirs)",
    )
    ap.add_argument("--no-claude", action="store_true", help="render Pi data only")
    ap.add_argument(
        "--zcode-input",
        default=None,
        help="ZCode sqlite db (default: live db + ~/.zcode/cli/db/db-prev-*.sqlite archives)",
    )
    ap.add_argument("--no-zcode", action="store_true", help="skip ZCode usage")
    ap.add_argument(
        "--qwen-input",
        default=None,
        help="Qwen Code home (default: live home + ~/.local/share/qwen-archive*/.qwen archives)",
    )
    ap.add_argument("--no-qwen", action="store_true", help="skip Qwen Code usage")
    ap.add_argument(
        "--gemini-input",
        default=None,
        help="Gemini CLI tmp home (default: live home + ~/.local/share/gemini-archive*/.gemini/tmp archives)",
    )
    ap.add_argument("--no-gemini", action="store_true", help="skip Gemini CLI usage")
    ap.add_argument(
        "--opencode-input",
        default=None,
        help="path to opencode.db (default: ~/.local/share/opencode/opencode.db)",
    )
    ap.add_argument("--no-opencode", action="store_true", help="skip OpenCode usage")
    ap.add_argument(
        "--codex-input",
        default=None,
        help="path to a sessions root (default: ~/.codex/sessions)",
    )
    ap.add_argument("--no-codex", action="store_true", help="skip Codex CLI usage")
    ap.add_argument(
        "--freebuff-input",
        default=None,
        help="path to freebuff-usage-daily.json (default: next to this script)",
    )
    ap.add_argument("--no-freebuff", action="store_true", help="skip Freebuff usage")
    ap.add_argument(
        "--emit-series",
        metavar="PATH",
        default=None,
        help="collect locally and dump the merged daily series as JSON (no SVG)",
    )
    ap.add_argument(
        "--series",
        metavar="PATH",
        default=None,
        help="render from a pre-collected series JSON instead of local telemetry",
    )
    ap.add_argument("--output", default="token-heatmap.svg")
    ap.add_argument(
        "--chart-output",
        metavar="PATH",
        default=None,
        help="also render the day-by-day chart (per-day bars + cumulative) to PATH",
    )
    ap.add_argument(
        "--goal",
        type=int,
        default=GOAL_TOKENS,
        help=f"cumulative token goal for the chart progress bar (default: {GOAL_TOKENS:,})",
    )
    ap.add_argument(
        "--since",
        default=None,
        help="YYYY-MM-DD: start the chart's per-day bars here (cumulative keeps its baseline)",
    )
    ap.add_argument("--today", default=None, help="YYYY-MM-DD (default: today)")
    ap.add_argument("--theme", choices=("auto", "dark", "light"), default="auto")
    args = ap.parse_args()

    if args.emit_series and args.series:
        ap.error("--emit-series and --series are mutually exclusive")

    if args.emit_series:
        data = collect(args)
        # slim series: only the fields build() reads — small enough to commit
        # to the public profile repo on every change
        series = {
            "byDay": {
                day: {"total": day_usage.get("total", 0), "requests": day_usage.get("requests", 0)}
                for day, day_usage in data.get("byDay", {}).items()
            },
            "total": {"requests": data.get("total", {}).get("requests", 0)},
            "updatedAt": data.get("updatedAt"),
        }
        payload = json.dumps(series, separators=(",", ":"), sort_keys=True)
        with open(args.emit_series, "w", encoding="utf-8") as fh:
            fh.write(payload)
        print(f"wrote {args.emit_series} ({len(payload):,} bytes)")
        return 0

    if args.series:
        with open(args.series, encoding="utf-8") as fh:
            data = json.load(fh)
        if not isinstance(data, dict) or not isinstance(data.get("byDay"), dict):
            print(f"{args.series}: expected a series JSON with a byDay object", file=sys.stderr)
            return 1
    else:
        data = collect(args)

    today = dt.date.fromisoformat(args.today) if args.today else dt.date.today()
    svg = build(data, today, args.theme)

    with open(args.output, "w", encoding="utf-8") as fh:
        fh.write(svg)
    print(f"wrote {args.output} ({len(svg):,} bytes)")

    if args.chart_output:
        if args.goal <= 0:
            ap.error("--goal must be positive")
        since = None
        if args.since:
            try:
                since = dt.date.fromisoformat(args.since)
            except ValueError:
                ap.error(f"--since: expected YYYY-MM-DD, got {args.since!r}")
        chart = build_chart(data, today, args.theme, goal=args.goal, since=since)
        with open(args.chart_output, "w", encoding="utf-8") as fh:
            fh.write(chart)
        print(f"wrote {args.chart_output} ({len(chart):,} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""
Export trading data to docs/data.json for GitHub Pages PWA.
Can be run standalone or called from the trading engine.

Usage:
    python export_data.py              # Export only
    python export_data.py --push       # Export + git commit + push
"""

import json
import os
import re
import subprocess
import sys
import sqlite3
from datetime import datetime, timezone
from collections import deque

# ── Paths ──
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE_DIR, "trading_system.db")
LOG_PATH = os.path.join(BASE_DIR, "trading.log")
DOCS_DIR = os.path.join(BASE_DIR, "docs")
DATA_JSON = os.path.join(DOCS_DIR, "data.json")

# ── Log Patterns ──
REGIME_RE = re.compile(r"Regime: (\w+) \(conf: (\d+)%\)")
DECISION_RE = re.compile(r"Decision: (\w+) \| Conf: (\d+)% \| Edge: (\w+) \| Raw: ([+-]?\d+\.\d+) \| Threshold: ([.\d]+)")
FACTOR_RE = re.compile(r"(\w[\w\s]*\w)\s*:\s*([+-]?\d+\.\d+)\s*\(w=([.\d]+)\)\s*\|(.+)")
FEATURES_RE = re.compile(r"Features computed \| close=([.\d]+) ATR=([.\d]+) ADX=([.\d]+) RSI=([.\d]+)")
PIPELINE_RE = re.compile(r"Pipeline \[(\w+)\]")
HEALTH_RE = re.compile(r"Health: (\w+) @ \$([\d,.]+) \| Price: \$([\d,.]+) \| P/L: \$([+-]?[\d.]+)")

NOISE_FILTERS = (
    "httpx", "getUpdates", "apscheduler", "deleteWebhook",
    "getMe", "telegram.ext", "sendMessage", "HTTP Request",
)


def parse_log():
    """Parse the entire trading.log into structured data."""
    if not os.path.exists(LOG_PATH):
        return {"lines": [], "parsed": {}}

    with open(LOG_PATH, "r", encoding="utf-8", errors="replace") as f:
        lines = f.readlines()

    parsed = {
        "pipelines": [], "decisions": [], "regimes": [],
        "factors": [], "features": [], "health_checks": [],
    }
    raw_lines = []
    current_pipeline = None

    for line in lines:
        line = line.strip().replace('\r', '')
        if not line:
            continue
        if any(n in line for n in NOISE_FILTERS):
            continue

        parts = line.split(" | ", 3)
        if len(parts) < 3:
            continue

        timestamp = parts[0].strip()
        source = parts[1].strip()
        level = parts[2].strip()
        content = parts[3] if len(parts) > 3 else ""

        raw_lines.append({
            "time": timestamp, "source": source,
            "level": level, "content": content,
        })

        m = PIPELINE_RE.search(content)
        if m:
            current_pipeline = m.group(1)

        m = REGIME_RE.search(content)
        if m:
            parsed["regimes"].append({
                "regime": m.group(1), "confidence": int(m.group(2)),
                "time": timestamp, "pipeline": current_pipeline,
            })

        m = FEATURES_RE.search(content)
        if m:
            parsed["features"].append({
                "close": float(m.group(1)), "atr": float(m.group(2)),
                "adx": float(m.group(3)), "rsi": float(m.group(4)),
                "time": timestamp,
            })

        m = FACTOR_RE.search(content)
        if m:
            parsed["factors"].append({
                "group": m.group(1).strip(), "score": float(m.group(2)),
                "weight": float(m.group(3)), "details": m.group(4).strip(),
                "time": timestamp, "pipeline": current_pipeline,
            })

        m = DECISION_RE.search(content)
        if m:
            parsed["decisions"].append({
                "direction": m.group(1), "confidence": int(m.group(2)),
                "edge": m.group(3), "raw": float(m.group(4)),
                "threshold": float(m.group(5)),
                "time": timestamp, "pipeline": current_pipeline,
            })

        m = HEALTH_RE.search(content)
        if m:
            parsed["health_checks"].append({
                "direction": m.group(1),
                "entry": m.group(2).replace(",", ""),
                "price": m.group(3).replace(",", ""),
                "pnl": m.group(4), "time": timestamp,
            })

    return {"lines": raw_lines[-200:], "parsed": parsed}


def query_db():
    """Query SQLite database for all trading data."""
    if not os.path.exists(DB_PATH):
        return {"trades": [], "equity": [], "events": [], "journal": [], "stats": {}}

    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    result = {}

    try:
        rows = conn.execute("SELECT * FROM trades ORDER BY timestamp DESC LIMIT 50").fetchall()
        result["trades"] = [dict(r) for r in rows]
    except Exception:
        result["trades"] = []

    try:
        rows = conn.execute("SELECT * FROM equity_snapshots ORDER BY timestamp DESC LIMIT 100").fetchall()
        result["equity"] = [dict(r) for r in rows]
    except Exception:
        result["equity"] = []

    try:
        rows = conn.execute("""
            SELECT * FROM events
            WHERE event_type IN ('DECISION_MADE', 'RISK_EVALUATED', 'REGIME_DETECTED')
            ORDER BY timestamp DESC LIMIT 50
        """).fetchall()
        events = []
        for r in rows:
            d = dict(r)
            try:
                d["payload"] = json.loads(d.get("payload", "{}"))
            except Exception:
                d["payload"] = {}
            events.append(d)
        result["events"] = events
    except Exception:
        result["events"] = []

    try:
        rows = conn.execute("SELECT * FROM trade_journal ORDER BY timestamp DESC LIMIT 100").fetchall()
        journal = []
        for r in rows:
            d = dict(r)
            try:
                d["group_scores"] = json.loads(d.get("group_scores", "{}") or "{}")
            except Exception:
                d["group_scores"] = {}
            journal.append(d)
        result["journal"] = journal
    except Exception:
        result["journal"] = []

    try:
        row = conn.execute(
            "SELECT COUNT(*) as cnt, SUM(CASE WHEN pnl > 0 THEN 1 ELSE 0 END) as wins, "
            "SUM(pnl) as total_pnl FROM trades WHERE status != 'OPEN'"
        ).fetchone()
        if row:
            result["stats"] = {
                "total_trades": row["cnt"] or 0,
                "wins": row["wins"] or 0,
                "total_pnl": round(row["total_pnl"] or 0, 2),
                "win_rate": round((row["wins"] or 0) / max(row["cnt"] or 1, 1) * 100, 1),
            }
        else:
            result["stats"] = {}
    except Exception:
        result["stats"] = {}

    conn.close()
    return result


def export():
    """Export all data to docs/data.json."""
    os.makedirs(DOCS_DIR, exist_ok=True)

    data = {
        "log": parse_log(),
        "db": query_db(),
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "version": "2.1",
    }

    with open(DATA_JSON, "w", encoding="utf-8") as f:
        json.dump(data, f, default=str, ensure_ascii=False, indent=None)

    size_kb = os.path.getsize(DATA_JSON) / 1024
    print(f"[OK] Exported data.json ({size_kb:.1f} KB) -> {DATA_JSON}")
    return data


def git_push():
    """Commit and push docs/data.json to GitHub."""
    try:
        subprocess.run(["git", "add", "docs/"], cwd=BASE_DIR, check=True, capture_output=True)
        now = datetime.now().strftime("%Y-%m-%d %H:%M")
        subprocess.run(
            ["git", "commit", "-m", f"📊 data update {now}"],
            cwd=BASE_DIR, check=True, capture_output=True,
        )
        subprocess.run(["git", "push"], cwd=BASE_DIR, check=True, capture_output=True)
        print("[OK] Pushed to GitHub")
    except subprocess.CalledProcessError as e:
        stderr = e.stderr.decode() if e.stderr else ""
        if "nothing to commit" in stderr:
            print("[INFO] No changes to push")
        else:
            print(f"[WARN] Git error: {stderr}")


if __name__ == "__main__":
    export()
    if "--push" in sys.argv:
        git_push()

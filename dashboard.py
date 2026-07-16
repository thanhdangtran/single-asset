"""
Dashboard API Server — Serves trading data from log + SQLite DB.
Run: python dashboard.py
Opens at http://localhost:8050
"""

import json
import os
import sqlite3
import re
from http.server import HTTPServer, SimpleHTTPRequestHandler
from urllib.parse import urlparse, parse_qs
from datetime import datetime, timezone
from collections import deque

# ── Config ──
PORT = 8050
DB_PATH = os.path.join(os.path.dirname(__file__), "trading_system.db")
LOG_PATH = os.path.join(os.path.dirname(__file__), "trading.log")
DASHBOARD_PATH = os.path.join(os.path.dirname(__file__), "dashboard.html")

# ── Log parsing patterns ──
PIPELINE_RE = re.compile(r"Pipeline \[(\w+)\]")
REGIME_RE = re.compile(r"Regime: (\w+) \(conf: (\d+)%\)")
DECISION_RE = re.compile(r"Decision: (\w+) \| Conf: (\d+)% \| Edge: (\w+) \| Raw: ([+-]?\d+\.\d+) \| Threshold: ([.\d]+)")
FACTOR_RE = re.compile(r"(\w[\w\s]*\w)\s*:\s*([+-]?\d+\.\d+)\s*\(w=([.\d]+)\)\s*\|(.+)")
FEATURES_RE = re.compile(r"Features computed \| close=([.\d]+) ATR=([.\d]+) ADX=([.\d]+) RSI=([.\d]+)")
TRADE_SETUP_RE = re.compile(r"Trade setup: (\w+) \|.*Leverage: ([\d.]+)x.*Entry: ([\d.]+).*Size: ([\d.]+) BTC \(\$([\d.]+)\).*SL: ([\d.]+).*TP: ([\d.]+).*Risk: \$([\d.]+)")
TRADE_OPEN_RE = re.compile(r"Trade opened: (\w+) (\w+) @ ([\d.]+)")
HEALTH_RE = re.compile(r"Health: (\w+) @ \$([\d,.]+) \| Price: \$([\d,.]+) \| P/L: \$([+-]?[\d.]+)")
EQUITY_RE = re.compile(r"Equity: \$([\d.]+)")
STARTUP_RE = re.compile(r"Trading Engine V[\d.]+ -- (\w+) mode")
MILESTONE_RE = re.compile(r"Milestone (\d+)")
CLOSED_RE = re.compile(r"Closed: (\w+)")
POST_GRADE_RE = re.compile(r"Post-trade GRADED.*Entry: (\w) \| Exit: (\w) \| Decision: (\w+)")


def parse_log_tail(n=0):
    """Read entire log file, parse into structured data. n is ignored (reads all)."""
    if not os.path.exists(LOG_PATH):
        return {"lines": [], "parsed": {}}

    with open(LOG_PATH, "r", encoding="utf-8", errors="replace") as f:
        lines = f.readlines()

    raw_lines = []
    parsed = {
        "pipelines": [],
        "decisions": [],
        "regimes": [],
        "factors": [],
        "features": [],
        "trades": [],
        "health_checks": [],
        "milestones": [],
        "grades": [],
    }

    current_pipeline = None

    for line in lines:
        line = line.strip().replace('\r', '')
        if not line:
            continue

        # Filter out noisy lines
        if any(noise in line for noise in (
            "httpx", "getUpdates", "apscheduler", "deleteWebhook",
            "getMe", "telegram.ext", "sendMessage", "HTTP Request",
        )):
            continue

        # Extract timestamp and content
        parts = line.split(" | ", 3)
        if len(parts) < 3:
            continue

        timestamp = parts[0].strip()
        source = parts[1].strip()
        level = parts[2].strip()
        content = parts[3] if len(parts) > 3 else ""

        raw_lines.append({
            "time": timestamp,
            "source": source,
            "level": level,
            "content": content,
        })

        # Parse specific patterns
        m = PIPELINE_RE.search(content)
        if m:
            current_pipeline = m.group(1)
            parsed["pipelines"].append({"id": current_pipeline, "time": timestamp})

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

        m = TRADE_SETUP_RE.search(content)
        if m:
            parsed["trades"].append({
                "type": "setup", "direction": m.group(1),
                "leverage": float(m.group(2)), "entry": float(m.group(3)),
                "size_btc": float(m.group(4)), "size_usd": float(m.group(5)),
                "sl": float(m.group(6)), "tp": float(m.group(7)),
                "risk": float(m.group(8)), "time": timestamp,
            })

        m = HEALTH_RE.search(content)
        if m:
            parsed["health_checks"].append({
                "direction": m.group(1),
                "entry": m.group(2).replace(",", ""),
                "price": m.group(3).replace(",", ""),
                "pnl": m.group(4),
                "time": timestamp, "raw": content,
            })

        m = MILESTONE_RE.search(content)
        if m:
            parsed["milestones"].append({
                "level": int(m.group(1)), "time": timestamp,
            })

        m = POST_GRADE_RE.search(content)
        if m:
            parsed["grades"].append({
                "entry": m.group(1), "exit": m.group(2),
                "decision": m.group(3), "time": timestamp,
            })

    return {"lines": raw_lines[-200:], "parsed": parsed}


def query_db():
    """Query SQLite for trades, equity, events, journal."""
    if not os.path.exists(DB_PATH):
        return {"trades": [], "equity": [], "events": [], "journal": [], "config": {}}

    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row

    result = {}

    # Trades
    try:
        rows = conn.execute(
            "SELECT * FROM trades ORDER BY timestamp DESC LIMIT 50"
        ).fetchall()
        result["trades"] = [dict(r) for r in rows]
    except Exception:
        result["trades"] = []

    # Equity snapshots
    try:
        rows = conn.execute(
            "SELECT * FROM equity_snapshots ORDER BY timestamp DESC LIMIT 100"
        ).fetchall()
        result["equity"] = [dict(r) for r in rows]
    except Exception:
        result["equity"] = []

    # Recent events (last 50 important ones)
    try:
        rows = conn.execute("""
            SELECT * FROM events
            WHERE event_type IN ('DECISION_MADE', 'RISK_EVALUATED', 'REGIME_DETECTED',
                                 'PIPELINE_SKIPPED', 'POSITION_HEALTH_CHECK')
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

    # Trade journal
    try:
        rows = conn.execute(
            "SELECT * FROM trade_journal ORDER BY timestamp DESC LIMIT 100"
        ).fetchall()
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

    # Summary stats
    try:
        stats = {}
        row = conn.execute(
            "SELECT COUNT(*) as cnt, SUM(CASE WHEN pnl > 0 THEN 1 ELSE 0 END) as wins, "
            "SUM(pnl) as total_pnl FROM trades WHERE status != 'OPEN'"
        ).fetchone()
        if row:
            stats = {
                "total_trades": row["cnt"] or 0,
                "wins": row["wins"] or 0,
                "total_pnl": round(row["total_pnl"] or 0, 2),
                "win_rate": round((row["wins"] or 0) / max(row["cnt"] or 1, 1) * 100, 1),
            }
        result["stats"] = stats
    except Exception:
        result["stats"] = {}

    conn.close()
    return result


def run_scan():
    """Run a fresh pipeline scan (like /scan) + export data.json."""
    scan_result = {"status": "error", "message": "unknown"}

    try:
        from data.fetcher import BinanceFetcher
        from data.features import FeatureComputer
        from risk.engine import RiskEngine
        from core.pipeline import Pipeline
        from core.database import init_db, get_session
        from core.models import Event
        from export_data import export

        init_db()

        # Create standalone pipeline
        fetcher = BinanceFetcher()
        fc = FeatureComputer(fetcher)

        equity = 50.0
        try:
            session = get_session()
            from core.models import EquitySnapshot
            snap = session.query(EquitySnapshot).order_by(
                EquitySnapshot.timestamp.desc()
            ).first()
            if snap:
                equity = snap.total
            session.close()
        except Exception:
            pass

        risk = RiskEngine(equity)
        pipeline = Pipeline(fc, risk)

        # Run the pipeline
        result = pipeline.run()

        # Build response
        scan_result = {
            "status": "ok",
            "eval_id": result.eval_id,
            "timestamp": result.timestamp.isoformat(),
            "skipped": result.skipped,
            "skip_reason": result.skip_reason,
        }

        if result.features:
            scan_result["features"] = {
                "close": result.features.close_1h,
                "atr": result.features.atr_1h,
                "adx": result.features.adx_1h,
                "rsi": result.features.rsi_1h,
            }

        if result.regime:
            scan_result["regime"] = {
                "regime": result.regime.regime,
                "confidence": result.regime.confidence,
            }

        if result.decision:
            scan_result["decision"] = {
                "direction": result.decision.direction,
                "confidence": result.decision.confidence,
                "edge": result.decision.edge,
                "raw_score": result.decision.raw_score,
            }

        if result.trade_setup:
            scan_result["trade_setup"] = {
                "direction": result.trade_setup.direction,
                "leverage": result.trade_setup.leverage,
                "entry": result.trade_setup.entry_price,
                "sl": result.trade_setup.sl_price,
                "tp": result.trade_setup.tp_price,
            }

        # Export fresh data.json
        export()

        # Also return full dashboard data
        scan_result["log"] = parse_log_tail()
        scan_result["db"] = query_db()
        scan_result["exported_at"] = datetime.now(timezone.utc).isoformat()

    except Exception as e:
        scan_result = {"status": "error", "message": str(e)}

    return scan_result


class DashboardHandler(SimpleHTTPRequestHandler):
    """HTTP handler for dashboard API + static files."""

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path

        if path == "/" or path == "/dashboard":
            self._serve_html()
        elif path == "/api/log":
            n = int(parse_qs(parsed.query).get("n", [300])[0])
            self._json_response(parse_log_tail(n))
        elif path == "/api/db":
            self._json_response(query_db())
        elif path == "/api/all":
            data = {
                "log": parse_log_tail(300),
                "db": query_db(),
                "server_time": datetime.now(timezone.utc).isoformat(),
            }
            self._json_response(data)
        elif path == "/api/scan":
            self._json_response(run_scan())
        else:
            self.send_error(404)

    def do_OPTIONS(self):
        """Handle CORS preflight for PWA on GitHub Pages."""
        self.send_response(204)
        self._cors_headers()
        self.end_headers()

    def _serve_html(self):
        try:
            with open(DASHBOARD_PATH, "r", encoding="utf-8") as f:
                content = f.read().encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", len(content))
            self.end_headers()
            self.wfile.write(content)
        except FileNotFoundError:
            self.send_error(404, "dashboard.html not found")

    def _json_response(self, data):
        body = json.dumps(data, default=str, ensure_ascii=False).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", len(body))
        self._cors_headers()
        self.end_headers()
        self.wfile.write(body)

    def _cors_headers(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "*")

    def log_message(self, format, *args):
        pass  # Suppress HTTP logs


if __name__ == "__main__":
    server = HTTPServer(("0.0.0.0", PORT), DashboardHandler)
    print(f"\n  BTCUSDT Trading Dashboard")
    print(f"  http://localhost:{PORT}")
    print(f"  DB: {DB_PATH}")
    print(f"  Log: {LOG_PATH}")
    print(f"  Press Ctrl+C to stop\n")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nDashboard stopped.")
        server.server_close()

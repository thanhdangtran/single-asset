"""
Telegram message formatters - V2.1
Text thuan, khong icon, khong gach.
"""

from typing import Optional
from risk.engine import TradeSetup, MilestoneUpdate
from strategy.decision import Decision


VN_NAMES = {
    "trend": "Xu huong",
    "momentum": "Dong luong",
    "positioning": "Vi the",
    "mean_reversion": "Hoi quy TB",
}


def format_signal_alert(decision: Decision, setup: TradeSetup) -> str:
    dir_vn = "MUA (LONG)" if decision.direction == "LONG" else "BAN (SHORT)"

    lines = [
        f"[TIN HIEU] {dir_vn}",
        f"Do tin cay: {decision.confidence:.0%}",
        f"Canh: {decision.edge}",
        f"Che do TT: {decision.regime} ({decision.regime_confidence:.0%})",
        f"",
        f"Nhan to:",
    ]

    for name, score in decision.group_scores.items():
        tag = "[+]" if name in decision.agreement else "[!]" if name in decision.conflict else "[ ]"
        vn = VN_NAMES.get(name, name)
        lines.append(f"  {vn}: {score:+.3f} {tag}")

    agree_str = ", ".join(VN_NAMES.get(a, a) for a in decision.agreement) if decision.agreement else "khong"
    conflict_str = ", ".join(VN_NAMES.get(c, c) for c in decision.conflict) if decision.conflict else "khong"

    lines.extend([
        f"",
        f"Dong thuan: {agree_str}",
        f"Xung dot: {conflict_str}",
        f"",
        f"Gia vao: ${setup.entry_price:,.2f}",
        f"Cat lo: ${setup.sl_price:,.2f}",
        f"Chot loi: ${setup.tp_price:,.2f}",
        f"Khoi luong: {setup.position_size:.6f} BTC (${setup.position_value:,.2f})",
        f"Rui ro: ${setup.risk_amount:,.2f} (he so: {setup.size_scale})",
        f"ATR: ${setup.atr:,.2f} | Nguong: {decision.threshold}",
        f"",
        f"Xac nhan trong 5 phut",
    ])

    return "\n".join(lines)


def format_no_edge(decision: Decision) -> str:
    lines = [
        f"[CHUA CO TIN HIEU]",
        f"Diem tong: {decision.raw_score:+.3f} (nguong: {decision.threshold})",
        f"Do tin cay: {decision.confidence:.0%}",
        f"Che do TT: {decision.regime} ({decision.regime_confidence:.0%})",
        f"",
        f"Nhan to:",
    ]

    for name, score in decision.group_scores.items():
        tag = "[+]" if name in decision.agreement else "[!]" if name in decision.conflict else "[ ]"
        vn = VN_NAMES.get(name, name)
        lines.append(f"  {vn}: {score:+.3f} {tag}")

    agree_str = ", ".join(VN_NAMES.get(a, a) for a in decision.agreement) if decision.agreement else "khong"
    conflict_str = ", ".join(VN_NAMES.get(c, c) for c in decision.conflict) if decision.conflict else "khong"

    lines.extend([
        f"",
        f"Dong thuan: {agree_str}",
        f"Xung dot: {conflict_str}",
        f"Ly do: {decision.reasoning}",
    ])

    return "\n".join(lines)


def format_trade_opened(setup: TradeSetup, trade_type: str) -> str:
    type_vn = "Ao" if trade_type == "PHANTOM" else "That"
    dir_vn = "MUA" if setup.direction == "LONG" else "BAN"
    return (
        f"[MO LENH] {type_vn}\n"
        f"{dir_vn} @ ${setup.entry_price:,.2f}\n"
        f"Cat lo: ${setup.sl_price:,.2f} | Chot loi: ${setup.tp_price:,.2f}\n"
        f"KL: {setup.position_size:.6f} BTC"
    )


def format_trade_closed(
    direction: str, entry: float, close: float,
    pnl: float, pnl_pct: float, status: str,
    trade_type: str, milestone: int,
) -> str:
    type_vn = " [Ao]" if trade_type == "PHANTOM" else ""
    dir_vn = "MUA" if direction == "LONG" else "BAN"

    status_vn = {
        "CLOSED_SL": "Cham cat lo",
        "CLOSED_TP": "Cham chot loi",
        "CLOSED_REVERSAL": "Dao chieu",
        "CLOSED_REGIME_DANGER": "Thi truong nguy hiem",
        "CLOSED_TREND_REVERSAL": "Xu huong dao chieu",
    }.get(status, status)

    result = "Lai" if pnl > 0 else "Lo"

    return (
        f"[DONG LENH]{type_vn} {status_vn}\n"
        f"{dir_vn}: ${entry:,.2f} -> ${close:,.2f}\n"
        f"{result}: ${pnl:+,.2f} ({pnl_pct:+.1f}%)\n"
        f"Cot moc dat: {milestone}"
    )


def format_milestone(update: MilestoneUpdate, direction: str, entry: float, price: float) -> str:
    dir_vn = "MUA" if direction == "LONG" else "BAN"
    return (
        f"[COT MOC {update.milestone_reached}]\n"
        f"{dir_vn}: ${entry:,.2f} -> ${price:,.2f}\n"
        f"Cat lo moi: ${update.new_sl:,.2f} | Chot loi moi: ${update.new_tp:,.2f}\n"
        f"Loi nhuan khoa: {update.locked_profit_atr:.1f} ATR"
    )


def format_status(equity: float, active_trade, last_eval, mode: str, regime: str = "") -> str:
    mode_vn = "Mo phong" if mode == "paper" else "That"
    lines = [
        f"[TRANG THAI] {mode_vn}",
        f"Von: ${equity:,.2f}",
        f"Che do TT: {regime or 'Chua xac dinh'}",
    ]
    if active_trade:
        dir_vn = "MUA" if active_trade['direction'] == "LONG" else "BAN"
        lines.extend([
            f"Vi the: {dir_vn} @ ${active_trade['entry']:,.2f}",
            f"Cat lo: ${active_trade['sl']:,.2f} | Chot loi: ${active_trade['tp']:,.2f}",
            f"Cot moc: {active_trade['milestone']}",
        ])
    else:
        lines.append("Vi the: Khong co")
    if last_eval:
        lines.append(f"Danh gia cuoi: {last_eval}")
    return "\n".join(lines)


def format_stats(stats: dict) -> str:
    r, p = stats["real"], stats["phantom"]
    return (
        f"[THONG KE]\n"
        f"Von: ${stats['equity']:,.2f}\n\n"
        f"Lenh that: {r['count']} lenh | Thang: {r['win_rate']:.0f}%\n"
        f"  Lai/Lo: ${r['total_pnl']:+,.2f}\n\n"
        f"Lenh ao: {p['count']} lenh | Thang: {p['win_rate']:.0f}%\n"
        f"  Lai/Lo: ${p['total_pnl']:+,.2f}"
    )


def format_regime_history(regimes: list) -> str:
    if not regimes:
        return "Chua co lich su che do thi truong."
    lines = ["[LICH SU CHE DO TT]"]
    for r in regimes[-10:]:
        lines.append(f"{r['time']} | {r['regime']} ({r['confidence']:.0%})")
    return "\n".join(lines)


def format_skipped(reason: str, regime: str = "", filter_info: str = "") -> str:
    return f"[BO QUA] {reason}\nChe do TT: {regime} | {filter_info}"


def format_journal(data: dict) -> str:
    """Format trade journal data for Telegram."""
    lines = ["[NHAT KY LENH]"]

    # Active trade health checks
    if data.get("active_trade"):
        t = data["active_trade"]
        dir_vn = "MUA" if t["direction"] == "LONG" else "BAN"
        lines.append(f"\nVi the: {dir_vn} @ ${t['entry']:,.2f}")

        checks = data.get("health_checks", [])
        if checks:
            lines.append("Kiem tra suc khoe (realtime):")
            for c in checks:
                agree = "OK" if c["agrees"] else "CANH BAO"
                lines.append(
                    f"  {c['time']} | ${c['price']:,.2f} | "
                    f"L/L: ${c['pnl']:+.4f} ({c['pnl_pct']:+.2f}%) | "
                    f"{c['signal']} [{agree}] | "
                    f"{c['supporting']}+ {c['opposing']}-"
                )
        else:
            lines.append("Chua co du lieu suc khoe")
    else:
        lines.append("\nKhong co vi the dang mo")

    # Post-trade grades
    grades = data.get("grades", [])
    if grades:
        lines.append("\nDiem quyet dinh (sau dong lenh):")
        for g in grades:
            dir_vn = "MUA" if g["direction"] == "LONG" else "BAN"
            lines.append(
                f"  #{g['trade_id']} {dir_vn} | "
                f"L/L: ${g.get('pnl', 0):+.2f} | "
                f"Vao: {g['entry_grade']} | Ra: {g['exit_grade']} | "
                f"Tong: {g['decision_grade']}"
            )
    else:
        lines.append("\nChua co diem quyet dinh")

    return "\n".join(lines)

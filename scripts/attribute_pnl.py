#!/usr/bin/env python3
"""Option P&L factor attribution.

Deterministic, database-agnostic: reads a normalized JSON, computes each risk
factor's contribution per leg, groups them into first / second / cross order
layers, aggregates, and reports the unexplained residual.

No external dependencies. No network, no DB connection, no credential reads.

Usage:
    python attribute_pnl.py --input position.json --output result.json
    python attribute_pnl.py --input position.json --chart attribution.svg
    python attribute_pnl.py --self-test

Input shape: see ../assets/input_template.json and iron_condor_example.json
Output: JSON with per-leg contributions, layer/factor totals, total, residual,
a Markdown table, a text bar chart, and (optionally) a standalone SVG chart.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

FACTORS = ("delta", "gamma", "theta", "vega", "volga", "vanna", "charm")
OPTIONAL_GREEKS = ("gamma", "theta", "vega", "volga", "vanna", "charm")
LAYERS = ("first", "second", "cross")
FACTOR_LAYER = {
    "delta": "first", "vega": "first", "theta": "first",
    "gamma": "second", "volga": "second",
    "vanna": "cross", "charm": "cross",
}
LAYER_LABEL = {
    "first": "一阶（Delta/Vega/Theta）",
    "second": "二阶（Gamma/Volga）",
    "cross": "交叉（Vanna/Charm）",
}
LAYER_SHORT = {"first": "一阶", "second": "二阶", "cross": "交叉"}
# 层内展示顺序：与 LAYER_LABEL 一致（Delta/Vega/Theta），避免按 FACTORS 过滤时错序
LAYER_FACTORS = {
    "first": ("delta", "vega", "theta"),
    "second": ("gamma", "volga"),
    "cross": ("vanna", "charm"),
}
LABEL = {
    "delta": "Delta（方向）",
    "gamma": "Gamma（凸性）",
    "theta": "Theta（时间）",
    "vega": "Vega（隐波）",
    "volga": "Volga（V随σ变）",
    "vanna": "Vanna（交叉）",
    "charm": "Charm（Delta衰减）",
}
LAYER_COLOR = {"first": "#4b7fc4", "second": "#e0912c", "cross": "#8659c9"}
RED = "#d64545"   # 正贡献（赚）
GREEN = "#2f9e63"  # 负贡献（亏）
FONT = "system-ui, -apple-system, 'PingFang SC', 'Microsoft YaHei', sans-serif"


def _num(value: Any, field: str) -> float:
    if value is None:
        return 0.0
    try:
        out = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"字段 {field} 不是数字: {value!r}") from exc
    return out


def _side_sign(side: str) -> int:
    s = str(side).strip().lower()
    if s in ("buy", "long", "b", "多", "买入", "买"):
        return 1
    if s in ("sell", "short", "s", "空", "卖出", "卖"):
        return -1
    raise ValueError(f"无法识别 side={side!r}；用 buy/long 或 sell/short")


def _resolve_market(leg: dict, global_market: dict) -> dict[str, float]:
    """逐腿市场覆盖：leg.market 里出现的字段覆盖全局 market。

    日历价差/跨品种组合用得上——不同到期日的腿隐波变动不同，
    不同标的的腿 dS 也不同。未覆盖的字段沿用全局值。
    """
    out = {
        "dS": _num(global_market.get("dS"), "market.dS"),
        "dSigma": _num(global_market.get("dSigma"), "market.dSigma"),
        "dT": _num(global_market.get("dT"), "market.dT"),
    }
    override = leg.get("market")
    if override:
        if not isinstance(override, dict):
            raise ValueError(f"leg.market 必须是对象: {override!r}")
        for key in ("dS", "dSigma", "dT"):
            if key in override and override[key] is not None:
                out[key] = _num(override[key], f"leg.market.{key}")
    return out


def attribute(payload: dict) -> dict:
    """Compute factor contributions from a normalized payload."""
    market = payload.get("market") or {}
    legs = payload.get("legs") or []
    if not legs:
        raise ValueError("legs 为空：至少需要一条腿")

    per_leg: list[dict] = []
    totals: dict[str, float] = {k: 0.0 for k in FACTORS}
    layer_totals: dict[str, float] = {k: 0.0 for k in LAYERS}

    for idx, leg in enumerate(legs):
        side_sign = _side_sign(leg.get("side"))
        qty = _num(leg.get("qty"), f"legs[{idx}].qty")
        multiplier = _num(leg.get("multiplier"), f"legs[{idx}].multiplier")
        if multiplier == 0:
            raise ValueError(f"legs[{idx}].multiplier 不能为 0，必须显式给出合约乘数")

        m = _resolve_market(leg, market)
        d_s, d_sigma, d_t = m["dS"], m["dSigma"], m["dT"]

        g = leg.get("greeks") or {}
        if g.get("delta") is None:
            raise ValueError(
                f"legs[{idx}].greeks.delta 缺失：delta 是必填项，不能让缺失值参与归因"
            )
        # 记录哪些 Greek 是"没提供"，而不是"等于零"——两者在报告里必须能区分
        missing = [k for k in OPTIONAL_GREEKS if g.get(k) is None]
        delta = _num(g.get("delta"), "greeks.delta")
        gamma = _num(g.get("gamma"), "greeks.gamma")
        theta = _num(g.get("theta"), "greeks.theta")
        vega = _num(g.get("vega"), "greeks.vega")
        volga = _num(g.get("volga"), "greeks.volga")
        vanna = _num(g.get("vanna"), "greeks.vanna")
        charm = _num(g.get("charm"), "greeks.charm")

        # 每份贡献（一阶直接乘；二阶/交叉按 Taylor 展开拆开）
        per_share = {
            "delta": delta * d_s,
            "gamma": 0.5 * gamma * d_s * d_s,
            "theta": theta * d_t,
            "vega": vega * d_sigma,
            "volga": 0.5 * volga * d_sigma * d_sigma,
            "vanna": vanna * d_s * d_sigma,
            "charm": charm * d_s * d_t,
        }
        scale = side_sign * qty * multiplier
        contrib = {k: scale * per_share[k] for k in FACTORS}
        for k in FACTORS:
            totals[k] += contrib[k]

        leg_layers = {
            layer: sum(contrib[k] for k in FACTORS if FACTOR_LAYER[k] == layer)
            for layer in LAYERS
        }
        for layer in LAYERS:
            layer_totals[layer] += leg_layers[layer]

        per_leg.append({
            "contract": leg.get("contract", f"leg_{idx}"),
            "side": leg.get("side"),
            "qty": qty,
            "multiplier": multiplier,
            "scale": scale,
            "market": m,
            "missing_greeks": missing,
            "per_share": per_share,
            "contribution": contrib,
            "layer_contribution": leg_layers,
        })

    total = sum(totals.values())
    missing_by_contract = {
        r["contract"]: r["missing_greeks"] for r in per_leg if r["missing_greeks"]
    }
    warnings: list[str] = []
    if missing_by_contract:
        detail = "；".join(f"{c}: {', '.join(ks)}" for c, ks in missing_by_contract.items())
        warnings.append(
            f"以下高阶 Greek 未提供，其贡献按 0 计入并全部落入残差（报告中以 — 标注）：{detail}"
        )
    out: dict[str, Any] = {
        "market": _resolve_market({}, market),
        "per_leg": per_leg,
        "factor_totals": totals,
        "layer_totals": layer_totals,
        "attributed_total": total,
        "missing_greeks": missing_by_contract,
        "warnings": warnings,
    }
    if "actual_pnl" in payload and payload["actual_pnl"] is not None:
        actual = _num(payload["actual_pnl"], "actual_pnl")
        out["actual_pnl"] = actual
        out["residual"] = actual - total
        out["residual_pct"] = (out["residual"] / abs(actual) * 100.0) if actual else None
    return out


def _missing_state(result: dict, key: str) -> str:
    """返回值：'all' 全部腿未提供、'partial' 部分腿未提供、'none' 完整。"""
    legs = result.get("per_leg", [])
    if not legs:
        return "none"
    n = sum(1 for l in legs if key in l.get("missing_greeks", []))
    if n == len(legs):
        return "all"
    return "partial" if n else "none"


def render_table(result: dict) -> str:
    """Markdown table, grouped by factor layer, for pasting into reports.

    未提供的 Greek 显示为 —，不与真实的 0.00 混淆。
    """
    lines = ["| 层 | 因子 | 贡献（元） |", "|---|---|---:|"]
    for layer in LAYERS:
        for k in LAYER_FACTORS[layer]:
            state = _missing_state(result, k)
            if state == "all":
                cell = "—"
            elif state == "partial":
                cell = f"{result['factor_totals'][k]:.2f}*"
            else:
                cell = f"{result['factor_totals'][k]:.2f}"
            lines.append(f"| {LAYER_SHORT[layer]} | {LABEL[k]} | {cell} |")
        lines.append(
            f"| **{LAYER_SHORT[layer]}小计** | | **{result['layer_totals'][layer]:.2f}** |"
        )
    lines.append(f"| **归因合计** | | **{result['attributed_total']:.2f}** |")
    if "residual" in result:
        lines.append(f"| 残差（未拆干净） | | {result['residual']:.2f} |")
        lines.append(f"| 实际盈亏 | | {result['actual_pnl']:.2f} |")
    if any(_missing_state(result, k) != "none" for k in FACTORS):
        lines.append("| 说明 | | — = 该 Greek 未提供，其贡献落入残差；* = 部分腿缺失 |")

    # 分项按两位小数显示、小计按未舍入值计算，两者相加可能差 0.01 元。
    # 出现这种尾差时显式说明，避免读者把显示差异误当成算错。
    rounding_gap = False
    for layer in LAYERS:
        shown = sum(round(result["factor_totals"][k], 2) for k in LAYER_FACTORS[layer])
        if abs(shown - round(result["layer_totals"][layer], 2)) >= 0.005:
            rounding_gap = True
            break
    if not rounding_gap:
        shown_total = sum(
            round(result["factor_totals"][k], 2)
            for layer in LAYERS for k in LAYER_FACTORS[layer]
        )
        if abs(shown_total - round(result["attributed_total"], 2)) >= 0.005:
            rounding_gap = True
    if rounding_gap:
        lines.append("| 注 | | 分项显示两位小数、小计按未舍入值计算，逐项相加与层小计可能有 0.01 元尾差 |")
    return "\n".join(lines)


def render_text_chart(result: dict, width: int = 20) -> str:
    """Text bar chart: negative extends left of the zero line, positive right."""
    vals = result["factor_totals"]
    max_abs = max([abs(v) for v in vals.values()] + [1.0])
    lines = [
        f"因子贡献（每格约 {max_abs / width:.1f} 元；← 亏 │ 赚 →）",
        " " * 17 + " " * width + "│" + " " * width,
    ]
    ordered = [k for layer in LAYERS for k in LAYER_FACTORS[layer]]
    for k in ordered:
        v = vals[k]
        n = min(width, int(round(abs(v) / max_abs * width)))
        bar = "█" * n
        left = bar.rjust(width) if v < 0 else " " * width
        right = bar.ljust(width) if v >= 0 else " " * width
        lines.append(f"{LABEL[k]:<18}{left}│{right} {v:>+10.2f}")
    lines.append("-" * 62)
    for layer in LAYERS:
        lines.append(f"{LAYER_LABEL[layer]:<18}小计 {result['layer_totals'][layer]:>+12.2f}")
    lines.append(f"{'归因合计':<18}     {result['attributed_total']:>+12.2f}")
    if "residual" in result:
        lines.append(f"{'残差':<18}     {result['residual']:>+12.2f}")
        lines.append(f"{'实际盈亏':<18}     {result['actual_pnl']:>+12.2f}")
    return "\n".join(lines)


def _esc(text: Any) -> str:
    return str(text).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def render_svg_chart(result: dict, title: str = "期权损益因子归因") -> str:
    """Standalone SVG bar chart, no external dependency, white background.

    Bars: red = positive contribution, green = negative (Chinese market convention).
    Left color chip marks factor layer; each layer ends with a subtotal row.
    """
    # 零线右移、半宽收窄，给负向柱的数字标签留出空间（不压左侧因子名）
    W, ZERO, HALF = 760, 440, 170
    factors = result["factor_totals"]
    max_abs = max([abs(v) for v in factors.values()] + [1.0])

    y = 74
    parts: list[str] = []
    for layer in LAYERS:
        for k in LAYER_FACTORS[layer]:
            v = factors[k]
            parts.append(
                f'<rect x="24" y="{y + 1}" width="4" height="19" '
                f'fill="{LAYER_COLOR[layer]}" rx="2"/>'
            )
            parts.append(
                f'<text x="38" y="{y + 16}" font-family="{FONT}" font-size="12" '
                f'fill="#374151">{_esc(LABEL[k])}</text>'
            )
            state = _missing_state(result, k)
            if state == "all":
                # 未提供 ≠ 等于零：不画条，明确标注 —
                parts.append(
                    f'<text x="45" y="{y + 16}" font-family="{FONT}" font-size="11" '
                    f'fill="#9ca3af">（未提供）</text>'
                )
                parts.append(
                    f'<text x="{ZERO + 9}" y="{y + 16}" font-family="{FONT}" font-size="12" '
                    f'font-weight="600" fill="#9ca3af" text-anchor="start">—</text>'
                )
                y += 27
                continue
            n = abs(v) / max_abs * HALF
            # 四舍五入到分为 0 的，一律中性显示，避免 +0.00 被读成微小盈利
            if round(v, 2) == 0:
                color, shown = "#9ca3af", "0.00"
            elif v > 0:
                color, shown = RED, f"{v:+,.2f}"
            else:
                color, shown = GREEN, f"{v:+,.2f}"
            if state == "partial":
                shown += "*"
            bx, bw = (ZERO, n) if v >= 0 else (ZERO - n, n)
            if bw >= 0.4 and v != 0:
                parts.append(
                    f'<rect x="{bx:.1f}" y="{y + 3}" width="{bw:.1f}" height="15" '
                    f'fill="{color}" rx="2" opacity="0.88"/>'
                )
            vx = ZERO + n + 9 if v >= 0 else ZERO - n - 9
            anchor = "start" if v >= 0 else "end"
            parts.append(
                f'<text x="{vx:.1f}" y="{y + 16}" font-family="{FONT}" font-size="12" '
                f'font-weight="600" fill="{color}" text-anchor="{anchor}">{shown}</text>'
            )
            y += 27
        st = result["layer_totals"][layer]
        parts.append(f'<rect x="24" y="{y}" width="{W - 48}" height="22" fill="#f3f4f6" rx="3"/>')
        parts.append(
            f'<text x="38" y="{y + 15}" font-family="{FONT}" font-size="11" '
            f'fill="#6b7280">{_esc(LAYER_LABEL[layer])} 小计</text>'
        )
        parts.append(
            f'<text x="{W - 38}" y="{y + 15}" font-family="{FONT}" font-size="12" '
            f'font-weight="700" fill="#111827" text-anchor="end">{st:+,.2f}</text>'
        )
        y += 30

    plot_bottom = y
    y += 8
    summary = [("归因合计", result["attributed_total"], "#111827")]
    if "residual" in result:
        summary += [
            ("实际盈亏", result["actual_pnl"], "#111827"),
            ("残差（未拆干净）", result["residual"], "#b45309"),
        ]
    box_h = 20 + 26 * len(summary)
    parts.append(
        f'<rect x="24" y="{y}" width="{W - 48}" height="{box_h}" '
        f'fill="#f8fafc" stroke="#e5e7eb" rx="6"/>'
    )
    for i, (lab, val, color) in enumerate(summary):
        yy = y + 22 + i * 26
        parts.append(
            f'<text x="38" y="{yy}" font-family="{FONT}" font-size="12" '
            f'fill="#4b5563">{_esc(lab)}</text>'
        )
        parts.append(
            f'<text x="{W - 38}" y="{yy}" font-family="{FONT}" font-size="13" '
            f'font-weight="700" fill="{color}" text-anchor="end">{val:+,.2f}</text>'
        )
    H = y + box_h + 20

    mk = result["market"]
    legs_mk = [l.get("market", mk) for l in result.get("per_leg", [])]

    def _effective(key: str):
        """腿间一致时返回该生效值（可能是逐腿覆盖值），不一致返回 None。"""
        vals = {round(float(m.get(key, 0.0)), 10) for m in legs_mk}
        return vals.pop() if len(vals) == 1 else None

    ds_v, sg_v, dt_v = _effective("dS"), _effective("dSigma"), _effective("dT")
    ds_txt = "dS=逐腿" if ds_v is None else f"dS={ds_v:+.4g}"
    sg_txt = "dσ=逐腿" if sg_v is None else f"dσ={sg_v:+.4g} 点"
    dt_txt = "dt=逐腿" if dt_v is None else f"dt={dt_v:+.4g} 天"
    header = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" '
        f'width="{W}" height="{H}" role="img" aria-label="{_esc(title)}">',
        f'<rect width="{W}" height="{H}" fill="#ffffff"/>',
        f'<text x="24" y="34" font-family="{FONT}" font-size="19" font-weight="700" '
        f'fill="#111827">{_esc(title)}</text>',
        f'<text x="24" y="55" font-family="{FONT}" font-size="11" fill="#6b7280">'
        f'{ds_txt} · {sg_txt} · {dt_txt}'
        f'　|　红=正贡献，绿=负贡献 · 单位：元</text>',
        f'<line x1="{ZERO}" y1="66" x2="{ZERO}" y2="{plot_bottom}" '
        f'stroke="#9ca3af" stroke-width="1" stroke-dasharray="4 3"/>',
    ]
    return "\n".join(header + parts + ["</svg>"]) + "\n"


def self_test() -> None:
    """买入跨式 + 卖出跨式 + 逐腿市场覆盖 + 图表生成。"""
    payload = {
        "market": {"dS": 0.05, "dSigma": -2.0, "dT": 1.0},
        "legs": [
            {
                "contract": "STRADDLE-TEST",
                "side": "buy",
                "qty": 1,
                "multiplier": 10000,
                "greeks": {"delta": 0.0, "gamma": 0.8, "theta": -0.02, "vega": 0.03},
            }
        ],
        "actual_pnl": -803.0,
    }
    r = attribute(payload)
    expected = {"gamma": 10.0, "theta": -200.0, "vega": -600.0, "delta": 0.0}
    for k, v in expected.items():
        assert abs(r["factor_totals"][k] - v) < 1e-9, (k, r["factor_totals"][k], v)
    assert abs(r["attributed_total"] - (-790.0)) < 1e-9
    assert abs(r["residual"] - (-13.0)) < 1e-9
    assert abs(r["layer_totals"]["first"] - (-800.0)) < 1e-9
    assert abs(r["layer_totals"]["second"] - 10.0) < 1e-9
    assert abs(r["layer_totals"]["cross"] - 0.0) < 1e-9

    payload["legs"][0]["side"] = "sell"
    payload["actual_pnl"] = 803.0
    r2 = attribute(payload)
    assert abs(r2["attributed_total"] - 790.0) < 1e-9
    assert abs(r2["residual"] - 13.0) < 1e-9
    assert abs(r2["layer_totals"]["first"] - 800.0) < 1e-9

    # 逐腿市场覆盖：近月腿隐波跌 2 点，远月腿只跌 0.5 点
    cal = {
        "market": {"dS": 0.03, "dSigma": -0.5, "dT": 1.0},
        "legs": [
            {"contract": "NEAR", "side": "sell", "qty": 1, "multiplier": 10000,
             "market": {"dSigma": -2.0},
             "greeks": {"delta": 0.30, "vega": 0.02}},
            {"contract": "FAR", "side": "buy", "qty": 1, "multiplier": 10000,
             "greeks": {"delta": 0.35, "vega": 0.02}},
        ],
    }
    rc = attribute(cal)
    assert abs(rc["per_leg"][0]["market"]["dSigma"] - (-2.0)) < 1e-9
    assert abs(rc["per_leg"][1]["market"]["dSigma"] - (-0.5)) < 1e-9
    # NEAR: scale=-10000, vega term = -10000 * 0.02 * (-2) = +400
    # FAR:  scale=+10000, vega term = +10000 * 0.02 * (-0.5) = -100 => +300
    assert abs(rc["factor_totals"]["vega"] - 300.0) < 1e-9

    assert "<svg" in render_svg_chart(r)
    assert "一阶小计" in render_table(r)
    assert "二阶小计" in render_table(r)
    assert "交叉小计" in render_table(r)
    assert "█" in render_text_chart(r)

    # 缺失的 Greek 必须标为 —，不能被当成 0.00 展示
    assert r["missing_greeks"], "应记录缺失的 greeks"
    assert set(r["missing_greeks"]["STRADDLE-TEST"]) == {"volga", "vanna", "charm"}
    assert r["warnings"], "应有缺失提示"
    table = render_table(r)
    assert "| 二阶 | Volga（V随σ变） | — |" in table
    assert "未提供" in render_svg_chart(r)
    # 完整 Greeks 的 payload 不应出现 —
    full = {
        "market": {"dS": 0.05, "dSigma": -2.0, "dT": 1.0},
        "legs": [{
            "contract": "FULL", "side": "buy", "qty": 1, "multiplier": 10000,
            "greeks": {"delta": 0.0, "gamma": 0.8, "theta": -0.02, "vega": 0.03,
                       "volga": 0.0001, "vanna": 0.002, "charm": -0.001},
        }],
    }
    rf = attribute(full)
    assert not rf["missing_greeks"] and not rf["warnings"]
    assert "—" not in render_table(rf)
    print("self-test passed: layers=(-800/+10/0), per-leg override, missing-vs-zero, SVG/text charts")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, help="normalized JSON input")
    parser.add_argument("--output", type=Path, help="result JSON path (default: stdout)")
    parser.add_argument("--chart", type=Path, help="standalone SVG chart path")
    parser.add_argument("--title", default="期权损益因子归因", help="SVG chart title")
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args()

    if args.self_test:
        self_test()
        return
    if not args.input:
        parser.error("需要 --input 或 --self-test")

    payload = json.loads(args.input.read_text(encoding="utf-8"))
    result = attribute(payload)
    result["markdown_table"] = render_table(result)
    result["text_chart"] = render_text_chart(result)
    if args.chart:
        args.chart.write_text(render_svg_chart(result, args.title), encoding="utf-8")
        print(f"chart written: {args.chart}")
    text = json.dumps(result, ensure_ascii=False, indent=2)
    if args.output:
        args.output.write_text(text + "\n", encoding="utf-8")
        print(f"written: {args.output}")
    else:
        print(text)


if __name__ == "__main__":
    main()

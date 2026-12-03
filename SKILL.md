---
name: option-pnl-attribution
description: Decompose an option strategy's realized P&L into delta, gamma, theta, vega and higher-order (vanna/charm/volga) risk factors, grouped into first/second/cross-order layers with an explicit residual bucket. Use when the user asks to 拆损益 / 损益拆分 / 损益归因 / P&L attribution / 归因分析 / 这笔盈亏靠什么赚的 / why did this option position make or lose money, or wants to reconcile a strategy's actual P&L against Greek-factor contributions. Works with any data source via a user-supplied position+Greeks JSON; does not hardcode any database.
agent_created: true
---

# Option P&L Attribution

## Purpose

Attribute an option position's P&L to risk factors so the answer to "赚了多少" becomes "靠什么赚的、靠什么亏的". The deliverable is always a factor table **grouped by order layer with subtotals** (per-factor contribution, sign, layer subtotal, total, residual), plus an SVG chart — never a bare number.

The skill is deliberately **database-agnostic**. It consumes a normalized JSON contract (see `references/data_contract.md`) and computes with `scripts/attribute_pnl.py`. Mapping a real database to that contract is a separate, user-specific step.

## When to use

- 持仓盈亏归因：单腿或多腿策略（call/put、跨式、价差、备兑、铁鹰、蝶式等）按因子拆账，脚本按腿计算、不认策略名
- 日历价差 / 跨品种组合：不同到期日隐波变动不同、不同标的涨跌不同，用逐腿 `market` 覆盖
- 对账差异定位：账户实际盈亏与因子估算对不上，找出残差来自哪一阶
- 事后复盘：判断一笔盈利是方向（delta）、凸性（gamma）、carry（theta）还是隐波（vega）贡献
- 教学/写作：需要一张可核对的分层因子表与图表

Do NOT use for: pricing an option, computing Greeks from scratch (use a pricing library), or a one-line conceptual question about what delta/gamma means.

## Core model（三层因子，逐层小计）

| 层 | 因子 | 贡献公式 | 敏感度随什么变 |
|---|---|---|---|
| 一阶 | Delta | Δ × ΔS | — |
| 一阶 | Vega | V × Δσ | — |
| 一阶 | Theta | Θ × Δt | — |
| 二阶 | Gamma | ½Γ(ΔS)² | Γ 随 S 变 |
| 二阶 | Volga | ½volga(Δσ)² | V 随 σ 变 |
| 交叉 | Vanna | vanna × ΔS × Δσ | Γ 随 σ 变（或 V 随 S 变） |
| 交叉 | Charm | charm × ΔS × Δt | Δ 随 t 变 |

每层的因子逐项列出后给**层小计**，三层相加才是归因合计。二阶与交叉项不得省略——缺数据就写"数据不可得，落入残差"，不能静默当 0。

**缺失 ≠ 零**：某个 Greek 没提供时，`attribute()` 会在 `missing_greeks` 记录，表格与图表显示 `—`（部分腿缺失加 `*`），并在 `warnings` 里列出。不要把没提供的项写成 `0.00`——读表的人会以为这项算过且为零。`delta` 缺失直接报错，因为它是必填项。

- 多腿策略：每条腿按 side 符号（买 +1 / 卖 −1）逐腿算完再按因子加总；输出保留 `per_leg[].layer_contribution` 供逐腿复核。
- **逐腿市场覆盖**：全局 `market` 给同标的同到期的组合；日历价差 / 跨品种在单腿加 `market: {dS?, dSigma?, dT?}` 覆盖，未覆盖字段沿用全局。
- 合约口径：所有 Greek 按**每份**，最后乘 `multiplier × qty`。`multiplier` 必须显式传入，不得假设。
- Δσ 用**隐波的变化**（波动率点数，20%→18% 填 −2），不是标的历史波动率。
- 残差 = 实际盈亏 − 各因子之和。**残差不是误差，是没拆干净的因子**（高阶项、路径依赖、跳空、费用）。必须单列，不得抹平。

完整公式、符号约定与单位陷阱见 `references/factor_model.md`。

## Workflow

1. **确认输入口径** — 读 `references/data_contract.md`，确认能拿到：每条腿的 side/cp/K/到期/multiplier/份数、开仓时点的 Δ Γ Θ V（及 volga/vanna/charm）、标的 S₀→S₁、隐波 σ₀→σ₁、持有天数。缺项就明确标注"不可得"，不得编造。
2. **不要碰数据库配置** — 连接参数一律从用户环境/配置读取；skill 内不得出现任何 host/dbname/password 字面量。若用户给出的是自有库，先让其确认字段映射，或按 `references/data_contract.md` 的示例映射改写。库中 `implied_volatility` 一大批实现存在认购/认沽口径不一致（见 data_contract 的"已知坑"），默认应自行按 Black-76/BS 重算，不要盲信现成列。
3. **生成标准 JSON** — 按 `assets/input_template.json` 形状填持仓与市场变动；多腿参考 `iron_condor_example.json`，逐腿覆盖参考 `calendar_spread_example.json`，写到工作目录。
4. **跑计算并出图** — `python scripts/attribute_pnl.py --input <path>.json --output <path>.json --chart <path>.svg --title "<标题>"`。`--chart` 生成独立 SVG（红=正贡献、绿=负贡献，左侧色块标层，每层带小计）；不传 `--chart` 则只在结果 JSON 里给 `text_chart` 文本条形图。`--self-test` 验证脚本本身。
5. **交付** — 输出分层因子表（含符号与金额、层小计、合计、残差）与 SVG 图表；若有实际盈亏，给出残差金额与占比并列出最可能来源。文字结论用"靠 X 赚、靠 Y 亏"的句式，不给裸数字。
6. **独立校验（必做）** — 用定价库对 T0/T1 两个时点做全价重定价，把 `Taylor 合计` 与实际价差对比。差额应远小于实际盈亏；若同量级，说明输入 Greeks 单位错了、或市场变动太大需改用全价归因。不要只信脚本内部自洽。
7. **校验清单** — 逐条勾选后再交付：符号方向、每份/每手口径、隐波≠历史波、multiplier 已显式、逐腿覆盖是否用对、**七个 Greek 是否齐（缺的显示 — 而非 0.00）**、二阶与交叉是否单列、各层小计相加 = 合计、残差已单列并解释、数据日期与合约代码真实可考。

## Resources

- `references/data_contract.md` — 逻辑字段契约（含逐腿 market 覆盖）、数据库适配示例映射、已知坑（含隐波列口径不一致）
- `references/factor_model.md` — 三层因子公式、分层拆分、符号/单位约定、残差来源、跨式实例口径
- `scripts/attribute_pnl.py` — 确定性因子计算 + 分层小计 + 对账 + SVG/文本图表，输入标准 JSON，零外部依赖
- `assets/input_template.json` — 标准输入模板（买入跨式）
- `assets/iron_condor_example.json` — 四腿铁鹰示例（同到期，全局 market）
- `assets/calendar_spread_example.json` — 日历价差示例（逐腿覆盖 dSigma）

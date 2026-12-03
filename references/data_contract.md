# 数据契约（database-agnostic）

本文件定义 skill 与脚本之间的**逻辑字段契约**。任何数据源（PostgreSQL、CSV、券商 API、Wind/同花顺导出、手工录入）只要能填出下面这张表，就能用 `scripts/attribute_pnl.py`。数据库适配是一次性的、用户侧的工作，**不属于 skill 本身**。

## 一、逻辑字段契约

### market（市场变动，必填）

| 字段 | 类型 | 单位 | 说明 |
|---|---|---|---|
| `dS` | float | 标的价格单位 | S₁ − S₀，标的收盘/结算价之差 |
| `dSigma` | float | **波动率点数** | σ₁ − σ₀，例如 20%→18% 填 `−2`，不是 `−0.02` |
| `dT` | float | 天 | 持有天数，通常取 1 |

### legs（持仓腿，至少一条）

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `contract` | str | 否 | 合约代码，用于表内标识与回溯 |
| `side` | str | 是 | `buy`/`long`/`多` 或 `sell`/`short`/`空` |
| `qty` | int | 是 | 张数 |
| `multiplier` | float | 是 | **合约乘数，必须显式传**，不得假设为 10000 |
| `greeks.delta` | float | 是 | 每份 delta（认购为正、认沽为负） |
| `greeks.gamma` | float | 否 | 每份 gamma |
| `greeks.theta` | float | 否 | 每份每天 theta，卖方为正、买方为负 |
| `greeks.vega` | float | 否 | 每份每**波动率点**vega |
| `greeks.volga` / `vanna` / `charm` | float | 否 | 高阶项；没有就留空，落入残差 |
| `market` | object | 否 | **逐腿市场覆盖**：`{dS?, dSigma?, dT?}`，出现的字段覆盖全局 `market`，其余沿用全局 |

**逐腿覆盖怎么用**：同标的同到期的组合（跨式、铁鹰、蝶式）只填全局 `market`。日历价差、对角价差、跨品种组合要给单腿加 `market`——近月腿隐波跌 2 点、远月只跌 0.5 点时，近月腿写 `"market": {"dSigma": -2.0}`；不同标的的腿写 `"market": {"dS": ...}`。脚本在每条腿的结果里回显实际生效的 `market`，交付前核对。

### actual_pnl（可选）

账户当日实际盈亏（含手续费或不含，需与归因口径一致）。给了才会算残差：
`residual = actual_pnl − attributed_total`。

## 二、单位与符号（最容易错的地方）

1. **Vega 单位**：契约要求"每波动率点"。若数据源给的是"每 1.00 隐波"（即 100 个点），须先除以 100 再传入，否则 Vega 项放大 100 倍。
2. **Gamma 单位**：每份、对标的价格 1 个单位的二阶导。ETF 期权 K=4.20 时 `dS=0.05`，`½Γ(ΔS)²` 与 `Δ×ΔS` 常常差两个数量级，别凭直觉判断大小。
3. **多腿口径**：每条腿单独乘 `side_sign × qty × multiplier`，再按因子加总。**不要先在腿间抵消 Greek 再乘份数**——不同腿可能乘数不同，市场变动也可能不同（逐腿覆盖）。
4. **隐波 ≠ 历史波动率**：Vega/Volga/Vanna 对应的是期权合约的隐含波动率，不是标的已实现波动率。历史波动率只用于 VRP 等对比分析，不进损益归因表。
5. **残差不是误差**：残差来自二阶以上的 Taylor 余项、路径依赖、日内对冲时点、跳空、费用口径差异。它应当被解释，而不是被"调平"。

## 三、数据库适配：示例映射（仅示例，不是硬性要求）

下面是一份通用的列名映射示例（CSV、数据仓库或任意关系库都能对应）。**其他系统字段名不同是完全正常的**——按第一节的逻辑契约重新映射即可，不必照抄这里的名字。连接参数一律从用户环境读取，skill 与脚本中不保存任何 host / dbname / user / password 字面量。

示例连接参数来源（名称仅为示例，取决于你自己的配置模块）：

```python
# 伪代码：连接信息由用户环境/配置提供，skill 不内联任何值
conn = psycopg2.connect(
    host=cfg.PG_HOST, port=cfg.PG_PORT, dbname=cfg.PG_DB,
    user=cfg.PG_USER, password=cfg.PG_PASSWORD,
)
```

示例字段对应：

| 逻辑字段 | 示例列名 |
|---|---|
| 合约代码 | `contract_code` |
| 标的 | `underlying_code` |
| cp | `option_type`（C/P） |
| 行权价 | `strike_price` |
| 到期 | `expire_date` |
| 合约乘数 | `multiplier` |
| 结算/收盘 | `settlement` / `close` |
| 隐波 | `implied_volatility` |
| delta | `delta` |
| 标的价 | 标的行情表 `close` |

示例查询形状（表名换成你自己的两张表：合约主表 + 日行情表）：

```sql
SELECT c.contract_code, c.option_type, c.strike_price, c.expire_date,
       c.multiplier, q.implied_volatility, q.delta, q.settlement
FROM   daily_quote q
JOIN   contract_master c USING (contract_code)
WHERE  q.trade_date = %(as_of)s AND c.underlying_code = %(underlying)s
```

## 四、已知坑（无论什么数据源都要检查）

1. **库中 `implied_volatility` 列认购/认沽口径可能不一致**。某些实现把认购记成 20（%）而认沽记成 0.20（小数），或直接是不同定价公式的结果。**不要盲信现成列**：优先用同到期平价远期 + Black-76/BS 重算隐波与 delta，再传入契约。重算口径要写在交付物里。
2. **复权口径污染**：标的价若来自股票/ETF 日线，先确认是未复权还是前复权；期权行权价永远对应未复权实际价格，用错复权价会让 dS 完全错。
3. **日期对齐**：`dS`、`dSigma` 必须是同一对时点（同日收盘或同日结算）。跨日混用会让残差异常大。
4. **手续费口径**：若 `actual_pnl` 是净额（扣费）而归因表不含费用，残差会系统性偏负。交付时说明口径，或把费用单列。
5. **到期/换月**：持有期内换月或到期归零的腿，不能当作一条连续腿处理，需拆成两段分别归因。

## 五、缺数据怎么办

- **必填 `delta` 缺失：脚本直接报错**，不允许让缺失值参与归因。
- 没有 Γ/Θ/V：仍可计算，但脚本会在 `missing_greeks` 记录、表格与图表显示 `—`、`warnings` 给出提示；交付时必须说明"这些项落入残差"。**不得显示为 `0.00`**——没提供和等于零是两件事。
- 部分腿缺失（例如两腿中只有一腿有 volga）：该因子数值后标 `*`，并在说明中指明是哪条腿。
- 没有开仓时点 Greek、只有收盘时点：说明这是"用期末 Greek 近似全期"，残差会偏大，不得冒充精确归因。
- 没有隐波序列：无法做 Vega 项，须显式声明，不得用历史波动率代替。

## 六、交付前的独立校验（必做）

脚本只保证"给定 Greeks 与市场变动，算得对"，不保证"Greeks 本身取得对"。交付前用定价库做一次全价重定价：

1. 分别在 T0、T1 用 `V(S, K, T, r, σ)` 定出理论价，与市场价对比，确认 σ 反解无误；
2. 用 T0 的七个 Greek 做 Taylor 加总，和 `V(T1) − V(T0)` 比较；
3. 差额应与"残差"同量级。若差额远大于残差，优先怀疑：`vega` 单位（每点 vs 每 1.00 波动率）、`dSigma` 用了小数而非点数、`theta` 用了年而非天、`multiplier` 错。

实例：2026-12-01 的 510300 认购（K=4.20），Taylor 与实际价差相差 0.02 元/张；认沽隐波变动 0.40 点，差 0.59 元/张，属 Taylor 截断而非单位错误。

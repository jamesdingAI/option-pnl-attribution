# option-pnl-attribution

期权损益归因 skill（WorkBuddy / Agent Skills 格式）。把一笔期权持仓的实际盈亏，按风险因子拆成**一阶 / 二阶 / 交叉**三层，回答"靠什么赚的、靠什么亏的"，并单列残差。

它不是定价工具，也不连任何数据库：只吃一份标准化的持仓 + 市场变动 JSON，输出因子表、文本条形图和独立 SVG 图。

## 能做什么

- 任意多腿组合：单腿 call/put、跨式、价差、备兑、铁鹰、蝶式等，脚本按腿计算、不认策略名
- 逐腿市场覆盖：日历价差近远月隐波不同、跨品种标的涨跌不同，可对单腿覆盖 `dS / dSigma / dT`
- 分层归因：一阶 Delta/Vega/Theta、二阶 Gamma/Volga、交叉 Vanna/Charm，每层给小计
- 残差单列：实际盈亏与因子和之差作为"未拆干净的因子"，不抹平
- 图表：SVG（红=正贡献、绿=负贡献，左侧色块标层）与纯文本条形图

## 安装

要求：Python 3.9+，无第三方依赖。WorkBuddy 用户级技能目录为 `~/.workbuddy/skills/`。

> 注意：本 skill 位于 `jamesdingAI/option-pnl-attribution` 仓库的 **`option-pnl-attribution/` 子目录**（该仓库同时托管多个期权 skill）。安装时要取子目录，不能把仓库根目录直接放进 skills。

**方式一：git clone 后拷子目录**

```bash
git clone https://github.com/jamesdingAI/option-pnl-attribution.git /tmp/option-skills
cp -r /tmp/option-skills/option-pnl-attribution ~/.workbuddy/skills/option-pnl-attribution
```

**方式二：下载 ZIP**

在 GitHub 仓库页点 `Code` → `Download ZIP`，解压后把里面的 `option-pnl-attribution/` 子目录拷到 `~/.workbuddy/skills/` 下。

目录结构必须是：

```
~/.workbuddy/skills/option-pnl-attribution/
├── SKILL.md          # agent 读的触发说明
├── README.md         # 本文件
├── scripts/attribute_pnl.py
├── references/
│   ├── data_contract.md
│   └── factor_model.md
└── assets/
```

安装后验证：

```bash
python ~/.workbuddy/skills/option-pnl-attribution/scripts/attribute_pnl.py --self-test
```

看到 `self-test passed` 即正常。在 WorkBuddy 对话里说"拆损益 / 损益归因 / 这笔盈亏靠什么赚的"就会触发该技能。

## 快速开始

```bash
# 1. 复制模板并改成自己的持仓
cp ~/.workbuddy/skills/option-pnl-attribution/assets/input_template.json ./my_position.json

# 2. 计算 + 出图
python ~/.workbuddy/skills/option-pnl-attribution/scripts/attribute_pnl.py \
  --input ./my_position.json \
  --output ./result.json \
  --chart ./attribution.svg \
  --title "我的组合损益归因"
```

`--chart` 可省略，省略时结果 JSON 里仍有 `text_chart` 文本条形图。

### 最小输入形状

```json
{
  "market": {"dS": 0.05, "dSigma": -2.0, "dT": 1.0},
  "legs": [
    {
      "contract": "510300-C-4.20",
      "side": "buy",
      "qty": 1,
      "multiplier": 10000,
      "greeks": {"delta": 0.5, "gamma": 0.4, "theta": -0.01, "vega": 0.015}
    }
  ],
  "actual_pnl": -803.0
}
```

- `dSigma` 用**波动率点数**：20% → 18% 填 `-2`，不是 `-0.02`。
- `multiplier` 必须显式给出，不同合约（如 IO=300、ETF 期权=10000）各不相同。
- `actual_pnl` 可选；给了才算残差。
- 日历价差等对单腿加 `"market": {"dSigma": ...}` 覆盖全局值。

完整字段契约、单位陷阱和数据库适配示例见 [`references/data_contract.md`](references/data_contract.md)；公式与残差口径见 [`references/factor_model.md`](references/factor_model.md)。

示例文件（`assets/`）：

| 文件 | 说明 |
|---|---|
| `input_template.json` | 买入跨式最小模板 |
| `iron_condor_example.json` / `iron_condor_chart.svg` | 四腿卖出铁鹰，全局市场 |
| `calendar_spread_example.json` / `calendar_spread_chart.svg` | 日历价差，逐腿覆盖隐波变动 |

## 边界（务必知道）

1. **不连数据库、不映射字段**：脚本只认标准 JSON。你的数据库（PostgreSQL / CSV / 券商 API）到契约的映射由你自己写一次；skill 内没有任何 host / dbname / 密码字面量。
2. **隐波 ≠ 历史波动率**：Vega/Volga/Vanna 对应的是期权隐含波动率。很多库里的 `implied_volatility` 列认购/认沽口径不一致，默认应自行按 Black-76 / BS 重算后再传入。
3. **Taylor 快照归因**：用建仓时点 Greeks 乘这段市场变动。跳空、深价内跃迁、大变动下二阶近似失效，应改用全价重估（full repricing）。
4. **不做策略识别**：把腿认成"铁鹰/跨式"是本体层的事；本 skill 只对已经拆好的腿做因子计算。
5. **残差要解释**：残差来自高阶项、路径依赖、日内对冲时点、费用口径。它不该被调平，也不该是 0。

## 许可

MIT License，见仓库根目录 `LICENSE`（Copyright © 2026 JAMES）。

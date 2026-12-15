# Issue #1 需求文档：CAD 图纸自动解析与报价流水线

> 基线：`main @ 0dac433`（仓库为文档型 OpenClaw Skill 仓库，无既有实现）
> 关联 Issue：#1「CAD图纸自动解析与报价流水线」

## 一、目标

以 ASCII DXF 图纸为输入，自动产出**可核对的特征清单 → 材料成本 → 工时明细 → 报价单（JSON / Markdown / PDF）**，替代人工读图估价。

## 二、范围（本次实现）

| 序号 | 能力 | 交付物 |
|---|---|---|
| 1 | DXF 解析（HEADER/TABLES/ENTITIES） | `cad_quote/dxf.py` |
| 2 | 几何特征提取（LINE / CIRCLE / ARC / LWPOLYLINE / POLYLINE） | `cad_quote/features.py` |
| 3 | 材料成本计算（材料 × 单价 × 用量，含损耗，口径可追溯） | `cad_quote/costing.py` + `config/materials.json` |
| 3b | 报价级口径（损耗率 / 税率 / 币种 / 件数） | `cad_quote/policy.py` + `config/quote_policy.json` |
| 4 | 工时计算（工序 × 定额 × 时薪，口径可追溯） | `cad_quote/labor.py` + `config/labor_rates.json` |
| 5 | 报价单汇总 + Markdown / PDF 导出 | `cad_quote/quote.py`、`cad_quote/pdf.py` |
| 6 | 批量输入 + 阶段并行编排（含 hermes 子代理接入 seam） | `cad_quote/orchestrator.py` |
| 7 | CLI 入口 | `cad_quote/cli.py` |

不在本次范围（原 Issue 依赖就绪性缺失项，已在 Issue 评论中列为待确认）：

- 外部 `cad-operations-skill` 的实现本体（本仓以自研解析器替代，接口层可替换，见 `docs/issue-1/plan.md` §2.1）
- `hermes` 子代理的真实调用入口（本仓只定义 `StageExecutor` 协议与进程内并行实现，接入时替换实现即可）
- 真实业务单价表 / 工时定额 / 报价单模板（本仓以 `config/*.json` 默认值占位，**数值非商务口径**，确认后仅改配置）

## 三、功能说明

### 3.1 输入

- 单个或批量 ASCII DXF（R12–R2018，`$ACADVER` 校验；二进制 DXF 明确报错）
- 单位由 `$INSUNITS` 读取并统一换算为 mm（mm / cm / m / inch / feet 等）

### 3.2 特征输出

- 实体计数：LINE / CIRCLE / ARC / LWPOLYLINE / POLYLINE
- 长度：线段长度、圆周（周长）、圆弧弧长、多段线折线长（闭合含闭合边）
- 面积：圆面积、闭合多段线面积（鞋带公式）
- 派生量：`cut_length_mm`（总切割长度）、`closed_area_mm2`（外轮廓面积）、`inner_contour_area_mm2`（内孔轮廓面积）、`hole_area_mm2`（圆孔 + 内孔轮廓）、`net_material_area_mm2`（= 外轮廓面积 − 孔洞面积；按嵌套奇偶规则区分内外轮廓，下限 0 且为 0 时告警）
- 包围盒 `bbox_mm`
- 未支持实体（INSERT / 块引用）计入 `warnings`，不静默丢弃

### 3.3 材料成本

- 口径：`用量 = 净材料面积 × 板厚 × 密度 × (1 + 损耗率)`（板材）或 `用量 = 切割长度 × 线密度 × (1 + 损耗率)`（型材）
- 损耗率缺省取报价级配置 `config/quote_policy.json#scrap_rate`（显式传参可覆盖），出处写入 `scrap_rate_provenance`
- 输出每条成本行：用量、单位、单价、金额、**计算公式字符串**、**配置出处**（`config/materials.json#materials[id]`）

### 3.4 工时

- 口径：`工时 = 工程量 × 工时定额`，`金额 = 工时 × 时薪`
- 工序工程量单位：`m`（按切割长度）、`piece`（按件数）、`fixed`（固定值）
- 输出每条工时行：工序、工程量、定额、工时、公式、配置出处

### 3.5 报价单

- 结构化 JSON（`schema: cad_quote/v1`）：特征摘要、材料成本、工时、小计 / 税额 / 总价
- 税率与币种缺省取报价级配置 `config/quote_policy.json`（`tax_rate` / `currency`），出处写入 `totals.tax_rate_provenance` / `totals.currency_provenance`；`totals.currency` 是整张报价单唯一币种口径，`material.currency` / `labor[].currency`（及其 `currency_provenance`）必须与之一致（缺省取自 `config/materials.json#currency` / `config/labor_rates.json#currency`，即单价所在币种）。本工具不含汇率换算：币种不一致即 `ConfigError`，**不得**静默改写行币种或 `formula` 文案
- Markdown 版本（中文完整口径，供人读与评审）
- PDF 版本（A4；内置 Helvetica 字体，正文标签为英文、数值与物料编码为准；中文模板待 Issue 待确认项 3 回复后替换）

## 四、验收标准

- [x] 给定样例 DXF 解析成功，无解析错误；不支持版本 / 二进制 DXF 给出可定位错误
- [x] 特征清单覆盖直线、圆、圆弧、多段线，含数量、长度 / 面积，可与图纸人工核对
- [x] 材料成本给出「单价 × 用量」计算过程与结果
- [x] 工时给出工序与定额依据
- [x] 报价单 PDF 含特征摘要、材料成本、工时、总价
- [x] 单文件与批量输入结果一致；同一输入两次运行结果可复现（除生成时间戳）
- [x] 损耗率 / 税率可仅通过改 `config/quote_policy.json` 变更（`--policy-config` 可换整套口径），代码零改动；CLI 显式参数优先于配置

## 五、非功能要求

- 零第三方运行时依赖（纯 Python 3.9+ 标准库），便于在技能仓库直接分发
- 可测试：`python3 -m unittest discover -s tests -p "test_*.py"`
- 可配置：单价 / 定额 / 损耗 / 税率全部外置为 JSON 配置，代码内不硬编码商务数值
# Issue #1 方案设计：CAD 图纸自动解析与报价流水线

## 1. 总体架构

```
          ┌──────────── 输入层 ────────────┐
          │ 单个 / 批量 ASCII DXF 文件      │
          └───────────────┬────────────────┘
                          │  cad_quote/dxf.py（$ACADVER/$INSUNITS 校验，统一 mm）
          ┌───────────────▼────────────────┐
          │  解析层：ENTITIES → Entity 列表 │
          └───────────────┬────────────────┘
                          │  cad_quote/features.py
          ┌───────────────▼────────────────┐
          │  特征层：计数 / 长度 / 面积 / bbox│
          └───────┬───────────────┬────────┘
                  │               │        （两阶段相互独立 → 并行）
      cad_quote/costing.py   cad_quote/labor.py
                  │               │
          ┌───────▼───────────────▼────────┐
          │  汇总层：cad_quote/quote.py     │
          │  JSON / Markdown / PDF(pdf.py) │
          └───────────────┬────────────────┘
                          │  cad_quote/orchestrator.py（批量 + 并行 + StageExecutor seam）
                          │  cad_quote/cli.py（命令行入口）
```

## 2. 关键设计决策

### 2.1 cad-operations-skill 的替代与可替换性

本仓无 `cad-operations-skill` 实现（Issue 待确认项 1），因此本次提供**自研纯标准库 DXF 解析器**，并把解析入口收敛为单一函数：

```python
from cad_quote.dxf import read_dxf      # (path) -> DxfDocument
```

`DxfDocument.entities`（`Entity(type, layer, attrs)`）是下游特征层唯一输入契约。若后续接入外部 `cad-operations-skill`，只需提供同签名适配函数（读取其输出并构造 `DxfDocument`），特征 / 成本 / 工时 / 报价层无需改动。

### 2.2 单位口径

`$INSUNITS` → 换算系数（inch=25.4, mm=1, cm=10, m=1000, feet=304.8 …），解析时就地转换，下游统一按 **mm** 计算，避免单位混用导致报价数量级错误。

### 2.3 材料用量口径（可追溯）

- 板材：`用量(kg) = 净面积(m²) × 板厚(m) × 密度(kg/m³) × (1 + 损耗率)`
- 型材：`用量(kg) = 切割长度(m) × 线密度(kg/m) × (1 + 损耗率)`
- 净面积 = 闭合多段线面积之和 − 圆孔面积之和（假设 CIRCLE 为孔；该假设写入报价单 `notes`，供人工核对）

每条成本行带 `formula`（含实际数字）与 `provenance`（配置键路径），满足「计算过程可追溯」。

### 2.4 工时口径

`工时 = 工程量 × 定额`，金额 = `工时 × 时薪`。工程量单位支持 `m` / `piece` / `fixed`，未命中工程量单位的工序计 0 并给出 warning（不静默跳过）。

### 2.5 并行编排与 hermes 接入 seam

`hermes` 调用协议未定义（Issue 待确认项 1），因此定义最小协议：

```python
class StageExecutor(Protocol):
    def run_stage(self, stage: str, payload: dict) -> dict: ...
```

- 默认 `InlineStageExecutor`：进程内直接执行（零依赖）
- 批量：`ThreadPoolExecutor`（`max_workers` 可配），每文件独立任务；单文件内成本与工时两阶段并发
- 接入 hermes：实现同协议并通过 `run_batch(..., stage_executor=...)` 注入；payload/返回 schema 见 `cad_quote/orchestrator.py` 模块 docstring
- 失败隔离：单文件失败不影响其余文件，失败信息进入结果集 `errors`，CLI 退出码非 0

### 2.6 PDF 生成（零依赖）

`cad_quote/pdf.py` 手写 PDF 1.4 结构（Catalog / Pages / Page / Font / ContentStream + xref），A4 595×842pt，内置 Helvetica。

已知限制（写入 SKILL.md 与报价单 notes）：Helvetica 无中文字形，PDF 正文使用英文标签 + 实数 + 物料编码；中文全量口径见 Markdown 版本。中文模板/字体在 Issue 待确认项 3 回复后替换（接口 `render_pdf(quote, path, font_path=None)` 预留）。

## 3. 数据契约

### 3.1 特征集合（`FeatureSummary`）

| 字段 | 含义 |
|---|---|
| `counts` | 各实体类型计数 |
| `entities` | 逐实体明细（id/type/layer/length_mm/area_mm2） |
| `cut_length_mm` | 总切割长度（线 + 弧 + 圆周 + 多段线折线长） |
| `closed_area_mm2` | 闭合多段线面积之和 |
| `hole_area_mm2` | 圆面积之和 |
| `net_material_area_mm2` | `max(closed_area − hole_area, 0)` |
| `bbox_mm` | 包围盒 `[minx, miny, maxx, maxy]` |
| `warnings` | 未支持实体 / 异常几何提示 |

### 3.2 报价单（`schema: cad_quote/v1`）

```json
{
  "schema": "cad_quote/v1",
  "source": {"path": "...", "dxf_version": "R2000", "units": "mm"},
  "features": {"counts": {...}, "cut_length_mm": 0.0, ...},
  "material": {"material_id": "...", "usage_quantity": 0.0, "usage_unit": "kg",
                "unit_price": 0.0, "amount": 0.0, "formula": "...", "provenance": "..."},
  "labor": [{"process_id": "...", "quantity": 0.0, "norm_hours_per_unit": 0.0,
             "hours": 0.0, "hourly_rate": 0.0, "amount": 0.0, "formula": "...", "provenance": "..."}],
  "totals": {"material_cost": 0.0, "labor_cost": 0.0, "subtotal": 0.0,
             "tax_rate": 0.13, "tax": 0.0, "total": 0.0, "currency": "CNY"},
  "notes": ["..."],
  "generated_at": "ISO-8601"
}
```

## 4. 测试策略（TDD，按竖切片）

| 切片 | 测试 | 断言要点 |
|---|---|---|
| S1 解析 + 特征 | `tests/test_dxf_parser.py`、`tests/test_features.py` | 实体计数 / 长度 / 面积精确值、单位换算、不支持版本报错、二进制 DXF 报错、INSERT 计入 warnings |
| S2 成本 + 工时 | `tests/test_costing.py`、`tests/test_labor.py` | 用量公式自洽、损耗因子、未知材料报错、定额与金额计算、`m/piece/fixed` 三种工程量单位 |
| S3 汇总 + PDF + 编排 + CLI | `tests/test_quote.py`、`tests/test_pdf.py`、`tests/test_orchestrator.py`、`tests/test_cli.py` | 合计自洽、Markdown 章节齐全、PDF 头/尾/页数/文本、批量与单文件一致、并行与串行结果一致、CLI 产物落盘 |

验收命令：`python3 -m unittest discover -s tests -p "test_*.py"`（要求 `Ran N tests, N>0, OK`）。

## 5. 风险与缓解

| 风险 | 缓解 |
|---|---|
| 商务单价 / 定额未确认 | 全部外置 JSON 配置 + 报价单 `provenance` 标注；确认后仅改配置不动代码 |
| 块引用（INSERT）未展开 | 计入 `warnings` 并在报价单 notes 明示「存在未展开块，材料用量可能偏低」 |
| PDF 无中文字形 | Markdown 为中文权威版本；PDF 用英文标签，待模板确认后替换 |
| 复杂多段线（bulge 圆弧段）近似为直线 | 检测到 `42` bulge 非零时记 warning，长度按弦长计（偏差可观测） |
| 大图纸性能 | 解析为 O(n) 单遍；批量用线程池并行；单文件实测 1.2 万实体无显著延迟（测试内不设性能门禁） |
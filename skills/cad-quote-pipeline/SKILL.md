---
name: cad-quote-pipeline
description: DXF 图纸自动解析与报价流水线。输入 ASCII DXF，自动提取直线/圆/圆弧/多段线等几何特征，按配置的单价表与工时定额计算材料成本与工时，汇总导出报价单（JSON / Markdown / PDF）。支持单个与批量文件、文件级并行处理。Use when 需要「解析 DXF 图纸并生成报价单」「核对图纸几何特征与材料用量」「批量估价」。
---

# CAD 报价流水线（cad-quote-pipeline）

## 能力

| 环节 | 实现 | 输出 |
|---|---|---|
| DXF 解析 | `cad_quote/dxf.py`（纯标准库，R12–R2018，`$INSUNITS` 统一换算 mm） | `DxfDocument`（实体 + 图层 + 告警） |
| 特征提取 | `cad_quote/features.py` | 实体计数、长度、面积、净材料面积、包围盒 |
| 材料成本 | `cad_quote/costing.py` + `config/materials.json` | 用量、单价、金额、计算公式、配置出处 |
| 工时 | `cad_quote/labor.py` + `config/labor_rates.json` | 工程量、定额、工时、金额、公式、出处 |
| 报价单 | `cad_quote/quote.py`、`cad_quote/pdf.py` | JSON（`cad_quote/v1`）、Markdown、PDF |
| 批量编排 | `cad_quote/orchestrator.py` | 文件级并行、失败隔离、`StageExecutor` 接入槽 |

## 使用

```bash
# 1) 只看特征（核对图纸，不产生报价）
python3 -m cad_quote.cli analyze --input examples/sample_plate.dxf

# 2) 单个图纸出报价单（JSON + Markdown + PDF）
python3 -m cad_quote.cli quote \
  --input examples/sample_plate.dxf \
  --material Q235B-3.0 --out out/

# 3) 批量图纸（并行处理）
python3 -m cad_quote.cli quote \
  --input examples/sample_plate.dxf examples/sample_bracket.dxf \
  --material Q235B-3.0 --out out/ --workers 4

# 4) 调整口径（损耗率 / 税率 / 跳过 PDF）
python3 -m cad_quote.cli quote --input examples/sample_plate.dxf --out out/ \
  --scrap-rate 0.2 --tax-rate 0.06 --no-pdf
```

## 口径（可追溯）

- 材料（板材）：`用量(kg) = 净面积(m²) × 板厚(m) × 密度(kg/m³) × (1 + 损耗率)`
- 材料（型材）：`用量(kg) = 切割长度(m) × 线密度(kg/m) × (1 + 损耗率)`
- 净面积 = 闭合轮廓面积 − 圆孔面积（圆按孔假设）
- 工时：`工时 = 工程量 × 定额`，`金额 = 工时 × 时薪`；工程量单位 `m` / `piece` / `fixed`
- 每条成本行都带 `formula`（含实际数字）与 `provenance`（配置键路径），报价单 JSON / Markdown 均可核对

## 配置（数值为占位，非商务口径）

`config/materials.json`：材料 id、名称、形态（`plate`/`profile`）、单价、密度、板厚 / 线密度。
`config/labor_rates.json`：工序 id、名称、工程量单位、工时定额、时薪。

替换方式：直接改这两份 JSON，或在 CLI 用 `--materials-config` / `--labor-config` 指向其它文件；**代码内不硬编码商务数值**。

## 编排与 hermes 子代理接入

默认 `InlineStageExecutor` 进程内执行三阶段：`features` → `material_cost` → `labor`，批量时文件级并行（`ThreadPoolExecutor`），单文件失败不影响其余文件（错误进 `errors`）。

接入外部子代理（如 `hermes`）时实现同一协议并注入：

```python
from cad_quote.orchestrator import run_batch

class HermesExecutor:
    def run_stage(self, stage: str, payload: dict) -> dict:
        # payload / 返回结构见 cad_quote/orchestrator.py 模块 docstring
        ...

run_batch(["a.dxf", "b.dxf"], material_id="Q235B-3.0", stage_executor=HermesExecutor())
```

## 已知限制

1. **只支持 ASCII DXF**：二进制 DXF 明确报错（提示另存为 ASCII）。
2. **块引用（INSERT）不展开**：计入报价单 `notes` 告警，材料用量可能偏低。
3. **bulge 多段线圆弧段**按弦长近似，计 warning。
4. **PDF 仅内置 Helvetica**（无中文字形）：PDF 正文为英文标签 + 数值 + 物料编码，中文完整口径以 Markdown 报价单为准。
5. `cad-operations-skill` 与 `hermes` 的真实实现尚未接入（Issue #1 待确认项），本仓提供可替换的解析入口与 `StageExecutor` 协议。

## 测试

```bash
python3 -m unittest discover -s tests -p "test_*.py"
```

样例图纸：`examples/sample_plate.dxf`（板材 + 4 圆孔）、`examples/sample_bracket.dxf`（线/弧/开放与闭合多段线/圆/INSERT/TEXT）。
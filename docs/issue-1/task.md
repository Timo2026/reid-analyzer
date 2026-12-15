# Issue #1 任务拆解

> 按 TDD 竖切片推进，每个切片「先红（测试）后绿（实现）」分别提交。

## S1 · DXF 解析 + 几何特征

- [x] `examples/sample_plate.dxf`、`examples/sample_bracket.dxf` 样例图纸
- [x] 测试：`tests/test_dxf_parser.py`、`tests/test_features.py`
- [x] 实现：`cad_quote/dxf.py`（组码流解析、$ACADVER/$INSUNITS、LINE/CIRCLE/ARC/LWPOLYLINE/POLYLINE+VERTEX、INSERT 告警、二进制 DXF 报错）
- [x] 实现：`cad_quote/features.py`（计数 / 长度 / 面积 / 净材料面积 / bbox / 逐实体明细）
- 验收：`python3 -m unittest tests.test_dxf_parser tests.test_features -v` 全绿

## S2 · 材料成本 + 工时

- [x] `config/materials.json`、`config/labor_rates.json`（默认占位值，非商务口径）
- [x] 测试：`tests/test_costing.py`、`tests/test_labor.py`
- [x] 实现：`cad_quote/costing.py`（板材/型材用量、损耗、单价、formula、provenance、未知材料报错）
- [x] 实现：`cad_quote/labor.py`（m/piece/fixed 三种工程量单位、定额、金额、formula、provenance）
- 验收：`python3 -m unittest tests.test_costing tests.test_labor -v` 全绿

## S3 · 报价单汇总 + PDF + 并行编排 + CLI

- [x] 测试：`tests/test_quote.py`、`tests/test_pdf.py`、`tests/test_orchestrator.py`、`tests/test_cli.py`
- [x] 实现：`cad_quote/quote.py`（schema v1、JSON/Markdown）
- [x] 实现：`cad_quote/pdf.py`（零依赖 PDF 1.4 写入器，A4，Helvetica）
- [x] 实现：`cad_quote/orchestrator.py`（批量线程池、单文件成本/工时并行、`StageExecutor` seam、失败隔离）
- [x] 实现：`cad_quote/cli.py`（`analyze` / `quote` 两个子命令）
- [x] 文档：`skills/cad-quote-pipeline/SKILL.md`（OpenClaw 技能说明 + 已知限制）
- 验收：`python3 -m unittest discover -s tests -p "test_*.py"` → `Ran N tests, OK`

## 收尾

- [x] 自审查（5 轴 + 开源前置增量检查）
- [x] 建 PR（base=main）+ Issue 评论 + A2A 通知 QA